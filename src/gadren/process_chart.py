"""Inspector previews for one process lifetime, ending at the selected observation."""

from __future__ import annotations

import math
from contextlib import nullcontext
from typing import TYPE_CHECKING, Literal, overload

from gyldan_core import Condition, PropertyType, PropertyValue
from gyldan_core import Test as Predicate
from gyldan_core.errors import NotThere

from .chart import Series
from .history import position
from .records import METRICS

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence
    from concurrent.futures import Future
    from pathlib import Path
    from threading import Event

    from gyldan_shared import CoreHandle

    from ._types import Check, Fields, Point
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


type Usage = dict[Point, Fields | None]


def _values(row: Row, sample: Snapshot, gap: bool) -> Fields:
    return {
        **{key: getattr(row, key) for key in METRICS},
        "clock": sample.clock,
        "epoch": sample.epoch,
        "gap": gap,
    }


def rate(previous: Fields | None, current: Fields | None, key: str) -> float | None:
    if not previous or not current or previous["epoch"] != current["epoch"]:
        return None
    elapsed = current["clock"] - previous["clock"]
    a, b = previous[key], current[key]
    if a is None or b is None or b < a or elapsed <= 0:
        return None
    return (b - a) * 1e9 / elapsed


from .store import Reader, _entries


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
    identity: tuple[str, int, int],
    points: Sequence[Point],
    stop: Event,
    *,
    session: Reader | None = None,
) -> Usage:
    """Resolve the metrics link once per bucket, newest snapshot first."""
    boot, pid, birth = identity
    recording = points[0][1]
    result: Usage = dict.fromkeys(points)
    with nullcontext(session) if session else Reader(root, recording) as reader:
        head = reader.h.snapshot(committed=True)
        state = reader.state_at(head)
        entries = _entries(head, state)
        handles = {b.handle for b in state.buckets if b.entry in entries}
        child = None
        ids: tuple[str, ...] = ()
        for point in sorted(points, key=lambda p: p[2], reverse=True):
            stamp, _, version = point
            if stop.is_set():
                break
            bucket = next(
                (b for b in reversed(state.buckets) if b.first <= version), None
            )
            if (
                not bucket
                or bucket.handle not in handles
                or (bucket.last and version > bucket.last)
            ):
                continue
            # Match Reader._trend. Use the published change, never an open
            # child's current tip, which may include an unpublished sample.
            switched = child is None or child.get_id() != bucket.handle
            if not switched and not ids:
                continue
            change = reader.change_at(head, bucket, version)
            if switched:
                child = reader.child(bucket.handle)
            assert child is not None
            fixed = child.at(change)
            if switched:
                key_id = (bucket.handle, *identity)
                # An unknown birth can split one identity into several
                # metrics records. Older snapshots cannot see later links.
                resolved, ids = reader.links.get(key_id, (-1, ()))
                if change > resolved:
                    ids = tuple(_metric_ids(fixed, pid, birth, boot))
                    if ids and birth and boot:
                        reader.links[key_id] = (change, ids)
            for key in ids:
                try:
                    metric = fixed.get_instance(key)
                except NotThere:  # This sample predates the process.
                    continue
                finished = metric.get_property_or("finished")
                if finished and finished.value:
                    continue
                sample = fixed.get_instance(bucket.sample)
                if (
                    sample.get_property_or("received").value != stamp
                    or sample.get_property_or("boot").value != boot
                ):
                    continue
                reading: Fields = {
                    key: prop.value if (prop := metric.get_property_or(key)) else None
                    for key in METRICS
                }
                result[point] = reading
                reading.update(
                    gap=sample.get_property_or("gap").value,
                    clock=sample.get_property_or("clock").value,
                    epoch=sample.get_property_or("epoch").value,
                )
                break
    return result


