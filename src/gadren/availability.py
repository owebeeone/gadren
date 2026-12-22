"""Observed sample intervals for an Inspector, indexed on its machine timeline."""

from __future__ import annotations

import threading
from bisect import bisect_left, bisect_right
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import TYPE_CHECKING

from gyldan_core import PropertyKey, PropertyType

from .history import READ_ERRORS
from .process_chart import _matches
from .reader import Reader

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from ._types import Point
    from .backfill import Identity
    from .recording_schema import View

type Interval = tuple[int, int]


@dataclass(frozen=True)
class Track:
    """Inclusive intervals in oldest-first order. Exit events are not readings."""

    runs: tuple[Interval, ...] = ()
    exits: tuple[int, ...] = ()
    pending: bool = False
    partial: bool = False

    def nearest(self, index: int, direction: int = 0) -> int | None:
        """Snap to the closer endpoint, preferring the earlier one on a tie."""
        i = bisect_right(self.runs, index, key=lambda run: run[0])
        left = self.runs[i - 1][1] if i else None
        if left is not None and index <= left:
            return index
        right = self.runs[i][0] if i < len(self.runs) else None
        if direction < 0 or (not direction and right is None):
            return left
        if direction > 0 or left is None:
            return right
        assert right is not None
        return left if index - left <= right - index else right

    def combine(self, other: Track) -> Track:
        """Union overlapping verified samples, preserving breaks between runs."""
        merged: list[Interval] = []
        for start, end in sorted(self.runs + other.runs):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
            else:
                merged.append((start, end))
        return Track(
            tuple(merged),
            tuple(sorted(set(self.exits + other.exits))),
            self.pending or other.pending,
            self.partial or other.partial,
        )

    def through(self, index: int) -> Track:
        """Limit marks to the slider's displayed live sample during delivery."""
        return Track(
            tuple((a, min(b, index)) for a, b in self.runs if a <= index),
            tuple(i for i in self.exits if i <= index),
            self.pending,
            self.partial,
        )

    def trim(self, count: int) -> Track:
        return Track(
            tuple((max(0, a - count), b - count) for a, b in self.runs if b >= count),
            tuple(i - count for i in self.exits if i >= count),
            self.pending,
            self.partial,
        )

    def add(self, index: int, view: View, identity: Identity) -> Track:
        boot, pid, birth = identity
        if view.boot != boot or view.sample is None:
            return self
        row = view.sample.rows.get(pid)
        if row and row.birth == birth:
            runs = self.runs
            if runs and runs[-1][1] == index - 1 and not view.gap:
                runs = (*runs[:-1], (runs[-1][0], index))
            else:
                runs = (*runs, (index, index))
            return Track(runs, self.exits, self.pending, self.partial)
        exited = view.exits.get(pid)
        if exited and exited.birth == birth:
            return Track(self.runs, (*self.exits, index), self.pending, self.partial)
        return self


