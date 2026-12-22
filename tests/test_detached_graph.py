"""Exercise live updates across a real Magic Tabs window transition."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable


def test_detached_graph(tmp_path: Path) -> None:
    subprocess.run(
        [sys.executable, __file__, str(tmp_path)],
        check=True,
        timeout=25,
        env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
    )


def exercise(root: Path) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from qt_page import Page

    from gadren.desktop import GRAPH, ToolLink, mounted
    from gadren.model import Row, Snapshot, difference
    from gadren.panel_state import CORES, CPU, MEMORY, _state, inspect_link
    from gadren.store import Machine, Recorder, View

    def sample(index: int) -> Snapshot:
        return Snapshot(
            "test",
            index,
            (index + 1) * 10**9,
            index + 1,
            1024,
            512,
            {100: Row(100, 1, "Worker")},
        )

    with Recorder(root, Machine(metrics_only=True)) as writer:
        first = sample(0)
        writer.append(difference(None, first), "boot")
        with mounted(root, writer.name) as (desk, native, _):

            def wait_for(check: Callable[[], bool]) -> None:
                deadline = time.monotonic() + 4
                while time.monotonic() < deadline:
                    desk.host.tick()
                    QApplication.processEvents()
                    if check():
                        return
                    time.sleep(0.01)
                raise AssertionError(
                    ("Graph did not follow the recording", desk.errors)
                )

            desk.open(ToolLink(GRAPH))
            desk.host.module.run(native, desk.host, 0.8)
            graph = Page(list(desk.sessions.values())[-1])
            wait_for(lambda: graph.has("detail-plot"))
            state = _state(graph.tab)
            page_key = graph.tab.keys.key("gadren.page")
            owner = graph.tab.read(page_key)
            QTest.keyClick(graph.control("menu"), Qt.Key.Key_End)
            wait_for(lambda: state.window == 0)
            assert graph.control("menu").currentIndex() == 3
            window = graph.tab.keys.key("gadren.state.window")
            assert graph.tab.read(window) == 0
            # Publication, not Page.run/invalidation, drives the mounted control.
            state.window = 600
            wait_for(lambda: graph.control("menu").currentIndex() == 1)
            assert graph.tab.read(window) == 600
            state.window = 0
            wait_for(lambda: graph.control("menu").currentIndex() == 3)
            for metric in ("rss", "disk_read_bytes"):
                next(
                    action
                    for action in graph.control("metrics").actions()
                    if action.objectName() == metric
                ).trigger()
            wait_for(lambda: state.metrics == ("cpu", "disk_read_bytes"))

            def check_metrics() -> None:
                selected = {
                    action.objectName()
                    for action in graph.control("metrics").actions()
                    if action.isChecked()
                }
                assert selected == set(state.metrics)

            check_metrics()
            original = graph.widget.window()
            desk.workbench.detach(graph.tab.id)
            wait_for(
                lambda: (
                    graph.has("detail-plot")
                    and bool(desk.workbench.presentation.floating)
                    and graph.widget.window() is not original
                )
            )
            assert _state(graph.tab) is state and state.window == 0
            assert graph.tab.read(page_key) is owner
            assert graph.control("menu").currentIndex() == 3
            check_metrics()
            second = sample(1)
            writer.append(difference(first, second), "boot")
            wait_for(
                lambda: (
                    graph.has("detail-plot")
                    and len(graph.control("detail-plot").series.times) == 2
                )
            )
            assert dict(graph.control("detail-plot").series.lines)["cpu"].values == (
                1,
                2,
            )
            desk.workbench.dock(desk.workbench.presentation.floating[0])
            wait_for(
                lambda: graph.has("detail-plot") and graph.widget.window() is original
            )
            assert _state(graph.tab) is state and state.window == 0
            assert graph.control("menu").currentIndex() == 3
            check_metrics()
            assert dict(graph.control("detail-plot").series.lines)["cpu"].values == (
                1,
                2,
            )

            def relocate(panel: Page, index: int) -> None:
                state = _state(panel.tab)
                chosen = state.window
                desk.workbench.split(panel.tab.id, region="main", edge="right")
                assert any(
                    region.id != "main"
                    and any(tab.id == panel.tab.id for tab in region.tabs)
                    for region in desk.workbench.presentation.regions
                )
                wait_for(lambda: panel.has("menu"))
                assert _state(panel.tab) is state and state.window == chosen
                assert panel.control("menu").currentIndex() == index
                desk.workbench.move(panel.tab.id, region="main")
                assert any(
                    region.id == "main"
                    and any(tab.id == panel.tab.id for tab in region.tabs)
                    for region in desk.workbench.presentation.regions
                )
                wait_for(lambda: panel.has("menu"))
                assert _state(panel.tab) is state and state.window == chosen
                assert panel.control("menu").currentIndex() == index

            relocate(graph, 3)
            check_metrics()
            consumer = graph.tab.context.get_grip_consumer_context()
            selected_range = consumer.get_or_create_consumer(window)
            desk.close(graph.tab.id)
            wait_for(lambda: graph.tab.released)
            assert all(tap.get_home_context() is None for tap in state.atoms.values())
            last_range = selected_range.get()
            state.window = 600
            assert selected_range.get() == last_range

            # The same graph view renders all dedicated system metric tools.
            def check_system_tool(tool: str, seconds: int, index: int) -> None:
                desk.open(ToolLink(tool))
                panel = Page(list(desk.sessions.values())[-1])
                wait_for(lambda: panel.has("menu"))
                for _ in range(index):
                    QTest.keyClick(panel.control("menu"), Qt.Key.Key_Down)
                wait_for(lambda: _state(panel.tab).window == seconds)
                relocate(panel, index)
                desk.close(panel.tab.id)

            for args in ((CPU, 600, 1), (CORES, 3600, 2), (MEMORY, 0, 3)):
                check_system_tool(*args)

            # The inspector's immutable form item already snapshots its range.
            view = state.latest
            assert isinstance(view, View) and view.sample
            desk.open(inspect_link(view.sample.rows[100], view, state.source.name))
            inspector = Page(list(desk.sessions.values())[-1])
            wait_for(lambda: inspector.has("menu"))
            QTest.keyClick(inspector.control("menu"), Qt.Key.Key_Down)
            wait_for(lambda: _state(inspector.tab).window == 600)
            relocate(inspector, 1)
            assert not desk.errors


if __name__ == "__main__":
    exercise(Path(sys.argv[1]))
