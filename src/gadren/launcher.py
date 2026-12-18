"""Open or focus a machine's tools without changing the desktop's default feed."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, cast

from gryth import ToolLink
from pyrolyze.desktop import PanelItem as Item
from pyrolyze.magic_tabs import Applied

from .actions import page_widget
from .history import READ_ERRORS, Recording
from .machines import MachineDirectory, connection_info
from .panel_state import CORES, CPU, GRAPH, LIST, MEMORY, host_label, when
from .store import Reader

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from concurrent.futures import Future

    from gryth_pyrolyze.binding import Binding, Seed

    from .desktop import TaskDesktop
    from .machines import Sources
    from .store import Machine

LAUNCHER = "gadren.launcher"
TOOLS = (
    (LIST, "Process List"),
    (CORES, "CPU Cores"),
    (CPU, "System CPU"),
    (MEMORY, "Memory in use"),
    (GRAPH, "Graph"),
)


class LauncherPanel(MachineDirectory):
    def __init__(
        self,
        sources: Sources,
        seed: Seed | None = None,
        redraw: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(sources, seed, redraw)
        self.host = next(
            (r.machine.host for r in self.recordings if r.name == sources.default.name),
            None,
        )

    def choose(self, host: str) -> None:
        self.host = host
        self.generation += 1
        self.sync()

    def launch(self, tab: Binding, host: str, tool: str) -> None:
        self.generation += 1
        token = self.generation
        self.sync()
        run = self.latest(host)
        if run and run.live(self.refreshed):
            self.open_tool(tab, run, tool)
            return
        candidates = sorted(
            (r for r in self.recordings if r.machine.host == host),
            key=lambda r: r.state.started,
            reverse=True,
        )
        index = self.sources.index.current

        def resolve() -> Recording | None:
            found = []
            for candidate in candidates:
                if self.generation != token:
                    return None
                try:
                    with Reader(self.sources.root, candidate.name) as reader:
                        verified = Recording(candidate.name, *reader.metadata())
                except READ_ERRORS:
                    continue
                if verified.machine.host == host:
                    found.append(verified)
            now = time.time()
            return max(found, key=lambda r: r.rank(now), default=None)

        def ready(future: Future[Recording | None]) -> None:
            if token != self.generation or self.host != host:
                return
            self.notice = ""
            if index is not self.sources.index.current:
                self.launch(tab, host, tool)
                return
            if future.exception() or not (selected := future.result()):
                self.notice = "No recording available for this machine."
            else:
                self.open_tool(tab, selected, tool)
            if self.redraw:
                self.redraw()

        self.notice = "Checking recording…"
        assert self.seed
        self.sources.lookup.submit(resolve).add_done_callback(self.seed.ui_guard(ready))

    def open_tool(self, tab: Binding, run: Recording, tool: str) -> None:
        desk = cast("TaskDesktop", tab.desk)
        pane = desk._pane_for(tab.id)
        for target in desk.sessions.values():
            if (
                target.tool_id not in (LIST, tool)
                or not desk.live(target.id)
                or "pid" in target.params
                or target.params.get("recording", self.sources.default.name) != run.name
            ):
                continue
            if target.tool_id == tool:
                desk.workbench.select(target.id)
                if widget := page_widget(target):
                    widget.window().raise_()
                    widget.window().activateWindow()
                return
            # Follow the list even after the user has moved it to another column.
            pane = desk._pane_for(target.id) or pane
        result = desk.open(
            ToolLink(tool, {"recording": run.name}), region=pane.id if pane else None
        )
        if not isinstance(result, Applied):
            self.notice = "Could not open this view. Refresh and try again."

    def monitor(self, key: str, machine: Machine) -> Iterator[Item]:
        if key in self.sources.owned:
            monitor = self.sources.owned[key]
            run = next((r for r in self.recordings if r.name == monitor.name), None)
            if monitor.error:
                yield Item("error-" + key, "hint", monitor.error)
            elif run and run.state.status.startswith("gap ·"):
                yield Item("retry-" + key, "hint", run.state.status)
            yield Item(
                "stop-" + key,
                "button",
                "Stop monitor",
                lambda: self.apply(self.sources.stop, key),
            )
        else:
            yield Item(
                "start-" + key,
                "button",
                "Start monitor",
                lambda: self.apply(self.sources.start, key, machine),
            )

    def form(self, tab: Binding) -> Iterator[Item]:
        hosts = self.hosts()
        yield Item("launcher-heading", "heading", "Machine", row="launcher-title")
        yield Item(
            "refresh-launcher", "button", "Refresh", self.refresh, row="launcher-title"
        )
        if hosts:
            if self.host not in hosts:
                self.host = hosts[0]
            host = self.host
            assert host is not None
            yield Item(
                "launcher-machine",
                "machine-picker",
                "Machine",
                lambda index: self.choose(hosts[index]),
                (tuple(map(host_label, hosts)), hosts.index(host)),
            )
        if self.notice:
            yield Item("launcher-notice", "hint", self.notice)
        if not hosts:
            yield Item("empty", "hint", "No recordings or saved machines.")
            return
        run = self.latest(host)
        if run:
            status = (
                "Live"
                if run.live(self.refreshed)
                else ("Last sample" if run.state.version else run.state.status)
            )
            stamp = when(run.state.received or run.state.started)
            yield Item("launcher-status", "hint", f"{status} · {stamp}")
            for tool, label in TOOLS:
                yield Item(
                    "launch-" + tool,
                    "primary" if tool == LIST else "button",
                    label,
                    lambda t=tool: self.launch(tab, host, t),
                )
        else:
            yield Item("no-recording", "hint", "No recording for this machine yet.")
        if not self.sources.view_only:
            for key, machine in self.connections(host):
                yield Item("info-" + key, "hint", connection_info(machine))
                yield from self.monitor(key, machine)


def launcher_form(tab: Binding) -> list[Item]:
    return list(tab.read(tab.keys.key(LAUNCHER)).form(tab))