class ProcessTrend:
    """Use live rows immediately and share missing measurements across tabs."""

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
        self.identity: tuple[str, int, int] | None = None
        self.pending: Future[Usage] | None = None
        self.cache = worker.source.timeline.backfill
        self.generation = self.cache.generation
        self.values: Usage = {}
        self.requested: list[Point] = []
        self.failed: set[Point] = set()
        self.progress: tuple[int, int] | None = None
        self.seconds = 60

    @property
    def status(self) -> str:
        if self.progress:
            done, total = self.progress
            return (
                f"Loading process history…  {done:,} of {total:,} samples"
                if total
                else "Indexing history…"
            )
        return "Some process history is unavailable." if self.failed else ""

    def cancel(self) -> None:
        if self.pending is not None:
            pending, self.pending = self.pending, None
            self.cache.release(pending)

    def _complete(self, future: Future[Usage]) -> None:
        if future is not self.pending:
            return
        self.pending = None
        if self.generation != self.cache.generation:
            return
        try:
            data = future.result()
            self.values.update((p, data[p]) for p in self.requested if p in data)
        except Exception:  # noqa: BLE001 - keep live data available on read failure
            self.failed.update(self.requested)
        self.refresh()

    def _observations(
        self, view: View, row: Row, ended: bool, seconds: int
    ) -> list[tuple[Point, Fields | None]]:
        assert view.sample is not None
        identity = view.boot, row.pid, row.birth
        if identity != self.identity or self.generation != self.cache.generation:
            self.generation = self.cache.generation
            self.cancel()
            self.identity = identity
            self.values.clear()
            self.failed.clear()
        if self.seconds != seconds:
            self.failed.clear()
            self.cancel()
            self.seconds = seconds
        source = self.worker.source
        end = position(view)
        timeline = source.timeline
        points = timeline.process_points(view, seconds, identity) if row.birth else [end]
        if not view.boot:
            points = [p for p in points if p[1] == view.recording]
        retained = set(points)
        self.failed.intersection_update(retained)
        self.values = {p: v for p, v in self.values.items() if p in retained}
        local: Usage = {}
        if end not in self.values:
            local[end] = None if ended else _values(row, view.sample, view.gap)
            self.values[end] = local[end]
        recent = timeline.recent_views()
        missing = []
        for point in points:
            if point in self.values or point in self.failed:
                continue
            cached = recent.get(point)
            if cached is None or cached.sample is None:
                missing.append(point)
                continue
            prior = cached.sample.rows.get(row.pid)
            local[point] = self.values[point] = (
                _values(prior, cached.sample, cached.gap)
                if prior and prior.birth == row.birth and cached.boot == view.boot
                else None
            )
        if local and row.birth:
            self.cache.remember(identity, self.generation, local)
        if self.pending and not retained.intersection(self.requested):
            self.cancel()
        remaining, job = self.cache.request(
            identity,
            missing,
            self.values,
            start=self.pending is None and not self.worker.pending,
        )
        if job is not None:
            self.requested = [p for p in job.points if p in retained]
            self.pending = job.future
            self.pending.add_done_callback(self.deliver)
        self.progress = None
        if row.birth and not timeline.ready:
            self.progress = (0, 0)
        elif remaining:
            self.progress = (len(points) - remaining, len(points))
        observations = [(point, self.values.get(point)) for point in points]
        # Exits retain the last counters for inspection, but are not new readings.
        while observations and observations[-1][1] is None:
            observations.pop()
        start = next((i for i, (_, pair) in enumerate(observations) if pair), 0)
        return observations[start:]

    @overload
    def series(
        self,
        view: View,
        row: Row,
        ended: bool,
        *,
        seconds: int = 60,
        expanded: Literal[False] = False,
    ) -> tuple[Series, Series]: ...
    @overload
    def series(
        self,
        view: View,
        row: Row,
        ended: bool,
        *,
        seconds: int = 60,
        expanded: Literal[True],
    ) -> dict[str, Series]: ...
    def series(
        self,
        view: View,
        row: Row,
        ended: bool,
        *,
        seconds: int = 60,
        expanded: bool = False,
    ) -> tuple[Series, Series] | dict[str, Series]:
        observations = self._observations(view, row, ended, seconds)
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
        progress = self.progress
        breaks = {
            i
            for i, (point, reading) in enumerate(observations)
            if i and (point[1] != targets[i - 1][1] or (reading and reading["gap"]))
        }
        cuts = tuple(sorted(breaks))
        basic = (
            Series(
                times,
                cpu,
                ceiling,
                "%",
                cuts=cuts,
                progress=progress,
                targets=targets,
                per_process=True,
            ),
            Series(
                times,
                rss,
                memory,
                "MiB",
                cuts=cuts,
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
                    rate(readings[i - 1] if i and i not in breaks else None, r, key)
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
                cuts=cuts,
                progress=progress,
                targets=targets,
                per_process=True,
            )
        return lines
