"""Replay 12 logical CPUs at fixed sample times through an offscreen Qt desktop."""

from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication

from gadren.desktop import CORES, ToolLink, mounted
from gadren.live import Live
from gadren.model import Row, Snapshot
from gadren.store import Machine, View
from gadren.timeline import Timeline

if TYPE_CHECKING:
    from threading import Event


class PaintCounter(QObject):
    count = 0

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Paint:
            self.count += 1
        return False


def replay(root: Path) -> None:
    """Time UI delivery and painting without real machines or database writes."""
    rows = {i: Row(i, i + 1, f"Task {i}", i % 10, i * 1000) for i in range(1, 931)}
    trend = []
    views = []
    for n in range(155):
        cores = tuple((n * (i + 1) + i * 7) % 101 for i in range(12))
        sample = Snapshot(
            "fixture",
            n,
            n * 10**9,
            sum(cores) / 12,
            2**35,
            2**34,
            rows,
            cpu_per_core=cores,
        )
        stamp = 1_700_000_000 + n
        trend.append((n + 1, stamp, sample.cpu, sample.total, sample.available))
        views.append(
            View(
                Machine(),
                "stopped",
                sample,
                n + 1,
                stamp,
                recording="fixture",
                previous=n,
                trend=tuple(trend[-60:]),
            )
        )
    with mounted(root, "fixture") as (desk, native, source):
        desk.open(ToolLink(CORES))
        desk.host.module.run(native, desk.host, 0.25)

        def pump() -> None:
            for _ in range(3):
                desk.host.tick()
                QApplication.processEvents()

        pump()
        # Warm up a full minute, then time three 30-sample blocks.
        for n, view in enumerate(views):
            if n == 5:
                panel = next(
                    v for v in desk.host.views.values() if "detail-plot" in v.items
                )
                desk.workbench.select(panel.mount.tab.id)
                panel.window().resize(1260, 920)
                panel.window().show()
                pump()
            if n == 65:
                assert len(panel.items["detail-plot"].value.cores) >= 60
                chart = panel.controls["detail-plot"]
                counter = PaintCounter()
                chart.installEventFilter(counter)
                assert chart.isVisible()
                grid = getattr(chart, "grid", None)
                print("Chart size", chart.width(), chart.height(), flush=True)
                t = time.process_time()
            if n >= 65:
                before = counter.count
            source._post(view)
            pump()
            if n >= 65:
                assert counter.count > before, "Chart did not paint"
                assert panel.items["detail-plot"].value.times[-1] == view.received
                if grid is not None:
                    assert chart.grid is grid
                    assert (
                        chart.hover_filter.area.total.series.times[-1] == view.received
                    )
                if (n - 64) % 30 == 0:
                    print(
                        "ms per sample",
                        round((time.process_time() - t) * 1000 / 30, 3),
                        flush=True,
                    )
                    t = time.process_time()
        print("Paints", counter.count, flush=True)
        assert not desk.errors, desk.errors
        assert len(panel.items["detail-plot"].value.cores[-1]) == 12
        # Exercise shell invalidation separately, without any new observations.
        t = time.process_time()
        for _ in range(60):
            desk.changed()
            pump()
        print(
            "ms per unrelated change",
            round((time.process_time() - t) * 1000 / 60, 3),
            flush=True,
        )


def load(timeline: Timeline, host: str, stop: Event) -> None:
    timeline.ready = True


if __name__ == "__main__":
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    with (
        tempfile.TemporaryDirectory() as root,
        patch.object(Live, "_worker", lambda self: None),
        patch.object(Timeline, "_load", load),
    ):
        replay(Path(root))
