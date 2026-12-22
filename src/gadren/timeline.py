"""Shared sample positions, with no open database handles on the UI thread."""

from __future__ import annotations

import sys
import threading
import time
from bisect import bisect_left, bisect_right
from collections import OrderedDict
from concurrent.futures import (
    FIRST_COMPLETED,
    CancelledError,
    Future,
    ThreadPoolExecutor,
    wait,
)
from queue import Empty, SimpleQueue
from typing import TYPE_CHECKING

import msgspec

from .availability import Availability, Track
from .backfill import Backfill
from .catalog_index import directory
from .history import READ_ERRORS, position
from .model import SystemIO
from .records import HistoryRows, _properties
from .store import Reader, View, _entries, io_values

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Sequence
    from pathlib import Path
    from threading import Event

    from ._types import Check, Fields, Point, SearchResult, SeekPoint, SystemValues
    from .backfill import Identity
    from .live import Live


def _process_start(view: View, identity: Identity) -> float:
    """Earliest possible local receipt, rounded down to keep boundary samples."""
    boot, _, birth = identity
    if (
        sys.platform != "win32"
        or view.machine.host
        or not boot.isdecimal()
        or len(boot) > 10
        or not view.sample
    ):
        return float("-inf")
    # Only local Windows capture uses FILETIME ticks on the receipt clock.
    # boot_id rounds Unix seconds, so allow the preceding whole second.
    start = birth // 10_000_000 - 11_644_473_600
    if int(boot) - 1 <= start <= view.sample.wall // 10**9 and start <= view.received:
        return start
    return float("-inf")


def counters(io: SystemIO, clock: int, epoch: str) -> Fields:
    return {**msgspec.structs.asdict(io), "clock": clock, "epoch": epoch}


def positions(
    root: Path, host: str, stop: Event
) -> tuple[list[Point], bool, dict[str, int]]:
    points = []
    data = directory(root)
    runs, skipped = data.runs, bool(data.notice)
    ages = {
        r.name: r.machine.age for r in runs if r.machine.age and r.machine.host == host
    }
    for run in runs:
        if stop.is_set():
            break
        if run.machine.host != host:
            continue
        try:
            # Old bucket mappings belong to this finite index pass, not to
            # the long-lived recorder's shared native connection.
            with Reader(root, run.name, isolated=True) as reader:

                def check() -> None:
                    if stop.is_set():
                        raise CancelledError

                for point in reader.sample_positions(check):
                    if not run.machine.age or time.time() - point[0] < run.machine.age:
                        points.append(point)
        except CancelledError:
            return [], skipped, ages
        except READ_ERRORS:
            skipped = True
    return points, skipped, ages


