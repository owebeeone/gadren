"""Capture a private metrics-only trace, then replay with each installed Gadren build.

The capture contains process names. Keep it in a private temporary directory.
Replay writes only to a temporary catalog, with one independent reader.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

import msgspec

from gadren.collector import Sampler
from gadren.feed import capture
from gadren.model import Batch, difference, reduce_batch
from gadren.store import Machine, Reader, Recorder

if TYPE_CHECKING:
    from collections.abc import Iterable

    from gadren._types import Fields


def collect(path: Path, seconds: int) -> None:
    stop = threading.Event()
    batches = []
    for batch in capture(Sampler(), 1000, stop):
        batches.append(batch)
        if len(batches) > seconds:
            break
    with os.fdopen(
        os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb"
    ) as dest:
        dest.write(msgspec.msgpack.encode(batches))


def footprint(root: Path) -> Fields:
    files = [f for f in (root / ".gyldan").iterdir() if f.is_file()]

    def disk(paths: Iterable[Path]) -> int | None:
        if sys.platform == "win32":
            return None
        if not files or not hasattr(files[0].stat(), "st_blocks"):
            return None
        return sum(f.stat().st_blocks * 512 for f in paths)

    return {
        "file_bytes": sum(f.stat().st_size for f in files),
        "allocated": disk(files),
        "journal": disk([f for f in files if f.suffix == ".jrnl"]),
        "segments": disk([f for f in files if f.suffix == ".gyldan"]),
    }


def growth(path: Path, root: Path, cycles: int) -> Fields:
    """Repeat a one-second trace without resetting the process inventory at each join."""
    batches = msgspec.msgpack.decode(path.read_bytes(), type=list[Batch])
    if (
        not batches
        or batches[0].base != -1
        or any(
            any(row.sealed for row in b.adds)
            or any(c.values.get("sealed") for c in b.changes)
            for b in batches
        )
    ):
        raise ValueError("expected a metrics-only trace beginning with a baseline")
    first = reduce_batch(None, batches[0])
    sizes = {}
    seq = 0
    with Recorder(root, Machine(metrics_only=True)) as writer:
        for _ in range(cycles):
            for index, original in enumerate(batches):
                clock = first.clock + seq * 10**9
                wall = first.wall + seq * 10**9
                if seq and index == 0:
                    restart = msgspec.structs.replace(
                        first, seq=seq, clock=clock, wall=wall
                    )
                    batch = difference(writer.current, restart)
                else:
                    batch = original.copy(seq=seq, base=seq - 1, clock=clock, wall=wall)
                writer.append(batch, "probe", wall / 1e9)
                if seq == 0:
                    sizes[0] = footprint(root)
                seq += 1
            sizes[seq - 1] = footprint(root)
    return {
        "samples": seq,
        "seconds": seq - 1,
        "checkpoints": sizes,
        "closed": footprint(root),
    }


def replay(path: Path, root: Path) -> Fields:
    batches = msgspec.msgpack.decode(path.read_bytes(), type=list[Batch])
    if len(batches) < 2:
        raise ValueError("need two samples")
    wall = []
    write = []
    read = []
    expected = None
    sizes = {}
    with (
        Recorder(root, Machine(metrics_only=True)) as writer,
        Reader(root, writer.name) as reader,
    ):
        for index, batch in enumerate(batches):
            expected = reduce_batch(expected, batch)
            if any(r.sealed for r in expected.rows.values()):
                raise ValueError("expected metrics only")
            started = time.perf_counter_ns()
            cpu = time.process_time_ns()
            writer.append(batch, "probe", batch.wall / 1e9)
            write.append((time.process_time_ns() - cpu) / 1e6)
            wall.append((time.perf_counter_ns() - started) / 1e6)
            cpu = time.process_time_ns()
            view = reader.read()
            read.append((time.process_time_ns() - cpu) / 1e6)
            if view.sample != expected or view.gaps:
                raise AssertionError(f"sample mismatch at {index}")
            if index % 60 == 0:
                sizes[index] = footprint(root)

    def stats(times: list[float]) -> Fields:
        return {
            "startup": times[0],
            "mean": statistics.mean(times[1:]),
            "p95": sorted(times[1:])[int(0.95 * (len(times) - 1))],
        }

    return {
        "samples": len(batches),
        "seconds": (batches[-1].clock - batches[0].clock) / 1e9,
        "mean_changed": statistics.mean(len(b.changes) for b in batches[1:]),
        "write_cpu_ms": stats(write),
        "write_elapsed_ms": stats(wall),
        "read_cpu_ms": stats(read),
        "checkpoints": sizes,
        "closed": footprint(root),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--capture", type=int, metavar="SECONDS")
    mode.add_argument("--growth", type=int, metavar="CYCLES")
    args = parser.parse_args()
    if args.capture is not None:
        if args.capture < 1:
            parser.error("capture duration must be positive")
        collect(args.trace, args.capture)
    else:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            if args.growth is not None:
                if args.growth < 1:
                    parser.error("cycle count must be positive")
                result = growth(args.trace, root, args.growth)
            else:
                result = replay(args.trace, root)
            print(json.dumps(result, indent=2))
