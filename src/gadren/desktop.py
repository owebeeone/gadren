"""Trusted Gryth tool factories. All providers receive the same components."""

import asyncio
import threading
import time
from contextlib import contextmanager
from functools import partial
from pathlib import Path

from grip_core import create_atom_value_tap as atom
from gryth import LinkField, Plugin, Tool, ToolLink
from gryth_pyrolyze import Desktop, Navigation
from gryth_pyrolyze.components import all_views, settings_plugin
from pyrolyze.magic_tabs import PaneGroup

from .live import Live
from .machines import MACHINES, MachinePanel, Sources
from .panels import INSPECT, LIST, State
from .store import sessions
from .views import Machines, ProcessInspector, ProcessList


def _taps(source, seed):
    name = seed.params.get("recording")
    if isinstance(source, Sources):
        source = source.resolve(name)
    elif name and name != source.name:
        raise ValueError("Unknown recording.")
    state = State(source)
    frame = atom(seed.keys.key("gadren.frame"), initial="Waiting for the first sample…")
    pending = []
    lock = threading.Lock()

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
        state.revision += 1
        frame.set((state.revision, value))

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
    root = Path.home() / ".gadren"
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


def inspector(keys, *, source=None):
    fields = tuple(
        LinkField(k, keys.key("gadren." + k), lambda v, t=t: type(v) is t)
        for k, t in (
            ("pid", int),
            ("birth", int),
            ("epoch", str),
            ("boot", str),
            ("history_recording", str),
            ("version", int),
            ("recording", str),
        )
    )
    tool = Tool(
        "Process Inspector",
        views=all_views(ProcessInspector),
        link_fields=fields,
        tab_taps=partial(_taps, source or _default()),
    )
    return Plugin(keys.plugin("gadren.inspector"), tools={INSPECT: tool})


def machines(keys, *, sources):
    def taps(seed):
        return (atom(keys.key("gadren.machines"), initial=MachinePanel(sources)),)

    tool = Tool("Machines", views=all_views(Machines), tab_taps=taps)
    return Plugin(keys.plugin("gadren.machines"), tools={MACHINES: tool})


class TaskDesktop(Desktop):
    """Open a comparison alongside a lone docked list, respecting explicit placement."""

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
def mounted(root, name, backend, plugins=(), *, view_only=False):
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
        desk.add(partial(processes, source=sources))
        desk.add(partial(inspector, source=sources))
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
    with mounted(root, name, backend, plugins, view_only=view_only) as (
        desk,
        native,
        _,
    ):
        desk.host.module.run(native, desk.host, seconds)
    return 0