def system_values(
    root: Path,
    requested: Iterable[Point],
    stop: Event,
    publish: Callable[[dict[Point, SystemValues]], None],
    *,
    cores: bool = True,
    io: bool = True,
    workers: int = 4,
) -> dict[Point, SystemValues]:
    """Project requested metrics with at most four independent native readers.

    Native reads release the GIL but serialize on their connection. Each task
    owns its reader; only this coordinator calls the progress callback.
    """
    runs: dict[str, list[Point]] = {}
    for point in requested:
        runs.setdefault(point[1], []).append(point)
    workers = max(1, min(4, workers))

    def chunks() -> Iterator[list[Point]]:
        for points in runs.values():
            # Reopening a native child recaptures its retained history. Split
            # large recordings across the readers, rather than repeatedly
            # reopening that history for many tiny batches.
            size = max(128, (len(points) + workers - 1) // workers)
            for start in range(0, len(points), size):
                yield points[start : start + size]

    jobs = chunks()
    batches: SimpleQueue[dict[Point, SystemValues]] = SimpleQueue()
    values: dict[Point, SystemValues] = {}
    last = time.monotonic()
    with ThreadPoolExecutor(
        max_workers=workers, thread_name_prefix="gadren-system-reader"
    ) as pool:
        pending: set[Future[dict[Point, SystemValues]]] = set()

        def submit() -> None:
            if not stop.is_set() and (chunk := next(jobs, None)) is not None:
                pending.add(
                    pool.submit(
                        _system_chunk,
                        root,
                        chunk,
                        stop,
                        batches.put,
                        cores=cores,
                        io=io,
                    )
                )

        for _ in range(workers):
            submit()
        while pending:
            if stop.is_set():
                for future in pending:
                    future.cancel()
                return {}
            completed, _ = wait(pending, timeout=0.05, return_when=FIRST_COMPLETED)
            for future in completed:
                pending.remove(future)
                values.update(future.result())
                submit()
            while True:
                try:
                    values.update(batches.get_nowait())
                except Empty:
                    break
            if stop.is_set():
                return {}
            if values and time.monotonic() - last >= 0.25:
                publish(values)
                values = {}
                last = time.monotonic()
    return {} if stop.is_set() else values


def _system_chunk(
    root: Path,
    requested: list[Point],
    stop: Event,
    publish: Callable[[dict[Point, SystemValues]], None],
    *,
    cores: bool,
    io: bool,
) -> dict[Point, SystemValues]:
    """Own an independent native reader for one bounded history chunk."""
    runs: dict[str, list[Point]] = {}
    for point in requested:
        runs.setdefault(point[1], []).append(point)
    values: dict[Point, SystemValues] = {}
    last = time.monotonic()
    fields: tuple[str, ...] = ("received", "cpu", "total", "available", "gap")
    if io:
        fields += ("clock", "epoch", *SystemIO.__struct_fields__)
    for name, points in runs.items():
        if stop.is_set():
            break
        try:
            with Reader(root, name, isolated=True) as reader:
                head = reader.h.snapshot(committed=True)
                state = reader.state_at(head)
                entries = _entries(head, state)
                bounds = [b.first for b in state.buckets]
                child = None
                for point in points:
                    if stop.is_set():
                        return {}
                    stamp, _, version = point
                    index = bisect_right(bounds, version) - 1
                    if index < 0 or version > state.version:
                        continue
                    if state.directory:
                        bucket = state.buckets[index]
                        if bucket.entry not in entries or (
                            bucket.last and version > bucket.last
                        ):
                            continue
                        if child is None or child.get_id() != bucket.handle:
                            child = reader.child(bucket.handle)
                        change = reader.change_at(head, bucket, version)
                        fixed, key = child.at(change), bucket.sample
                    else:
                        fixed, key, _ = reader._snapshot(head, state, version)
                    instance = fixed.get_instance(key)
                    sample = _properties(instance, fields)
                    if sample["received"] == stamp:
                        per_core = None
                        if cores:
                            per_core = tuple(
                                instance.get_keyed_property(
                                    "cpu_per_core", k.value
                                ).value
                                for k in instance.get_property_keys("cpu_per_core")
                            )
                        values[point] = (
                            sample["cpu"],
                            sample["total"],
                            sample["available"],
                            sample["gap"],
                            per_core,
                            counters(
                                io_values(sample), int(sample["clock"]), sample["epoch"]
                            )
                            if io
                            else None,
                        )
                    # Publish partial results at most four times per second.
                    if time.monotonic() - last >= 0.25 and values:
                        publish(values)
                        values = {}
                        last = time.monotonic()
        except READ_ERRORS:
            continue
    return values


class Timeline:
    """Share the timeline and a small window of immutable live rows across tabs."""

    def __init__(self, root: Path, refresh: Check) -> None:
        self.root, self.refresh = root, refresh
        self.lock = threading.Lock()
        self.backfill = Backfill(root)
        self.availability = Availability(root, self.lock, refresh)
        self.past: OrderedDict[tuple[str, int], View] = OrderedDict()
        self.recent: OrderedDict[Point, View] = OrderedDict()
        self.system: dict[Point, SystemValues | None] = {}
        self.fetching = False
        self.points: list[Point] = []
        self.ages: dict[str, int] = {}
        self.ready = self.skipped = False
        self.stop: Event | None = None
        self.last: View | None = None

    def close(self) -> None:
        with self.lock:
            if self.stop:
                self.stop.set()
            self.availability.clear()
            self.points.clear()
            self.recent.clear()
            self.past.clear()
            self.backfill.clear()
            self.system.clear()
            self.fetching = False
            self.ages.clear()
            self.last = self.stop = None
            self.ready = False

    def observe(self, view: View) -> None:
        if view.sample is None:
            self.close()
            return
        with self.lock:
            point = position(view)
            withdrawn = self.last and not self.last.visible_entries.issubset(
                view.visible_entries
            )
            if (
                self.last
                and not withdrawn
                and self.last.commit_id == view.commit_id
                and self.last.version == view.version
                and self.last.floor == view.floor
            ):
                return
            rebuild = (
                self.last is None
                or withdrawn
                or view.floor != self.last.floor
                or view.previous != self.last.version
            )
            if self.last and (
                withdrawn
                or view.floor != self.last.floor
                or (
                    view.version == self.last.version
                    and view.commit_id != self.last.commit_id
                )
            ):
                self.recent.clear()
                self.past.clear()
                self.backfill.clear()
                rebuild = True
            self.last = view
            self.recent[point] = view
            if len(self.recent) > 60:
                self.recent.popitem(last=False)
            if rebuild:
                self.availability.clear()
                if self.stop:
                    self.stop.set()
                self.stop = threading.Event()
                self.system.clear()
                self.fetching = False
                self.ready = False
                self.points = []
                threading.Thread(
                    target=self._load,
                    args=(view.machine.host, self.stop),
                    name="gadren-timeline",
                    daemon=True,
                ).start()
            # A live sample can arrive while the initial directory is loading.
            # The index snapshot can include this sample before its live
            # notification arrives. A duplicate would shift every later mark.
            index = bisect_left(self.points, point)
            if index == len(self.points):
                self.points.append(point)
                self.availability.observe(index, view)
            elif self.points[index] != point:
                self.availability.clear()
                self.points.insert(index, point)
            if self.system or self.fetching:
                self.system[point] = (
                    view.sample.cpu,
                    view.sample.total,
                    view.sample.available,
                    view.gap,
                    view.sample.cpu_per_core,
                    counters(
                        view.sample.system_io, view.sample.clock, view.sample.epoch
                    ),
                )
            if self.ages:
                now = time.time()
                previous_points = self.points
                self.points = [
                    p
                    for p in self.points
                    if p[1] not in self.ages or p[0] + self.ages[p[1]] > now
                ]

                lost = len(previous_points) - len(self.points)
                if lost:
                    if previous_points[lost:] == self.points:
                        self.availability.trim(lost)
                    else:
                        self.availability.clear()
                if self.system:
                    self.system = {
                        p: data
                        for p, data in self.system.items()
                        if p[1] not in self.ages or p[0] + self.ages[p[1]] > now
                    }

    def _load(self, host: str, stop: Event) -> None:
        try:
            points, skipped, ages = positions(self.root, host, stop)
        except Exception:  # noqa: BLE001 - keep live samples available on index failure
            points, skipped, ages = [], True, {}
        with self.lock:
            if stop.is_set():
                return
            self.points = sorted(set(points).union(self.points))
            self.ages = ages
            self.skipped, self.ready = skipped, True
        self.refresh()

    def _range(
        self, end: Point, seconds: int, earliest: float = float("-inf")
    ) -> list[Point]:
        """Slice retained history by elapsed time while holding the timeline lock."""
        if seconds:
            earliest = max(earliest, end[0] - seconds)
        start = bisect_left(self.points, (earliest,))
        points = self.points[start : bisect_right(self.points, end)]
        if self.ages:
            now = time.time()
            points = [
                p
                for p in points
                if p[1] not in self.ages or p[0] + self.ages[p[1]] > now
            ]
        return points

    def process_points(
        self, view: View, seconds: int, identity: Identity
    ) -> list[Point]:
        end = position(view)
        start = _process_start(view, identity)
        with self.lock:
            if self.ready:
                points = self._range(end, seconds, start)
                return points if points and points[-1] == end else [end]
        # Until indexing completes, retain the local preview ending at the slider.
        return [
            (stamp, view.recording, version)
            for version, stamp, *_ in view.trend
            if stamp >= start and (not seconds or stamp >= end[0] - seconds)
        ] or [end]

    def window(
        self, view: View, seconds: int, *, cores: bool = False, io: bool = False
    ) -> tuple[Sequence[tuple[Point, SystemValues]], str, tuple[int, int] | None]:
        """Return time-ordered observations ending at the graph slider position."""
        end = position(view)
        with self.lock:
            points = self._range(end, seconds)
            if not points or points[-1] != end:
                return (
                    (),
                    "Indexing…" if not self.ready else "History unavailable",
                    None,
                )
            # The preview has already read the most recent contiguous samples.
            for i, (version, stamp, cpu, total, available) in enumerate(view.trend):
                key = (stamp, view.recording, version)
                if i or key == end:
                    # Preview points contain only aggregate counters. Preserve
                    # any per-CPU data already loaded by a detailed graph.
                    self.system.setdefault(
                        key,
                        (cpu, total, available, key == end and view.gap, None, None),
                    )
            sample = view.sample
            assert sample is not None
            self.system[end] = (
                sample.cpu,
                sample.total,
                sample.available,
                view.gap,
                sample.cpu_per_core,
                counters(sample.system_io, sample.clock, sample.epoch),
            )
            missing = [
                p
                for p in points
                if p not in self.system
                or (cores and (data := self.system[p]) is not None and data[4] is None)
                or (io and (data := self.system[p]) is not None and data[5] is None)
            ]
            if missing and self.ready and not self.fetching:
                self.fetching = True
                threading.Thread(
                    target=self._fetch,
                    args=(missing, self.stop, cores, io),
                    name="gadren-system-history",
                    daemon=True,
                ).start()
            rows = []
            interrupted = False
            for p in points:
                values = self.system.get(p)
                if values is None:
                    interrupted = True
                    continue
                if interrupted:
                    values = (*values[:3], True, *values[4:])
                    interrupted = False
                rows.append((p, values))
            progress = None
            status = ""
            if not self.ready:
                status = "Indexing history…"
                progress = (0, 0)
            elif missing:
                total = len(points)
                completed = total - len(missing)
                progress = (completed, total)
                status = f"Loading history…  {completed:,} of {total:,} samples"
            if not status and (len(rows) != len(points) or self.skipped):
                status = "Partial history"
            return rows, status, progress

    def _fetch(self, missing: list[Point], stop: Event, cores: bool, io: bool) -> None:
        def publish(batch: dict[Point, SystemValues]) -> None:
            with self.lock:
                if stop.is_set() or self.stop is not stop:
                    return
                for point, values in batch.items():
                    prior = self.system.get(point)
                    if prior:
                        values = (
                            *values[:4],
                            values[4] if values[4] is not None else prior[4],
                            values[5] if values[5] is not None else prior[5],
                        )
                    self.system[point] = values
            self.refresh()

        try:
            values = system_values(
                self.root, missing, stop, publish, cores=cores, io=io
            )
            publish(values)
        except Exception:  # noqa: BLE001 - let the graph report incomplete history
            values = {}
        with self.lock:
            if stop.is_set() or self.stop is not stop:
                return
            for p in missing:
                if p not in self.system:
                    self.system[p] = None
                elif (data := self.system[p]) and (
                    (cores and data[4] is None) or (io and data[5] is None)
                ):
                    self.system[p] = (
                        *data[:4],
                        () if cores and data[4] is None else data[4],
                        {} if io and data[5] is None else data[5],
                    )
                    self.skipped = True
            self.fetching = False
        self.refresh()

    def process_track(self, identity: Identity, selected: View) -> Track:
        """Offer known samples immediately while the lifetime index loads."""
        with self.lock:
            if not identity[0] or not identity[2]:
                index = bisect_left(self.points, position(selected))
                return Track(((index, index),))
            track = (
                self.availability.get(
                    identity, self.points, _process_start(selected, identity)
                )
                if self.ready
                else Track(pending=True)
            )
            if not track.pending:
                return track
            recent = dict(self.recent)
            recent[position(selected)] = selected
            known = Track(pending=True)
            for point, view in sorted(recent.items()):
                index = bisect_left(self.points, point)
                if index < len(self.points) and self.points[index] == point:
                    known = known.add(index, view, identity)
            return known.combine(track)

    def scale(self, tip: Point, selected: Point | None) -> tuple[int, int]:
        with self.lock:
            end = bisect_right(self.points, tip)
            back = max(0, end - bisect_right(self.points, selected)) if selected else 0
            return max(0, end - 1), back

    def target(self, tip: Point, back: int) -> Point | None:
        with self.lock:
            index = bisect_right(self.points, tip) - 1 - back
            return self.points[index] if index >= 0 else None

    def recent_views(self) -> dict[Point, View]:
        """Copy only the bounded cache of view references under one lock."""
        with self.lock:
            return dict(self.recent)

    def lookup(self, point: SeekPoint, commit: str = "") -> View | None:
        stamp, name, version = point
        with self.lock:
            view = self.past.get((name, version))
            if view is None:
                view = next(
                    (
                        v
                        for v in reversed(self.recent.values())
                        if v.version == version and v.recording == name
                    ),
                    None,
                )
            if (
                not view
                or not view.commit_id
                or not self.last
                or view.machine.host != self.last.machine.host
                or (stamp is not None and view.received != stamp)
                or (commit and commit != view.commit_id)
                or (
                    view.machine.age and view.received + view.machine.age <= time.time()
                )
            ):
                return None
            return msgspec.structs.replace(view, offset=1)

    def remember(self, view: View, generation: int) -> None:
        with self.lock:
            if generation != self.backfill.generation:
                raise CancelledError
            key = view.recording, view.version
            self.past[key] = view
            self.past.move_to_end(key)
            if len(self.past) > 8:
                self.past.popitem(last=False)


class HistoryWorker:
    """One running request and at most one queued destination for a panel."""

    IDLE_SECONDS = 1.0

    def __init__(
        self,
        source: Live,
        deliver: Callable[[Future[SearchResult]], None],
        *,
        system_only: bool = False,
    ) -> None:
        self.generation = 0
        self.system_only = system_only
        self.source, self.deliver = source, deliver
        self.pool = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="gadren-history"
        )
        self.rows = HistoryRows()
        self.pending: Future[SearchResult] | None = None
        self.stop: Event | None = None
        self._wake: Event | None = None
        # Only the single executor thread touches the native reader.
        self._reader: Reader | None = None
        self._reader_generation = -1

    def cancel(self) -> None:
        if self.stop:
            self.stop.set()
            assert self.pending is not None
            self.pending.cancel()
            self.stop = self.pending = None

    def close(self) -> None:
        self.cancel()
        if self._wake is not None:
            self._wake.set()
            self._wake = None
            self.pool.submit(self._release)
        self.pool.shutdown(wait=False)

    def _release(self) -> None:
        reader, self._reader = self._reader, None
        if reader is not None:
            reader.__exit__()

    def _expire(self, wake: Event) -> None:
        # A new request interrupts this wait before queuing its read. Waiting
        # here keeps close on the owner thread without a timer thread per step.
        if self._reader is not None and not wake.wait(self.IDLE_SECONDS):
            self._release()

    def submit(
        self, point: SeekPoint, *, debounce: bool = False, commit: str = ""
    ) -> None:
        self.cancel()
        self.stop = threading.Event()
        timeline = self.source.timeline
        self.generation = timeline.backfill.generation
        if self._wake is not None:
            self._wake.set()
        self._wake = threading.Event()
        self.pending = self.pool.submit(
            self._read, self.stop, point, debounce, commit, self.generation
        )
        self.pool.submit(self._expire, self._wake)
        self.pending.add_done_callback(self.deliver)

    def _read(
        self,
        stop: Event,
        point: SeekPoint,
        debounce: bool,
        commit: str,
        generation: int,
    ) -> SearchResult:
        def check() -> None:
            if stop.is_set() or generation != self.source.timeline.backfill.generation:
                raise CancelledError

        root, name = self.source.root, self.source.name
        if debounce and stop.wait(0.08):
            raise CancelledError
        stamp, recording, version = point
        source = self.source.latest
        host = None
        if isinstance(source, View) and source.recording == name:
            host = source.machine.host
        elif recording != name:
            with Reader(root, name) as primary:
                host = primary.metadata()[0].host
        check()
        if self._reader is not None and (
            self._reader.name != recording or self._reader_generation != generation
        ):
            self._release()
        if self._reader is None:
            if self._reader_generation != generation:
                self.rows = HistoryRows()
            self._reader = Reader(root, recording, charts=True)
            self._reader_generation = generation
        try:
            # Validate a different recording before reading its process rows.
            # read() takes fresh committed snapshots even on a retained reader.
            if recording != name and self._reader.metadata()[0].host != host:
                self._release()
                return None, False
            # Even warm seeks must revalidate membership before a delayed
            # withdrawal notification arrives. Reuse only matching rows.
            reuse = (
                None if self.system_only else self.source.timeline.lookup(point, commit)
            )
            result = self._reader.read(
                at=version,
                reuse=reuse,
                system_only=self.system_only,
                history=self.rows,
                check=check,
            )
            check()
            if (
                not result.sample
                or (host is not None and result.machine.host != host)
                or (stamp is not None and result.received != stamp)
                or (commit and result.commit_id != commit)
            ):
                self._release()
                return None, False
            if not self.system_only:
                self.source.timeline.remember(result, generation)
            return result, self.source.timeline.skipped
        except BaseException:
            self._release()
            raise