def read_track(
    root: Path,
    points: Sequence[Point],
    identity: Identity,
    stop: threading.Event,
    publish: Callable[[Track], None] | None = None,
    *,
    offset: int = 0,
) -> Track:
    """Read only this PID's lifetime fields once per visible bucket."""
    boot, pid, birth = identity
    groups: dict[str, list[tuple[int, Point]]] = {}
    for index, point in enumerate(points, offset):
        groups.setdefault(point[1], []).append((index, point))
    runs: list[Interval] = []
    exits: set[int] = set()
    partial = False
    for name, samples in reversed(groups.items()):
        if stop.is_set():
            break
        try:
            with Reader(root, name) as reader:
                head = reader.h.snapshot(committed=True)
                state = reader.state_at(head)
                versions = [p[2] for _, p in samples]
                stamps = [p[0] for _, p in samples]
                for bucket in reversed(state.buckets):
                    if stop.is_set():
                        break
                    lo = bisect_left(versions, bucket.first)
                    hi = bisect_right(versions, bucket.last or state.version)
                    if hi <= lo:
                        continue
                    before = len(runs), len(exits)
                    child = reader.child(bucket.handle)
                    fixed = child.at(reader.change_at(head, bucket, versions[hi - 1]))
                    for key, fields in _matches(
                        fixed,
                        "Process",
                        "pid",
                        pid,
                        PropertyType.NUMBER,
                        ("boot", "birth", "observed_at", "closed_at", "exit_version"),
                    ):
                        if fields["boot"] != boot or fields["birth"] != birth:
                            continue
                        first = bisect_left(stamps, fields["observed_at"], lo, hi)
                        closed = fields.get("closed_at")
                        end = (
                            bisect_left(stamps, closed, lo, hi)
                            if closed is not None
                            else hi
                        )
                        exit_version = fields.get("exit_version")
                        if exit_version is not None:
                            end = bisect_left(versions, exit_version, lo, hi)
                            if end < hi and versions[end] == exit_version:
                                exits.add(samples[end][0])
                        # Timestamps can tie. Resolve only ambiguous boundaries
                        # from the record's indexed property changes.
                        for field, at in (("observed_at", first), ("closed_at", end)):
                            if (
                                at + 1 >= hi
                                or stamps[at] != stamps[at + 1]
                                or (field == "closed_at" and exit_version is not None)
                            ):
                                continue
                            changes = fixed.iterator_for(
                                {PropertyKey(key, field, None)}
                            )
                            change = next(iter(changes), None)
                            if change is not None:
                                v = bucket.first + change.change - 1
                                if field == "observed_at":
                                    first = bisect_left(versions, v, lo, hi)
                                else:
                                    end = bisect_left(versions, v, lo, hi)
                        # Separate interleaved recordings and status-only gaps.
                        for j in range(first, end):
                            n = samples[j][0]
                            if (
                                j > first
                                and n == samples[j - 1][0] + 1
                                and versions[j] == versions[j - 1] + 1
                            ):
                                runs[-1] = (runs[-1][0], n)
                            else:
                                runs.append((n, n))
                    if publish and before != (len(runs), len(exits)):
                        publish(
                            Track(
                                tuple(sorted(runs)), tuple(sorted(exits)), pending=True
                            )
                        )
        except READ_ERRORS:
            partial = True
    return Track(tuple(sorted(runs)), tuple(sorted(exits)), partial=partial)


@dataclass
class _Entry:
    track: Track
    stop: threading.Event
    trimmed: int = 0


class Availability:
    """Shared by Inspectors on one feed. Call from under the timeline lock."""

    def __init__(
        self, root: Path, lock: threading.Lock, refresh: Callable[[], None]
    ) -> None:
        self.root, self.lock, self.refresh = root, lock, refresh
        self.entries: OrderedDict[Identity, _Entry] = OrderedDict()
        self.pool: ThreadPoolExecutor | None = None

    def clear(self) -> None:
        for entry in self.entries.values():
            entry.stop.set()
        self.entries.clear()
        if self.pool:
            self.pool.shutdown(wait=False, cancel_futures=True)
            self.pool = None

    def trim(self, count: int) -> None:
        for entry in self.entries.values():
            entry.trimmed += count
            entry.track = entry.track.trim(count)

    def observe(self, index: int, view: View) -> None:
        for identity, entry in self.entries.items():
            entry.track = entry.track.add(index, view, identity)

    def get(self, identity: Identity, points: list[Point], earliest: float) -> Track:
        if identity in self.entries:
            self.entries.move_to_end(identity)
            return self.entries[identity].track
        if len(self.entries) >= 32:
            self.entries.popitem(last=False)[1].stop.set()
        entry = _Entry(Track(pending=True), threading.Event())
        self.entries[identity] = entry
        if self.pool is None:
            self.pool = ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="gadren-lifetime"
            )
        # Track runs and exit ticks use absolute slider positions.
        offset = bisect_left(points, (earliest,))
        self.pool.submit(self._read, identity, tuple(points[offset:]), entry, offset)
        return entry.track

    def _read(
        self, identity: Identity, points: tuple[Point, ...], entry: _Entry, offset: int
    ) -> None:
        def publish(past: Track) -> None:
            with self.lock:
                if entry.stop.is_set():
                    return
                merged = entry.track.combine(past.trim(entry.trimmed))
                entry.track = Track(
                    merged.runs, merged.exits, past.pending, past.partial
                )
            self.refresh()

        try:
            past = read_track(
                self.root, points, identity, entry.stop, publish, offset=offset
            )
        except Exception:  # noqa: BLE001 - keep verified live observations usable
            past = Track(partial=True)
        publish(past)
