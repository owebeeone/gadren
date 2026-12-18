"""Time a jump, consecutive uncached steps and a cache hit on one recording."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
import time
from pathlib import Path
from unittest.mock import patch

import msgspec

from gadren.live import Live
from gadren.store import Reader, View
from gadren.timeline import HistoryWorker


def benchmark(root: Path, name: str, start: int, count: int) -> None:
    source = Live(root, name)
    with Reader(root, name) as reader:
        source.latest = source.timeline.last = reader.read(system_only=True)
    worker = HistoryWorker(source, lambda _: None)
    digest = hashlib.sha256()

    def seek(version: int) -> tuple[float, View]:
        before = time.perf_counter()
        worker.submit((None, name, version))
        assert worker.pending is not None
        view, _ = worker.pending.result(timeout=120)
        elapsed = (time.perf_counter() - before) * 1000
        if not view or view.version != version or not view.sample or not view.commit_id:
            raise ValueError(f"Missing sample at {version}")
        sample = msgspec.structs.replace(
            view.sample,
            rows=dict(sorted(view.sample.rows.items())),
            namespaces=dict(sorted(view.sample.namespaces.items())),
        )
        digest.update(
            msgspec.msgpack.encode(
                (
                    view.commit_id,
                    view.received,
                    sample,
                    sorted(view.exits.items()),
                    view.trend,
                )
            )
        )
        return elapsed, view

    try:
        with patch("gadren.timeline.Reader", wraps=Reader) as opens:
            cold, view = seek(start)
            times = []
            for _ in range(count):
                elapsed, view = seek(view.previous)
                times.append(elapsed)
            warm, again = seek(view.version)
            assert view.sample == again.sample and view.commit_id == again.commit_id
            print(
                json.dumps(
                    {
                        "start": start,
                        "end": view.version,
                        "steps": count,
                        "jump_ms": round(cold, 2),
                        "median_ms": round(statistics.median(times), 2),
                        "p95_ms": round(sorted(times)[math.ceil(count * 0.95) - 1], 2),
                        "repeat_ms": round(warm, 3),
                        "reader_opens": opens.call_count,
                        "digest": digest.hexdigest(),
                    }
                )
            )
    finally:
        worker.close()
        source.timeline.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("recording")
    parser.add_argument("version", type=int)
    parser.add_argument("--count", type=int, default=30)
    args = parser.parse_args()
    if args.count < 1:
        parser.error("--count must be positive")
    benchmark(args.root, args.recording, args.version, args.count)
