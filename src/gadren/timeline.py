"""Shared sample positions, with no open database handles on the UI thread."""

import threading
import time
from bisect import bisect_left, bisect_right, insort
from collections import OrderedDict
from concurrent.futures import CancelledError, ThreadPoolExecutor

import msgspec
from gyldan_core import PropertyKey

from .history import READ_ERRORS, inventory, position
from .records import HistoryRows
from .store import Reader, _entries, _resolve, _state, core_values, io_values, sessions


def counters(io, clock, epoch):
    return {**msgspec.structs.asdict(io), "clock": clock, "epoch": epoch}


def positions(root, host, stop):
    points = []
    runs, skipped = inventory(root)
    ages = {
        r.name: r.machine.age for r in runs if r.machine.age and r.machine.host == host
    }
    for run in runs:
        if run.machine.host != host or not run.state.version:
            continue
        try:
            with Reader(root, run.name) as reader:
                head = reader.h.snapshot(committed=True)
                state = _state(head, reader.session)
                entries = _entries(head, state)
                bounds = [b.first for b in state.buckets]
                # The session also changes on pause, stop and disconnect. Only
                # publications change its sample version. Ignore the initial 0.
                key = PropertyKey(reader.session, "version", None)
                for cursor in head.iterator_for({key}):
                    if stop.is_set():
                        return [], skipped, ages
                    i = bisect_right(bounds, cursor.change) - 1
                    if i < 0 or (
                        state.directory and state.buckets[i].entry not in entries
                    ):
                        continue
                    received = (
                        cursor.get_instance(reader.session)
                        .get_property_or("received")
                        .value
                    )
                    if not run.machine.age or time.time() - received < run.machine.age:
                        points.append((received, run.name, cursor.change))
        except READ_ERRORS:
            skipped = True
    return points, skipped, ages


