"""Time both recorder threads with an isolated catalog and synthetic details."""

from __future__ import annotations

import argparse
import ctypes
import json
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from functools import wraps
from pathlib import Path
from typing import Any
from unittest.mock import patch

import msgspec
from gyldan_shared import CoreHandle
from measure import synthetic
from nacl.public import PrivateKey

from gadren import collector, feed, protocol, recorder
from gadren.model import Batch, Snapshot, difference
from gadren.protection import Keys
from gadren.store import Machine


def timer() -> Callable[[], int]:
    if sys.platform != "win32":
        return time.thread_time_ns
    # Windows thread CPU accounting advances in coarse ticks. Use cycles for
    # the relative allocation within a thread and CPU time for its total.
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    cycles = kernel.QueryThreadCycleTime
    cycles.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulonglong))
    kernel.GetCurrentThread.restype = ctypes.c_void_p
    thread = kernel.GetCurrentThread()
    value = ctypes.c_ulonglong()

    def now() -> int:
        if not cycles(thread, ctypes.byref(value)):
            raise ctypes.WinError(ctypes.get_last_error())
        return int(value.value)

    return now


class Phases:
    def __init__(self) -> None:
        self.clock = timer()
        self.cost: Counter[str] = Counter()
        self.calls: Counter[str] = Counter()
        self.accounted = 0
        self.cpu = 0
        self.start = 0
        self.total = 0

    def mark(self) -> None:
        self.cost.clear()
        self.calls.clear()
        self.cpu = time.thread_time_ns()
        self.start = self.clock()

    def finish(self) -> None:
        self.total = self.clock() - self.start
        self.cpu = time.thread_time_ns() - self.cpu

    def wrap(self, fn: Callable[..., Any], name: str) -> Callable[..., Any]:
        @wraps(fn)
        def timed(*args: Any, **kwargs: Any) -> Any:
            if self.total:
                return fn(*args, **kwargs)
            before = self.accounted
            start = self.clock()
            value = fn(*args, **kwargs)
            elapsed = self.clock() - start
            label = name
            if name == "db":
                label = f"{self.phase}.{args[1]}"
            self.cost[label] += elapsed - (self.accounted - before)
            self.calls[label] += 1
            self.accounted = before + elapsed
            return value

        return timed

    phase = "sample"

    def report(self, samples: int) -> dict[str, Any]:
        scale = self.cpu / self.total / samples / 1e6
        return {
            "cpu_ms": round(self.cpu / samples / 1e6, 4),
            "other_ms": round((self.total - sum(self.cost.values())) * scale, 4),
            "exclusive_ms_and_calls_per_sample": {
                label: (round(cost * scale, 4), round(self.calls[label] / samples, 2))
                for label, cost in self.cost.most_common()
            },
        }


def replays(root: Path, frames: list[Snapshot], warmup: int) -> dict[str, list[float]]:
    """Compare hypothetical inputs in disposable catalogs. Never use for control."""
    # Only give a stand-in identity to rows present with zero birth throughout
    # the entire fixture. No live PID or identity is inferred by the recorder.
    unknown = set.intersection(
        *({pid for pid, row in frame.rows.items() if not row.birth} for frame in frames)
    )
    variants: dict[str, list[Batch]] = {}
    for mode in ("original", "fixture_birth", "fixed_processes"):
        batches: list[Batch] = []
        prior = None
        for frame in frames:
            if mode == "fixture_birth":
                rows = frame.rows.copy()
                for pid in unknown:
                    rows[pid] = msgspec.structs.replace(rows[pid], birth=1)
                frame = msgspec.structs.replace(frame, rows=rows)
            if mode == "fixed_processes":
                # Preserve machine counters, both transactions and all timestamps.
                # Hold process and namespace observations at a single baseline.
                first = frames[0]
                rows = {
                    pid: msgspec.structs.replace(row, birth=1) if not row.birth else row
                    for pid, row in first.rows.items()
                }
                frame = msgspec.structs.replace(
                    frame, rows=rows, namespaces=first.namespaces
                )
            batches.append(difference(prior, frame))
            prior = frame
        variants[mode] = batches
    result: dict[str, list[float]] = {mode: [] for mode in variants}
    for mode in [*variants, *reversed(variants)]:
        with recorder.Recorder(root, Machine()) as db:
            for i, batch in enumerate(variants[mode]):
                if i == warmup:
                    start = time.process_time_ns()
                db.append(batch, "fixture", 3600.0 + i)
            cost = (time.process_time_ns() - start) / (len(frames) - warmup) / 1e6
            assert not db.state.gaps and db.state.sequence == len(frames) - 1
            result[mode].append(round(cost, 3))
    return result


