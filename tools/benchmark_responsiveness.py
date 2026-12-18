"""Replay offscreen Qt interactions against a fixed generated catalog."""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import threading
import time
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path
from typing import Any
from unittest.mock import patch

import psutil

from gadren.model import Row, Snapshot, difference
from gadren.store import Machine, Recorder


def fixture(root: Path, buckets: int) -> None:
    root.mkdir()
    names = []
    for repeat in range(2):
        for host in ("", "pi.invalid", "windows.invalid"):
            with Recorder(
                root, Machine(host=host, bucket=120, metrics_only=True)
            ) as writer:
                names.append(writer.name)
                old = None
                for seq in range(buckets + 60):
                    stamp = (10 + repeat * buckets + min(seq, buckets - 1)) * 120 + max(
                        0, seq - buckets + 1
                    )
                    rows = {
                        i: Row(
                            i,
                            i + 123,
                            f"test-{i}",
                            float(seq % 100) if i == 1 else 1.0,
                            100 + i,
                        )
                        for i in range(1, 65)
                    }
                    current = Snapshot("epoch", seq, stamp * 10**9, 1, 1000, 400, rows)
                    writer.append(difference(old, current), "boot", stamp)
                    old = current
    (root / "benchmark.json").write_text(json.dumps(names))


def benchmark(root: Path, count: int) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from gyldan_shared import Catalog, CoreHandle
    from pyrolyze.magic_tabs import Applied
    from PySide6.QtWidgets import QApplication, QWidget

    from gadren import process_chart
    from gadren.actions import page_widget
    from gadren.desktop import ToolLink, mounted
    from gadren.launcher import LAUNCHER
    from gadren.panel_state import _state, inspect_link

    names = json.loads((root / "benchmark.json").read_text())
    stats: dict[str, list[float]] = {}
    counts = {"traversals": 0, "history_batches": 0}
    ui = threading.current_thread()
    counts.update(opens=0, ui_opens=0, points=0, handles=0)
    original = CoreHandle.iterator
    open_db = Catalog.open

    def opened(*args: Any, **kw: Any) -> Any:
        counts["opens"] += 1
        counts["ui_opens"] += int(threading.current_thread() is ui)
        return open_db(*args, **kw)

    read = process_chart.read_usage

    def traversal(*args: Any, **kw: Any) -> Any:
        counts["traversals"] += 1
        handles = list(original(*args, **kw))
        counts["handles"] += len(handles)
        return iter(handles)

    def usage(*args: Any, **kw: Any) -> Any:
        counts["history_batches"] += 1
        counts["points"] += len(args[2])
        return read(*args, **kw)

    with mounted(root, names[-1], view_only=True) as (desk, native, source):
        heartbeat: list[float] = []

        def wait(ready: Callable[[], object]) -> None:
            limit = time.perf_counter() + 60
            while True:
                desk.host.tick()
                QApplication.processEvents()
                heartbeat.append(time.perf_counter())
                assert not desk.errors, desk.errors
                if ready():
                    return
                assert time.perf_counter() < limit, "timeout"
                time.sleep(0.001)

        def note(key: str, start: float) -> None:
            stats.setdefault(key, []).append((time.perf_counter() - start) * 1000)

        def control(tab: Any, key: str) -> bool:
            page = page_widget(tab)
            return bool(page and page.findChild(QWidget, key))

        desk.host.module.run(native, desk.host, 0.25)
        wait(lambda: source.timeline.ready and source.latest)
        view = source.latest
        assert view and not isinstance(view, str) and view.sample
        link = inspect_link(view.sample.rows[1], view, source.name)

        def run(tool: ToolLink) -> Any:
            result = desk.open(tool)
            assert isinstance(result, Applied)
            return desk.sessions[result.tab_id]

        with (
            patch.object(Catalog, "open", opened),
            patch.object(CoreHandle, "iterator", traversal),
            patch.object(process_chart, "read_usage", usage),
        ):
            process = psutil.Process()
            peak = process.memory_info().rss
            cpu = time.process_time()

            def exercise(i: int) -> None:
                nonlocal heartbeat, peak, cpu
                heartbeat = [time.perf_counter()]
                kind = "cold" if not i else "repeat"
                start = time.perf_counter()
                launcher = run(ToolLink(LAUNCHER))
                wait(lambda: control(launcher, "launcher-machine"))
                note(kind + "_launcher", start)
                desk.close(launcher.id)
                start = time.perf_counter()
                tab = run(link)
                wait(lambda: control(tab, "process"))
                note(kind + "_row", start)
                trend = _state(tab).trend
                assert trend

                def complete() -> bool:
                    page = page_widget(tab)
                    if not page or trend.status:
                        return False
                    for key in ("process-cpu", "process-rss"):
                        widget = page.findChild(QWidget, key)
                        series = getattr(widget, "series", None)
                        if not series or series.progress or len(series.targets) != 61:
                            return False
                    return True

                # Both charts can already have their complete series in the
                # same event cycle as the row. Do not charge a second render.
                if not complete():
                    wait(complete)
                note(kind + "_graph", start)
                assert len(trend.values) == 61
                assert [v["cpu"] for _, v in sorted(trend.values.items()) if v] == [
                    float(i % 100) for i in range(view.version - 61, view.version)
                ]
                # Flush pending layout before timing the independent request.
                wait(lambda: True)
                start = time.perf_counter()
                _state(tab).seek(view.version - 1, source.name)
                wait(lambda: not _state(tab).loading)
                past = _state(tab).history
                assert past and past.version == view.version - 1
                note(kind + "_seek", start)
                desk.close(tab.id)
                wait(lambda: True)
                stats.setdefault(kind + "_max_pump_interval", []).append(
                    1000 * max(b - a for a, b in pairwise(heartbeat))
                )
                peak = max(peak, process.memory_info().rss)
                if not i:
                    print("cold", counts, stats, flush=True)
                    counts.update(dict.fromkeys(counts, 0))
                    cpu = time.process_time()

            for index in range(count + 1):
                exercise(index)
            print("repeated", counts)
            print(
                "viewer CPU ms per loop",
                round((time.process_time() - cpu) * 1000 / max(1, count), 2),
                "peak sampled RSS MiB",
                round(peak / 1024**2, 1),
            )
    for key, values in stats.items():
        print(
            key,
            len(values),
            round(statistics.median(values), 2),
            round(sorted(values)[math.ceil(0.95 * len(values)) - 1], 2),
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument(
        "--create",
        type=int,
        help="Generate this many buckets per recording in a new directory",
    )
    parser.add_argument("--count", type=int, default=30)
    args = parser.parse_args()
    if args.create:
        fixture(args.root, args.create)
    benchmark(args.root, args.count)