def system_values(root, requested, stop, publish):
    """Read published system fields only, reusing the handle for each bucket."""
    runs = {}
    for point in requested:
        runs.setdefault(point[1], []).append(point)
    values = {}
    last = time.monotonic()
    for name, points in runs.items():
        if stop.is_set():
            break
        try:
            with Reader(root, name) as reader:
                head = reader.h.snapshot(committed=True)
                state = _state(head, reader.session)
                entries = _entries(head, state)
                bounds = [b.first for b in state.buckets]
                child = None
                for point in points:
                    if stop.is_set():
                        return
                    stamp, _, version = point
                    index = bisect_right(bounds, version) - 1
                    if index < 0 or version > state.version:
                        continue
                    cursor = head.at(version)
                    if state.directory:
                        bucket = state.buckets[index]
                        if bucket.entry not in entries:
                            continue
                        if child is None or child.get_id() != bucket.handle:
                            child = _resolve(reader.h, bucket.handle)
                        session = cursor.get_instance(reader.session)
                        change = session.get_property_or("child_change").value
                        fixed, key = child.at(change), bucket.sample
                    else:
                        fixed, key, _ = reader._snapshot(head, state, version)
                    record = fixed.record(key)
                    sample = record["properties"]
                    if sample["received"] == stamp:
                        values[point] = (
                            sample["cpu"],
                            sample["total"],
                            sample["available"],
                            sample["gap"],
                            core_values(record),
                            counters(
                                io_values(sample),
                                int(sample["clock"]["$bigint"]),
                                sample["epoch"],
                            ),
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

    def __init__(self, root, refresh):
        self.root, self.refresh = root, refresh
        self.lock = threading.Lock()
        self.recent = OrderedDict()
        self.system = {}
        self.fetching = False
        self.points = []
        self.ages = {}
        self.ready = self.skipped = False
        self.stop = None
        self.last = None

    def close(self):
        with self.lock:
            if self.stop:
                self.stop.set()
            self.points.clear()
            self.recent.clear()
            self.system.clear()
            self.fetching = False
            self.ages.clear()
            self.last = self.stop = None
            self.ready = False

    def observe(self, view):
        with self.lock:
            point = position(view)
            if (
                self.last
                and self.last.version == view.version
                and self.last.floor == view.floor
            ):
                return
            rebuild = (
                self.last is None
                or view.floor != self.last.floor
                or view.previous != self.last.version
            )
            self.last = view
            self.recent[point] = view
            if len(self.recent) > 60:
                self.recent.popitem(last=False)
            if rebuild:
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
            insort(self.points, point)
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
                self.points = [
                    p
                    for p in self.points
                    if p[1] not in self.ages or p[0] + self.ages[p[1]] > now
                ]

                if self.system:
                    self.system = {
                        p: data
                        for p, data in self.system.items()
                        if p[1] not in self.ages or p[0] + self.ages[p[1]] > now
                    }

    def _load(self, host, stop):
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

    def window(self, view, seconds, *, cores=False, io=False):
        """Return time-ordered observations ending at the graph slider position."""
        end = position(view)
        with self.lock:
            start = bisect_left(self.points, (end[0] - seconds,)) if seconds else 0
            points = self.points[start : bisect_right(self.points, end)]
            if self.ages:
                now = time.time()
                points = [
                    p
                    for p in points
                    if p[1] not in self.ages or p[0] + self.ages[p[1]] > now
                ]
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
                or (cores and self.system[p] is not None and self.system[p][4] is None)
                or (io and self.system[p] is not None and self.system[p][5] is None)
            ]
            if missing and self.ready and not self.fetching:
                self.fetching = True
                threading.Thread(
                    target=self._fetch,
                    args=(missing, self.stop),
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

    def _fetch(self, missing, stop):
        def publish(batch):
            with self.lock:
                if stop.is_set():
                    return
                self.system.update(batch)
            self.refresh()

        try:
            values = system_values(self.root, missing, stop, publish)
        except Exception:  # noqa: BLE001 - let the graph report incomplete history
            values = {}
        with self.lock:
            if stop.is_set():
                return
            for p in missing:
                if p in values:
                    self.system[p] = values[p]
                elif p not in self.system:
                    self.system[p] = None
                elif self.system[p] and self.system[p][4] is None:
                    self.system[p] = (*self.system[p][:4], (), {})
                    self.skipped = True
            self.fetching = False
        self.refresh()

    def scale(self, tip, selected):
        with self.lock:
            end = bisect_right(self.points, tip)
            back = max(0, end - bisect_right(self.points, selected)) if selected else 0
            return max(0, end - 1), back

    def target(self, tip, back):
        with self.lock:
            index = bisect_right(self.points, tip) - 1 - back
            return self.points[index] if index >= 0 else None

    def cached(self, point):
        with self.lock:
            return self.recent.get(point)


class HistoryWorker:
    """One running request and at most one queued destination for a panel."""

    def __init__(self, source, deliver, *, system_only=False):
        self.system_only = system_only
        self.source, self.deliver = source, deliver
        self.pool = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="gadren-history"
        )
        self.rows = HistoryRows()
        self.pending = self.stop = None

    def cancel(self):
        if self.stop:
            self.stop.set()
            self.pending.cancel()
            self.stop = self.pending = None

    def close(self):
        self.cancel()
        self.pool.shutdown(wait=False, cancel_futures=True)

    def submit(self, point):
        self.cancel()
        self.stop = threading.Event()
        self.pending = self.pool.submit(self._read, self.stop, point)
        self.pending.add_done_callback(self.deliver)

    def _read(self, stop, point):
        def check():
            if stop.is_set():
                raise CancelledError

        root, name = self.source.root, self.source.name
        if stop.wait(0.08):  # Coalesce rapid thumb movement and key repeats.
            raise CancelledError
        _, recording, version = point
        if recording not in sessions(root):
            return None, False
        with Reader(root, name) as primary:
            machine, _ = primary.metadata()
        check()
        with Reader(root, recording, charts=True) as reader:
            if reader.metadata()[0].host != machine.host:
                return None, False
            result = reader.read(
                at=version,
                system_only=self.system_only,
                history=self.rows,
                reuse=self.source.timeline.cached(point),
                check=check,
            )
        return (result if result.sample else None), self.source.timeline.skipped
