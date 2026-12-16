"""Inspector previews for one process lifetime, bounded by the displayed trend."""

from __future__ import annotations

import math
import threading
from typing import TYPE_CHECKING, Literal, overload

from gyldan_core import Condition, PropertyType, PropertyValue
from gyldan_core import Test as Predicate
from gyldan_core.errors import NotThere

from .chart import Series
from .records import METRICS

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence
    from concurrent.futures import Future
    from pathlib import Path
    from threading import Event

    from gyldan_shared import CoreHandle

    from ._types import Check, Fields
    from .model import Row, Snapshot
    from .recording_schema import View
    from .timeline import HistoryWorker

COUNTERS = {
    "disk_read_bytes": "B/s",
    "disk_written_bytes": "B/s",
    "network_bytes_received": "B/s",
    "network_bytes_sent": "B/s",
    "network_packets_received": "pkt/s",
    "network_packets_sent": "pkt/s",
    "idle_wakeups": "wake/s",
}


type Usage = dict[int, Fields | None]


def _values(row: Row, sample: Snapshot) -> Fields:
    return {
        **{key: getattr(row, key) for key in METRICS},
        "clock": sample.clock,
        "epoch": sample.epoch,
    }


def rate(previous: Fields | None, current: Fields | None, key: str) -> float | None:
    if not previous or not current or previous["epoch"] != current["epoch"]:
        return None
    elapsed = current["clock"] - previous["clock"]
    a, b = previous[key], current[key]
    if a is None or b is None or b < a or elapsed <= 0:
        return None
    return (b - a) * 1e9 / elapsed


from .store import Reader, _entries, _resolve, _state


def _matches(
    fixed: CoreHandle,
    concept: str,
    key: str,
    value: int | str,
    kind: PropertyType,
    fields: tuple[str, ...],
) -> Iterator[tuple[str, Fields]]:
    condition = Condition.leaf(key, Predicate.equals(PropertyValue(value, kind)))
    after = None
    while True:
        page = fixed.read_committed_page(
            fixed.concept_id(concept), condition, fields=fields, order=(), after=after
        )
        yield from page["rows"]
        after = page["next_after"]
        if after is None:
            break


def _metric_ids(fixed: CoreHandle, pid: int, birth: int, boot: str) -> Iterator[str]:
    for process, fields in _matches(
        fixed, "Process", "pid", pid, PropertyType.NUMBER, ("boot", "birth")
    ):
        if fields["boot"] == boot and fields["birth"] == birth:
            for identity, _ in _matches(
                fixed,
                "ProcessMetrics",
                "process",
                process,
                PropertyType.CONCEPT_INSTANCE,
                ("process",),
            ):
                yield identity


def read_usage(
    root: Path,
    identity: tuple[str, str, int, int],
    versions: Sequence[int],
    stop: Event,
) -> Usage:
    """Resolve the metrics link once per bucket, newest snapshot first."""
    recording, boot, pid, birth = identity
    result: Usage = dict.fromkeys(versions)
    with Reader(root, recording) as reader:
        head = reader.h.snapshot(committed=True)
        state = _state(head, reader.session)
        entries = _entries(head, state)
        handles = {b.handle for b in state.buckets if b.entry in entries}
        child = None
        for version in reversed(versions):
            if stop.is_set():
                break
            bucket = next(
                (b for b in reversed(state.buckets) if b.first <= version), None
            )
            if not bucket or bucket.handle not in handles:
                continue
            # Match Reader._trend. Use the published change, never an open
            # child's current tip, which may include an unpublished sample.
            session = head.at(version).get_instance(reader.session)
            change = session.get_property_or("child_change").value
            switched = child is None or child.get_id() != bucket.handle
            if switched:
                child = _resolve(reader.h, bucket.handle)
            assert child is not None
            fixed = child.at(change)
            if switched:
                ids = tuple(_metric_ids(fixed, pid, birth, boot))
            for key in ids:
                try:
                    metric = fixed.get_instance(key)
                except NotThere:  # This sample predates the process.
                    continue
                finished = metric.get_property_or("finished")
                if finished and finished.value:
                    continue
                sample = fixed.get_instance(bucket.sample)
                reading: Fields = {
                    key: prop.value if (prop := metric.get_property_or(key)) else None
                    for key in METRICS
                }
                result[version] = reading
                reading.update(
                    clock=sample.get_property_or("clock").value,
                    epoch=sample.get_property_or("epoch").value,
                )
                break
    return result


