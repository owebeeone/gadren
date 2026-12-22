"""Trusted Gryth tool factories for the Qt 6 desktop."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from contextlib import contextmanager
from dataclasses import asdict
from functools import partial
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING

from grip_core import create_atom_value_tap as atom
from grip_core import create_function_tap
from gryth import LinkField, Plugin, Tool, ToolLink
from gryth_pyrolyze import Desktop, Navigation
from gryth_pyrolyze.components import settings_plugin
from pyrolyze.magic_tabs import PaneGroup

from .configuration import CONFIGURATION, ConfigurationPanel
from .launcher import LAUNCHER, LauncherPanel
from .live import Live
from .machines import MACHINES, MachinePanel, Sources
from .panel_state import CORES, CPU, GRAPH, INSPECT, LIST, MEMORY, WINDOWS, State
from .process_chart import ProcessTrend
from .recording_schema import database_name
from .store import View, default_store, sessions
from .timeline import HistoryWorker
from .views import (
    Configuration,
    Launcher,
    Machines,
    ProcessInspector,
    ProcessList,
    SystemGraph,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator
    from concurrent.futures import Future
    from typing import Any

    from grip_core.core.interfaces import Tap
    from gryth import Keys
    from gryth_pyrolyze.binding import Seed
    from pyrolyze.magic_tabs import Applied, Region, Rejected

    from ._types import LiveUpdate, SearchResult

type PluginFactory = Callable[[Keys], Plugin]


def _taps(
    source: Live | Sources,
    seed: Seed,
    *,
    system_only: bool = False,
    initial_metric: str | None = None,
) -> tuple[Tap, ...]:
    name = seed.params.get("recording")
    if isinstance(source, Sources):
        source = source.resolve(name)
    elif name and name != source.name:
        raise ValueError("Unknown recording.")
    state = State(
        source,
        latest=source.latest,
        window=seed.params.get("seconds", 60),
        keys=seed.keys,
    )
    if initial_metric is not None:
        state.metrics = (initial_metric,)
    pending: list[LiveUpdate] = []
    lock = threading.Lock()

    def refresh() -> None:
        state.observe_history()

    def complete(future: Future[SearchResult]) -> None:
        if state.worker and future is state.worker.pending:
            state.finish(future)
            refresh()

    state.worker = HistoryWorker(
        source, seed.ui_guard(complete), system_only=system_only
    )
    seed.cleanup(state.worker.close)
    if "pid" in seed.params:
        state.process_identity = (
            seed.params.get("boot", ""),
            seed.params["pid"],
            seed.params["birth"],
        )
        state.trend = ProcessTrend(state.worker, seed.ui_guard, refresh)
        seed.cleanup(state.trend.cancel)
    if seed.params.get("version"):
        state.seek(
            seed.params["version"],
            seed.params.get("history_recording"),
            received=seed.params.get("received"),
            commit=seed.params.get("commit", ""),
        )

    def update() -> None:
        with lock:
            value = pending.pop()
        if state.history and (
            (
                state.worker
                and state.worker.generation != source.timeline.backfill.generation
            )
            or (
                state.history.machine.age
                and state.history.received + state.history.machine.age <= time.time()
            )
        ):
            state.history = None
            state.blocked = True
            state.revealed = None
        # When a live process disappears keep the last verified observation.
        # A reused PID must never reactivate controls on that historical row.
        if (
            state.process_identity is not None
            and isinstance(value, View)
            and value.sample
            and not state.history
            and not state.blocked
            and not state.loading
        ):
            boot, pid, birth = state.process_identity
            prior = state.latest
            if (
                isinstance(prior, View)
                and prior.sample
                and birth
                and boot
                and prior.boot == boot
            ):
                before = prior.sample.rows.get(pid)
                now = value.sample.rows.get(pid)
                if (
                    before
                    and before.birth == birth
                    and (value.boot != boot or not now or now.birth != birth)
                ):
                    state.seek(
                        prior.version,
                        prior.recording,
                        received=prior.received,
                        commit=prior.commit_id,
                    )
        state.latest = value
        refresh()

    post = seed.ui_guard(update)

    def deliver(value: LiveUpdate) -> None:
        # Reader.watch has already applied all deltas. Keep one complete redraw.
        with lock:
            if pending:
                pending[0] = value
                return
            pending.append(value)
        post()

    source.subscribe(deliver, initial=state.latest)
    seed.cleanup(source.unsubscribe, deliver)
    # Drag position is local to the history control; it must not rebuild charts.
    inputs = tuple(
        tap.provides[0] for name, tap in state.atoms.items() if name != "drag"
    )
    frame = seed.keys.key("gadren.frame")
    derived = create_function_tap(
        provides=(frame,),
        home_param_grips=inputs,
        compute=lambda args: {frame: tuple(args.get_home_param(key) for key in inputs)},
    )
    return (
        *state.atoms.values(),
        derived,
        atom(seed.keys.key("gadren.panel"), initial=state),
    )


def _default() -> Live:
    root = default_store()
    available = sessions(root)
    if not available:
        raise ValueError("no recording")
    return Live(root, available[0])


def processes(keys: Keys, *, source: Live | Sources | None = None) -> Plugin:
    tool = Tool(
        "Process List",
        views={"qt6": ProcessList},
        link_fields=(
            LinkField(
                "recording", keys.key("gadren.recording"), lambda v: isinstance(v, str)
            ),
        ),
        tab_taps=partial(_taps, source or _default()),
    )
    return Plugin(keys.plugin("gadren.processes"), tools={LIST: tool})


def _has_type(expected: type) -> Callable[[object], bool]:
    return lambda value: type(value) is expected


def _process_fields(keys: Keys) -> tuple[LinkField, ...]:
    return tuple(
        LinkField(k, keys.key("gadren." + k), _has_type(t))
        for k, t in (
            ("origin", int),
            ("pid", int),
            ("birth", int),
            ("epoch", str),
            ("boot", str),
            ("received", float),
            ("commit", str),
            ("history_recording", str),
            ("version", int),
            ("recording", str),
        )
    )


def graph(keys: Keys, *, source: Live | Sources | None = None) -> Plugin:
    def taps(seed: Seed) -> tuple[Tap, ...]:
        return _taps(source or _default(), seed, system_only="pid" not in seed.params)

    tool = Tool(
        "Graph",
        views={"qt6": SystemGraph},
        link_fields=(
            *_process_fields(keys),
            LinkField(
                "seconds",
                keys.key("gadren.seconds"),
                lambda value: type(value) is int and value in WINDOWS,
            ),
        ),
        tab_taps=taps,
    )
    return Plugin(keys.plugin(GRAPH), tools={GRAPH: tool})


def inspector(keys: Keys, *, source: Live | Sources | None = None) -> Plugin:
    fields = _process_fields(keys)
    tool = Tool(
        "Process Inspector",
        views={"qt6": ProcessInspector},
        link_fields=fields,
        tab_taps=partial(_taps, source or _default()),
    )
    return Plugin(keys.plugin("gadren.inspector"), tools={INSPECT: tool})


def _system_graph(
    keys: Keys, source: Live | Sources | None, metric: str, label: str
) -> Plugin:
    fields = tuple(
        LinkField(k, keys.key("gadren." + k), _has_type(t))
        for k, t in (
            ("recording", str),
            ("history_recording", str),
            ("version", int),
            ("origin", int),
        )
    )
    tool = Tool(
        label,
        views={"qt6": SystemGraph},
        link_fields=fields,
        tab_taps=partial(
            _taps,
            source or _default(),
            system_only=True,
            initial_metric={CPU: "cpu", MEMORY: "rss"}.get(metric),
        ),
    )
    return Plugin(keys.plugin(metric), tools={metric: tool})


def system_cpu(keys: Keys, *, source: Live | Sources | None = None) -> Plugin:
    return _system_graph(keys, source, CPU, "System CPU")


def cpu_cores(keys: Keys, *, source: Live | Sources | None = None) -> Plugin:
    return _system_graph(keys, source, CORES, "CPU Cores")


def memory_usage(keys: Keys, *, source: Live | Sources | None = None) -> Plugin:
    return _system_graph(keys, source, MEMORY, "Memory in use")


def configuration(keys: Keys, *, source: Live) -> Plugin:
    def taps(seed: Seed) -> tuple[Tap, ...]:
        panel = ConfigurationPanel(
            source.root.resolve(), database_name(source.name), seed.keys
        )
        return (panel.notice_tap, atom(seed.keys.key(CONFIGURATION), initial=panel))

    tool = Tool("Configuration", views={"qt6": Configuration}, tab_taps=taps)
    return Plugin(keys.plugin(CONFIGURATION), tools={CONFIGURATION: tool})


def _directory_taps(
    sources: Sources,
    key: str,
    factory: type[LauncherPanel | MachinePanel],
    seed: Seed,
) -> tuple[Tap, ...]:
    panel = factory(sources, seed)
    return (panel.state, atom(seed.keys.key(key), initial=panel))


def launcher(keys: Keys, *, sources: Sources) -> Plugin:
    sources.index.start()
    taps = partial(_directory_taps, sources, LAUNCHER, LauncherPanel)
    tool = Tool("Launcher", views={"qt6": Launcher}, tab_taps=taps)
    return Plugin(keys.plugin(LAUNCHER), tools={LAUNCHER: tool})


def machines(keys: Keys, *, sources: Sources) -> Plugin:
    sources.index.start()
    taps = partial(_directory_taps, sources, "gadren.machines", MachinePanel)
    tool = Tool("Machines", views={"qt6": Machines}, tab_taps=taps)
    return Plugin(keys.plugin("gadren.machines"), tools={MACHINES: tool})


class TaskDesktop(Desktop):
    """Place comparisons alongside lists and inspectors in their originating pane."""

    preferences = None

    def load_preferences(self, path: Path) -> None:
        self.preferences = path
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            super().update_appearance(**saved)
        except FileNotFoundError:
            pass
        except (OSError, TypeError, ValueError):
            self.error("load", "appearance")

    def update_appearance(self, **changes: Any) -> bool:
        previous = self.appearance.get()
        accepted = super().update_appearance(**changes)
        path = self.preferences
        if accepted and path and previous != self.appearance.get():
            # Persist only appearance. A stale window must never overwrite the
            # user's later choice on shutdown or restore a different recording.
            try:
                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                temp = None
                try:
                    with NamedTemporaryFile(
                        dir=path.parent, mode="w", encoding="utf-8", delete=False
                    ) as output:
                        temp = Path(output.name)
                        json.dump(asdict(self.appearance.get()), output)
                    temp.replace(path)
                finally:
                    if temp is not None:
                        temp.unlink(missing_ok=True)
            except OSError:
                self.error("save", "appearance")
        return accepted

    def _pane_for(self, tab_id: int) -> Region | None:
        for pane in self.workbench.presentation.regions:
            if any(tab.id == tab_id for tab in pane.tabs):
                return pane
        return None

    def open(
        self, link: ToolLink, *, region: str | None = None, _wired: bool = False
    ) -> Applied | Rejected:
        if region is None and link.tool_id == LIST:
            lists = [
                tab.id
                for tab in self.sessions.values()
                if tab.tool_id == LIST and not tab.retired
            ]
            if len(lists) == 1 and (pane := self._pane_for(lists[0])):
                if pane.selected != lists[0]:
                    self.workbench.select(lists[0])
                region = "compare" if pane.id == "main" else "main"
        elif region is None and link.tool_id == INSPECT:
            # Resolve at activation time because a list can move between panes.
            origin = link.params.get("origin")
            source = self.sessions.get(origin) if type(origin) is int else None
            if (
                source
                and source.tool_id == LIST
                and not source.retired
                and (pane := self._pane_for(source.id))
            ):
                region = pane.id
        return super().open(link, region=region, _wired=_wired)


@contextmanager
def mounted(
    root: Path,
    name: str,
    plugins: Iterable[PluginFactory] = (),
    *,
    view_only: bool = False,
    preferences: Path | None = None,
) -> Iterator[tuple[TaskDesktop, Any, Live]]:
    source = Live(root, name)
    sources = Sources(source, view_only)
    desk = TaskDesktop(
        backend="qt6",
        layout="main",
        navigation=Navigation("Gadren", menu_only=True, overlay=True),
        lazy_panes={
            "compare": lambda layout: PaneGroup((layout, "compare"), weights=(1, 1))
        },
    )
    try:
        if preferences is not None:
            desk.load_preferences(preferences)
        desk.add(partial(processes, source=sources))
        desk.add(partial(inspector, source=sources))
        desk.add(partial(graph, source=sources))
        desk.add(partial(system_cpu, source=sources))
        desk.add(partial(cpu_cores, source=sources))
        desk.add(partial(memory_usage, source=sources))
        desk.add(partial(launcher, sources=sources))
        desk.add(partial(machines, sources=sources))
        desk.add(partial(configuration, source=source))
        desk.add(settings_plugin)
        for factory in plugins:
            from .assistance import plugin as assistance

            desk.add(
                partial(assistance, source=source) if factory is assistance else factory
            )
        desk.open(ToolLink(LIST))
        if not desk.sessions:
            raise RuntimeError("could not start Process List")
        native = desk.mount()
        try:
            yield desk, native, source
        finally:
            desk.host.close()
            native.close()
    finally:
        try:
            asyncio.run(desk.shutdown())
        finally:
            sources.close()


def run(
    root: Path,
    name: str,
    *,
    seconds: float | None = None,
    plugins: Iterable[PluginFactory] = (),
    view_only: bool = False,
) -> int:
    with mounted(
        root,
        name,
        plugins,
        view_only=view_only,
        preferences=Path.home() / ".gadren" / "appearance.json",
    ) as (
        desk,
        native,
        _,
    ):
        desk.host.module.run(native, desk.host, seconds)
    return 0
