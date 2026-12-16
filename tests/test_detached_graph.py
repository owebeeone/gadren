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
    from PySide6.QtWidgets import QApplication
    from qt_page import Page

    from gadren.desktop import GRAPH, ToolLink, mounted
    from gadren.model import Row, Snapshot, difference
    from gadren.store import Machine, Recorder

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
            original = graph.widget.window()
            desk.workbench.detach(graph.tab.id)
            wait_for(
                lambda: (
                    graph.has("detail-plot")
                    and bool(desk.workbench.presentation.floating)
                    and graph.widget.window() is not original
                )
            )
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
            assert dict(graph.control("detail-plot").series.lines)["cpu"].values == (
                1,
                2,
            )
            assert not desk.errors


if __name__ == "__main__":
    exercise(Path(sys.argv[1]))