class ProcessTrend:
    """Use live rows immediately. Backfill cold history on the panel's worker."""

    def __init__(
        self,
        worker: HistoryWorker,
        guard: Callable[
            [Callable[[Future[Usage]], None]], Callable[[Future[Usage]], None]
        ],
        refresh: Check,
    ) -> None:
        self.worker, self.refresh = worker, refresh
        self.deliver = guard(self._complete)
        self.identity: tuple[str, str, int, int] | None = None
        self.pending: Future[Usage] | None = None
        self.stop: threading.Event | None = None
        self.values: Usage = {}
        self.requested: list[int] = []
        self.failed: set[int] = set()

    def cancel(self) -> None:
        if self.pending is not None:
            pending, self.pending = self.pending, None
            assert self.stop is not None
            self.stop.set()
            pending.cancel()

    def _complete(self, future: Future[Usage]) -> None:
        if future is not self.pending:
            return
        self.pending = None
        try:
            self.values.update(future.result())
        except Exception:  # noqa: BLE001 - keep live data available on read failure
            self.failed.update(self.requested)
        self.refresh()

    @overload
    def series(
        self, view: View, row: Row, ended: bool, *, expanded: Literal[False] = False
    ) -> tuple[Series, Series]: ...
    @overload
    def series(
        self, view: View, row: Row, ended: bool, *, expanded: Literal[True]
    ) -> dict[str, Series]: ...
    def series(
        self, view: View, row: Row, ended: bool, *, expanded: bool = False
    ) -> tuple[Series, Series] | dict[str, Series]:
        assert view.sample is not None
        identity = view.recording, view.boot, row.pid, row.birth
        if identity != self.identity:
            self.cancel()
            self.identity = identity
            self.values.clear()
            self.failed.clear()
        points = [(p[0], p[1]) for p in view.trend] if row.birth else []
        if not points:
            points = [(view.version, view.received)]
        versions = {version for version, _ in points}
        self.failed.intersection_update(versions)
        self.values = {k: v for k, v in self.values.items() if k in versions}
        self.values[view.version] = None if ended else _values(row, view.sample)
        source = self.worker.source
        missing = []
        for version, stamp in points:
            if version in self.values or version in self.failed:
                continue
            cached = source.timeline.cached((stamp, view.recording, version))
            if cached is None or cached.sample is None:
                missing.append(version)
                continue
            prior = cached.sample.rows.get(row.pid)
            self.values[version] = (
                _values(prior, cached.sample)
                if prior and prior.birth == row.birth and cached.boot == view.boot
                else None
            )
        if self.pending and not versions.intersection(self.requested):
            self.cancel()
        if missing and self.pending is None and not self.worker.pending:
            self.stop = threading.Event()
            self.requested = missing
            self.pending = self.worker.pool.submit(
                read_usage, source.root, identity, missing, self.stop
            )
            self.pending.add_done_callback(self.deliver)
        observations = [
            ((stamp, view.recording, version), self.values.get(version))
            for version, stamp in points
        ]
        # Exits retain the last counters for inspection, but are not new readings.
        while observations and observations[-1][1] is None:
            observations.pop()
        start = next((i for i, (_, pair) in enumerate(observations) if pair), 0)
        observations = observations[start:]
        targets = tuple(point for point, _ in observations)
        times = tuple(point[0] for point in targets) or (view.received,)
        cpu = tuple(pair["cpu"] if pair else None for _, pair in observations) or (
            None,
        )
        rss = tuple(pair["rss"] if pair else None for _, pair in observations) or (
            None,
        )
        ceiling = max(1, math.ceil(max(v or 0 for v in cpu) / 100)) * 100
        memory = max(1, max(v or 0 for v in rss))
        progress = (0, 0) if self.pending else None
        basic = (
            Series(
                times,
                cpu,
                ceiling,
                "%",
                progress=progress,
                targets=targets,
                per_process=True,
            ),
            Series(
                times,
                rss,
                memory,
                "MiB",
                progress=progress,
                targets=targets,
                per_process=True,
            ),
        )
        if not expanded:
            return basic
        lines = dict(zip(("cpu", "rss"), basic, strict=True))
        readings = [reading for _, reading in observations]
        for key, unit in {
            **COUNTERS,
            "threads": "threads",
            "shared": "MiB",
            "gpu_percent": "%",
            "gpu_time_ns": "s",
        }.items():
            if key in COUNTERS:
                values = tuple(
                    rate(readings[i - 1] if i else None, r, key)
                    for i, r in enumerate(readings)
                )
            else:
                values = tuple(r[key] if r else None for r in readings)
                if key == "gpu_time_ns":
                    values = tuple(v / 1e9 if v is not None else None for v in values)
            peak = max((v for v in values if v is not None), default=0)
            lines[key] = Series(
                times,
                values or (None,),
                100 if unit == "%" else max(1, peak),
                unit,
                progress=progress,
                targets=targets,
                per_process=True,
            )
        return lines
