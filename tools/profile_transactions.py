"""Time Gyldan transactions on disposable Gadren recordings with synthetic rows."""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path

from gadren.model import Batch, Row, Snapshot, difference
from gadren.store import Machine, Recorder


def fixture(size: int, changes: int, unknown: int, count: int) -> list[Batch]:
    batches = []
    previous = None
    for seq in range(count):
        rows = {}
        for pid in range(1, size + 1):
            token = 0 if pid <= unknown else pid + 1
            cpu = float(seq % 2) if pid <= changes else 0.0
            rows[pid] = Row(
                pid, token, "fixture", cpu=cpu if token else None, rss=10000, threads=1
            )
        stamp = (seq + 1) * 1_000_000_000
        frame = Snapshot("epoch", seq, stamp, 0.0, 1024, 512, rows, stamp)
        batches.append(difference(previous, frame))
        previous = frame
    return batches


def trial(mode: str, size: int, changes: int = 0, unknown: int = 0) -> dict[str, float]:
    """Compare full append, isolated overlay and overlay with a changing parent."""
    warmup = 4
    steps = 30 if mode == "append" else 60
    batches = fixture(size, changes, unknown, steps + warmup)
    with (
        tempfile.TemporaryDirectory() as folder,
        Recorder(Path(folder), Machine(metrics_only=True)) as recorder,
    ):
        for i in range(warmup):
            recorder.append(batches[i], "boot", 3600.0 + i)
        bucket = recorder.data
        assert bucket is not None
        start = time.thread_time_ns()
        wall = time.perf_counter_ns()
        for i in range(warmup, len(batches)):
            if mode == "append":
                recorder.append(batches[i], "boot", 3600.0 + i)
                continue
            # Deliberately bypass sample publication only in these private
            # fixtures. No live recording should ever be opened this way.
            with bucket.transaction():
                for pid in range(1, changes + 1):
                    bucket.set(recorder.active[pid].metrics, "cpu", float(i % 2))
            if mode == "parent":
                with recorder.h.transaction():
                    recorder.h.set(recorder.session, "status", f"probe-{i}")
        elapsed = time.perf_counter_ns() - wall
        cpu = time.thread_time_ns() - start
        if mode == "append":
            assert not recorder.state.gaps
            assert recorder.state.sequence == len(batches) - 1
        return {
            "cpu_ms": round(cpu / steps / 1e6, 4),
            "wall_ms": round(elapsed / steps / 1e6, 4),
        }


if __name__ == "__main__":
    cases = [
        ("append", 16, 0, 0),
        ("append", 240, 0, 0),
        ("append", 240, 16, 0),
        ("append", 240, 100, 0),
        ("append", 500, 100, 0),
        ("append", 240, 0, 29),
        ("static", 240, 0, 0),
        ("static", 240, 1, 0),
        ("parent", 240, 1, 0),
        ("static", 240, 100, 0),
        ("parent", 240, 100, 0),
    ]
    for case in cases:
        print(
            json.dumps(
                dict(zip(("mode", "rows", "changes", "unknown"), case)) | trial(*case)
            ),
            flush=True,
        )
