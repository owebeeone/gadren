"""Measure cold lookup of the same 61 process readings with unrelated siblings."""

from __future__ import annotations

import argparse
import statistics
import threading
import time
from pathlib import Path

from gadren.model import Row, Snapshot, difference
from gadren.process_chart import read_usage
from gadren.store import Machine, Recorder


def generate(root: Path, count: int) -> None:
    root.mkdir()
    for host in range(count):
        with Recorder(
            root, Machine(host=f"host-{host}", metrics_only=True)
        ) as recorder:
            previous = None
            for i in range(1 if host else 61):
                sample = Snapshot(
                    "epoch",
                    i,
                    (i + 1) * 10**9,
                    20,
                    500,
                    200,
                    {1: Row(1, 1, "same", float(i), 2)},
                )
                recorder.append(difference(previous, sample), "boot", 100 + i)
                previous = sample
            if host == 0:
                (root / "run").write_text(recorder.name)


def measure(root: Path) -> float:
    name = (root / "run").read_text()
    points = [(float(100 + i), name, i + 1) for i in reversed(range(61))]
    start = time.perf_counter()
    result = read_usage(root, ("boot", 1, 1), points, threading.Event())
    elapsed = time.perf_counter() - start
    assert [value["cpu"] for p in points if (value := result[p])] == list(
        reversed(range(61))
    )
    return elapsed * 1000


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument(
        "--create", type=int, help="Create a new fixture with this many overlays"
    )
    parser.add_argument("--count", type=int, default=5)
    args = parser.parse_args()
    if args.create:
        generate(args.root, args.create)
    times = [round(measure(args.root), 2) for _ in range(args.count)]
    print(args.root.name, "median ms", statistics.median(times), "runs", times)
