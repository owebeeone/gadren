"""Trusted Gryth tool factories. All providers receive the same components."""

import asyncio
import json
import threading
import time
from contextlib import contextmanager
from dataclasses import asdict
from functools import partial
from pathlib import Path
from tempfile import NamedTemporaryFile

from grip_core import create_atom_value_tap as atom
from gryth import LinkField, Plugin, Tool, ToolLink
from gryth_pyrolyze import Desktop, Navigation
from gryth_pyrolyze.components import all_views, settings_plugin
from pyrolyze.magic_tabs import PaneGroup

from .live import Live
from .machines import MACHINES, MachinePanel, Sources
from .panels import CORES, CPU, GRAPH, INSPECT, LIST, MEMORY, State
from .process_chart import ProcessTrend
from .store import default_store, sessions
from .timeline import HistoryWorker
from .views import Machines, ProcessInspector, ProcessList, SystemGraph


def _taps(source, seed, *, system_only=False):
    name = seed.params.get("recording")
    if isinstance(source, Sources):
        source = source.resolve(name)
    elif name and name != source.name:
        raise ValueError("Unknown recording.")
    state = State(source)
    frame = atom(seed.keys.key("gadren.frame"), initial="Waiting for the first sample…")
    pending = []
    lock = threading.Lock()

    def refresh():
        state.revision += 1
        frame.set((state.revision, state.latest))

    def complete(future):
        if future is state.worker.pending:
            state.finish(future)
            refresh()

    state.worker = HistoryWorker(
        source, seed.ui_guard(complete), system_only=system_only
    )
    seed.cleanup(state.worker.close)
    if "pid" in seed.params:
        state.trend = ProcessTrend(state.worker, seed.ui_guard, refresh)
        seed.cleanup(state.trend.cancel)

    def update():
        with lock:
            value = pending.pop()
        if (
            state.history
            and state.history.machine.age
            and state.history.received + state.history.machine.age <= time.time()
        ):
            state.history = None
            state.blocked = True
            state.revealed = None
        state.latest = value
        refresh()

    post = seed.ui_guard(update)

    def deliver(value):
        # Reader.watch has already applied all deltas. Keep one complete redraw.
        with lock:
            if pending:
                pending[0] = value
                return
            pending.append(value)
        post()

    source.subscribe(deliver)
    seed.cleanup(source.unsubscribe, deliver)
    return (frame, atom(seed.keys.key("gadren.panel"), initial=state))


def _default():
    root = default_store()
    available = sessions(root)
    if not available:
        raise ValueError("no recording")
    return Live(root, available[0])


def processes(keys, *, source=None):
    tool = Tool(
        "Process List",
        views=all_views(ProcessList),
        link_fields=(
            LinkField(
                "recording", keys.key("gadren.recording"), lambda v: isinstance(v, str)
            ),
        ),
        tab_taps=partial(_taps, source or _default()),
    )
    return Plugin(keys.plugin("gadren.processes"), tools={LIST: tool})


def _process_fields(keys):
    return tuple(
        LinkField(k, keys.key("gadren." + k), lambda v, t=t: type(v) is t)
        for k, t in (
            ("origin", int),
            ("pid", int),
            ("birth", int),
            ("epoch", str),
            ("boot", str),
            ("history_recording", str),
            ("version", int),
            ("recording", str),
        )
    )


def graph(keys, *, source=None):
    def taps(seed):
        return _taps(source or _default(), seed, system_only="pid" not in seed.params)

    tool = Tool(
        "Graph",
        views=all_views(SystemGraph),
        link_fields=_process_fields(keys),
        tab_taps=taps,
    )
    return Plugin(keys.plugin(GRAPH), tools={GRAPH: tool})


def inspector(keys, *, source=None):
    fields = _process_fields(keys)
    tool = Tool(
        "Process Inspector",
        views=all_views(ProcessInspector),
        link_fields=fields,
        tab_taps=partial(_taps, source or _default()),
    )
    return Plugin(keys.plugin("gadren.inspector"), tools={INSPECT: tool})


def _system_graph(keys, source, metric, label):
    fields = tuple(
        LinkField(k, keys.key("gadren." + k), lambda v, t=t: type(v) is t)
        for k, t in (
            ("recording", str),
            ("history_recording", str),
            ("version", int),
            ("origin", int),
        )
    )
    tool = Tool(
        label,
        views=all_views(SystemGraph),
        link_fields=fields,
        tab_taps=partial(_taps, source or _default(), system_only=True),
    )
    return Plugin(keys.plugin(metric), tools={metric: tool})


def system_cpu(keys, *, source=None):
    return _system_graph(keys, source, CPU, "System CPU")


def cpu_cores(keys, *, source=None):
    return _system_graph(keys, source, CORES, "CPU Cores")


def memory_usage(keys, *, source=None):
    return _system_graph(keys, source, MEMORY, "Memory in use")


def machines(keys, *, sources):
    def taps(seed):
        return (atom(keys.key("gadren.machines"), initial=MachinePanel(sources)),)

    tool = Tool("Machines", views=all_views(Machines), tab_taps=taps)
    return Plugin(keys.plugin("gadren.machines"), tools={MACHINES: tool})


class TaskDesktop(Desktop):
    """Open a comparison alongside a lone docked list, respecting explicit placement."""

    preferences = None

    def load_preferences(self, path):
        self.preferences = path
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            super().update_appearance(**saved)
        except FileNotFoundError:
            pass
        except (OSError, TypeError, ValueError):
            self.error("load", "appearance")

    def update_appearance(self, **changes):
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

    def open(self, link, *, region=None, _wired=False):
        if region is None and link.tool_id == LIST:
            lists = [
                tab.id
                for tab in self.sessions.values()
                if tab.tool_id == LIST and not tab.retired
            ]
            if len(lists) == 1:
                for pane in self.workbench.presentation.regions:
                    if any(tab.id == lists[0] for tab in pane.tabs):
                        if pane.selected != lists[0]:
                            self.workbench.select(lists[0])
                        region = "compare" if pane.id == "main" else "main"
                        break
        return super().open(link, region=region, _wired=_wired)


@contextmanager
def mounted(root, name, backend, plugins=(), *, view_only=False, preferences=None):
    source = Live(root, name)
    sources = Sources(source, view_only)
    desk = TaskDesktop(
        backend=backend,
        layout="main",
        navigation=Navigation("Gadren", menu_only=True),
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
        desk.add(partial(machines, sources=sources))
        desk.add(settings_plugin)
        for factory in plugins:
            desk.add(factory)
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


def run(root, name, backend, *, seconds=None, plugins=(), view_only=False):
    with mounted(
        root,
        name,
        backend,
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