def profile(root: Path, samples: int, metrics: bool, replay: bool) -> dict[str, Any]:
    if sys.platform not in ("linux", "win32"):
        raise SystemExit("This probe needs the Windows or Linux native collector")
    from gadren import _capture

    frames: list[Snapshot] = []
    capture, writer = Phases(), Phases()
    counts: Counter[str] = Counter()
    properties: Counter[str] = Counter()
    warmup = 4
    stop = warmup + samples
    monitor = feed.Monitor(root, Machine(metrics_only=metrics), count=stop)
    key = bytes(PrivateKey.generate().public_key)
    process_cpu = elapsed = 0
    append = writer.wrap(recorder.Recorder.append, "append")
    take_sample = capture.wrap(_capture.sample, "native")
    db_call = writer.wrap(CoreHandle._core, "db")
    main: CoreHandle | None = None

    def database(handle: CoreHandle, op: str, *args: Any) -> Any:
        writer.phase = "main" if handle is main else "bucket"
        if op == "set" and handle is not main and writer.start and not writer.total:
            properties[args[1]] += 1
        return db_call(handle, op, *args)

    def produce(*args: Any, **kwargs: Any) -> Iterator[Batch]:
        for batch in original_samples(*args, **kwargs):
            if batch.seq == warmup - 1:
                capture.mark()
            if batch.seq == stop - 1:
                capture.finish()
            yield batch

    def record(obj: recorder.Recorder, batch: Batch, *args: Any) -> None:
        nonlocal process_cpu, elapsed, main
        main = obj.h
        append(obj, batch, *args)
        if replay:
            assert obj.current
            frames.append(obj.current)
        if obj.state.gaps:
            raise RuntimeError("gap during measurement")
        if batch.seq == warmup - 1:
            process_cpu = time.process_time_ns()
            elapsed = time.perf_counter_ns()
            writer.mark()
        if batch.seq >= warmup:
            counts["adds"] += len(batch.adds)
            counts["unknown_birth_adds"] += sum(not r.birth for r in batch.adds)
            counts["changes"] += len(batch.changes)
            counts["exits"] += len(batch.exits)
            counts["fields"] += sum(len(c.values) for c in batch.changes)
        if batch.seq == stop - 1:
            writer.finish()
            elapsed = time.perf_counter_ns() - elapsed
            process_cpu = time.process_time_ns() - process_cpu
            assert obj.current
            counts["processes"] = samples * len(obj.current.rows)

    original_samples = feed._samples
    with ExitStack() as stack:
        for module, attribute, fn in (
            (Keys, "public", lambda self: key),
            (feed, "Sampler", synthetic),
            (feed, "_samples", produce),
            (_capture, "sample", take_sample),
            (CoreHandle, "_core", database),
            (recorder.Recorder, "append", record),
        ):
            stack.enter_context(patch.object(module, attribute, fn))
        for phases, target, name in (
            (capture, protocol, "decode_batch"),
            (capture, collector, "reduce_batch"),
            (capture, collector, "protect"),
            (capture, collector.Sampler, "_snapshot"),
            (capture, feed, "difference"),
            (writer, recorder, "reduce_batch"),
            (writer, recorder, "write_rows"),
            (writer, recorder, "write_namespaces"),
            (writer, recorder, "encode"),
            (writer, recorder.Recorder, "_publish"),
        ):
            stack.enter_context(
                patch.object(target, name, phases.wrap(getattr(target, name), name))
            )
        try:
            monitor.start()
            monitor.thread.join(stop * 2 + 15)
            if (
                monitor.error
                or monitor.thread.is_alive()
                or not writer.total
                or not capture.total
            ):
                raise RuntimeError(monitor.error or "incomplete run")
        finally:
            monitor.close()
    return {
        "mode": "metrics" if metrics else "synthetic protected",
        "samples": samples,
        "seconds": round(elapsed / 1e9, 3),
        "one_core_percent": round(100 * process_cpu / elapsed, 4),
        "process_ms": round(process_cpu / samples / 1e6, 4),
        "per_sample": {k: round(v / samples, 2) for k, v in counts.items()},
        "bucket_sets": {k: round(v / samples, 2) for k, v in properties.most_common()},
        "capture": capture.report(samples),
        "writer": writer.report(samples),
        "replay_append_cpu_ms": replays(root, frames, warmup) if replay else None,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=30)
    parser.add_argument("--metrics-only", action="store_true")
    parser.add_argument("--replay", action="store_true")
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("positive sample count required")
    with tempfile.TemporaryDirectory() as folder:
        print(
            json.dumps(
                profile(Path(folder), args.samples, args.metrics_only, args.replay),
                indent=2,
            )
        )
