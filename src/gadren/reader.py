"""Read retained recordings and follow committed directory changes."""

from __future__ import annotations

import sys
import time
from contextlib import AbstractContextManager, aclosing
from typing import TYPE_CHECKING

import msgspec
from gyldan_core import graph
from gyldan_shared import Catalog

from .model import Snapshot
from .recording_schema import (
    View,
    _entries,
    _publications,
    _resolve,
    _state,
    core_values,
    io_values,
    machine_record,
)
from .records import (
    HistoryRows,
    ProcessView,
    read_namespaces,
)

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from pathlib import Path

    from gyldan_shared import CoreHandle

    from ._types import Check, Fields, Point, TrendPoint
    from .model import Row
    from .recording_schema import Bucket, Machine, State


class Reader(AbstractContextManager["Reader"]):
    """Resolve visibility on every request. Published samples never mutate."""

    def __init__(self, root: Path, name: str, *, charts: bool = False) -> None:
        self.charts = charts
        self.name = name
        self.catalog = Catalog(root)
        self.db = self.catalog.open(name=name, read_only=True)
        self.h = self.db.get_handle("main")
        self.session = self.h.records("Session")[0]["id"]
        self.data: CoreHandle | None = None
        self.cached_handle: str | None = None
        self.sample: str | None = None
        self.machine_id = self.h.records("Machine")[0]["id"]
        self.processes = ProcessView()
        self.cached: View | None = None

    def metadata(self) -> tuple[Machine, State]:
        head = self.h.snapshot(committed=True)
        state = _state(head, self.session)
        machine = machine_record(head, self.machine_id)
        return machine, state

    def before(
        self,
        cursor: Point,
        now: float,
        *,
        history: HistoryRows | None = None,
        check: Check = lambda: None,
    ) -> View | None:
        """Find a retained sample before (receipt time, recording, version)."""
        machine, state = self.metadata()
        if not state.version or not state.buckets:
            return None
        # Each Session cursor identifies one committed sample. Search session
        # states, including intervening non-sample commits, before replaying.
        low, high = state.buckets[0].first, state.version
        version = None
        if (state.received, self.name, state.version) < cursor:
            return self.read(at=state.version, now=now, history=history, check=check)
        while low <= high:
            mid = (low + high) // 2
            candidate = _state(self.h.at(mid), self.session)
            if (candidate.received, self.name, candidate.version) < cursor:
                version = candidate.version
                low = mid + 1
            else:
                high = mid - 1
        if version is None:
            return None
        result = self.read(at=version, now=now, history=history, check=check)
        if result.sample and result.machine.host == machine.host:
            return result
        return None

    def _snapshot(
        self, head: CoreHandle, state: State, version: int
    ) -> tuple[CoreHandle, str, str]:
        # Resolve the cursor from main, never from a child's unpublished tip.
        if not state.directory:
            if self.sample is None:
                self.sample = head.records("Sample")[0]["id"]
            assert self.sample is not None
            return (
                (head if version == state.version else self.h.at(version)),
                self.sample,
                "",
            )
        cursor = (
            state
            if version == state.version
            else _state(self.h.at(version), self.session)
        )
        if cursor.version != version or not cursor.buckets:
            raise ValueError("unknown sample cursor")
        bucket = cursor.buckets[-1]
        if self.data is None or self.data.get_id() != bucket.handle:
            self.data = _resolve(self.h, bucket.handle)
        fixed = self.data.snapshot(committed=True)
        if fixed.change != cursor.child_change:
            fixed = self.data.at(cursor.child_change)
        return fixed, bucket.sample, bucket.handle

    def _trend(
        self,
        head: CoreHandle,
        state: State,
        handles: set[str],
        version: int,
        entry: Fields,
        cutoff: float,
        reuse: View | None,
        check: Check,
    ) -> tuple[TrendPoint, ...]:
        """Return up to 60 contiguous system observations ending at the selected sample."""
        previous = entry["previous"]
        point = (
            version,
            entry["received"],
            entry["cpu"],
            entry["total"],
            entry["available"],
        )
        if entry["gap"] or not previous:
            return (point,)

        # A live tick normally only appends a single point. Check visibility
        # against today's directory even for previously observed samples.
        def bucket_at(value: int) -> Bucket | None:
            return next((b for b in reversed(state.buckets) if value >= b.first), None)

        points = [point]
        cache = (
            {p[0]: p for p in reuse.trend}
            if reuse and reuse.recording == self.name
            else {}
        )
        child = self.data
        while previous and len(points) < 60:
            check()
            bucket = bucket_at(previous)
            if bucket is None or bucket.handle not in handles:
                break
            if reuse is not None and previous in cache:
                for prior in reversed(reuse.trend):
                    if prior[0] > previous:
                        continue
                    bucket = bucket_at(prior[0])
                    if (
                        not bucket
                        or bucket.handle not in handles
                        or prior[1] <= cutoff
                        or len(points) == 60
                    ):
                        break
                    points.append(prior)
                break
            # Only follow published main cursors. A child can contain a newer
            # unannounced write and its change numbers are local to that child.
            cursor = head.at(previous)
            session = cursor.get_instance(self.session)
            if session.get_property_or("version").value != previous:
                break
            if child is None or child.get_id() != bucket.handle:
                child = _resolve(self.h, bucket.handle)
            change = session.get_property_or("child_change").value
            sample = child.at(change).get_instance(bucket.sample)
            stamp = sample.get_property_or("received").value
            if stamp <= cutoff:
                break
            points.append(
                (
                    previous,
                    stamp,
                    *(
                        sample.get_property_or(k).value
                        for k in ("cpu", "total", "available")
                    ),
                )
            )
            if sample.get_property_or("gap").value:
                break
            previous = sample.get_property_or("previous").value
        return tuple(reversed(points))

    def read(
        self,
        offset: int = 0,
        now: float | None = None,
        *,
        at: int | None = None,
        history: HistoryRows | None = None,
        reuse: View | None = None,
        system_only: bool = False,
        check: Check = lambda: None,
    ) -> View:
        now = time.time() if now is None else now
        head = self.h.snapshot(committed=True)
        state = _state(head, self.session)
        m = machine_record(head, self.machine_id)
        entries = _entries(head, state)
        visible = [
            b
            for b in state.buckets
            if (not state.directory or b.entry in entries)
            and (not m.age or b.start + m.bucket > now - m.age)
        ]
        current_handles = {b.handle for b in visible}
        if self.data is not None and self.data.get_id() not in current_handles:
            self.data = None
        if self.cached_handle not in current_handles:
            self.cached = None
            self.processes = ProcessView()
            self.cached_handle = None
        empty = View(
            m,
            state.status if not state.version else "outside retention",
            offset=offset,
            recording=self.name,
        )
        if not visible:
            return empty
        floor = visible[0].first
        version = state.version if at is None else at
        if at is not None and not floor <= at <= state.version:
            return empty
        for step in range(offset + 1):
            if version < floor:
                return empty
            bucket = next(
                (b for b in reversed(state.buckets) if b.first <= version), None
            )
            if bucket is None or bucket.handle not in current_handles:
                return empty
            fixed, sample_id, handle_id = self._snapshot(head, state, version)
            if step < offset:
                version = fixed.record(sample_id)["properties"]["previous"]
        latest = not offset and at is None
        record = fixed.record(sample_id)
        entry = record["properties"]
        if latest and self.cached_handle != handle_id:
            self.cached_handle = handle_id
            self.processes = ProcessView()
            self.cached = None
        if m.age and now - entry["received"] >= m.age:
            return empty
        local = _publications.get(entry["commit_id"]) if latest else None
        if (
            not latest
            and reuse is not None
            and reuse.recording == self.name
            and reuse.version == version
            and reuse.commit_id == entry["commit_id"]
            and reuse.sample is not None
        ):
            sample, exits = reuse.sample, reuse.exits
        elif local is not None:
            sample = msgspec.structs.replace(
                local.current, rows=local.current.rows.copy()
            )
            exits = local.exits.copy()
        elif latest and self.cached and version == self.cached.version:
            assert self.cached.sample is not None
            sample, exits = self.cached.sample, self.cached.exits
        else:
            if system_only:
                rows: dict[int, Row] = {}
                exits = {}
            elif latest:
                rows, exits = self.processes.read(fixed, version)
            else:
                rows, exits = (history or HistoryRows()).read(
                    self.data, fixed, version, check
                )
            sample = Snapshot(
                entry["epoch"],
                entry["seq"],
                int(entry["clock"]["$bigint"]),
                entry["cpu"],
                entry["total"],
                entry["available"],
                rows,
                int(entry["wall"]["$bigint"]),
                core_values(record),
                read_namespaces(fixed, rows, entry["boot"]),
                io_values(entry),
            )
        trend: tuple[TrendPoint, ...] = ()
        if self.charts and state.directory:
            trend = self._trend(
                head,
                state,
                current_handles,
                version,
                entry,
                now - m.age if m.age else float("-inf"),
                self.cached if latest else reuse,
                check,
            )
        result = View(
            m,
            state.status,
            sample,
            version,
            entry["received"],
            entry["boot"],
            entry["gap"],
            state.gaps,
            exits,
            offset or int(at is not None),
            sum(b.size for b in visible),
            entry["gap_since"],
            entry.get("reason", ""),
            self.name,
            entry["commit_id"],
            entry["previous"],
            floor,
            trend,
        )
        if not offset and at is None:
            self.cached = result
        return result

    async def watch(self) -> AsyncGenerator[View, None]:
        rules = [graph.Rule("session", graph.Scan("Session"))]
        if self.metadata()[1].directory:
            rules.append(graph.Rule("directory", graph.Scan("Folder")))
        selection = graph.Selection(tuple(rules))
        async with (
            self.catalog.open_changes(self.db.database_id(), interval=0.5) as changes,
            aclosing(graph.watch_selection(changes, self.h, selection)) as events,
        ):
            async for _ in events:
                yield self.read()

    def __exit__(self, *args: object) -> None:
        self.db.close()


def usage(root: Path, name: str) -> str:
    """Report retained payload separately from the current filesystem footprint."""
    with Reader(root, name) as reader:
        view = reader.read()
    files = [f.stat() for f in (root / ".gyldan").glob(name + ".*") if f.is_file()]
    allocated: int | str = "unknown"
    if sys.platform != "win32":
        if files and hasattr(files[0], "st_blocks"):
            allocated = sum(s.st_blocks * 512 for s in files)
    return (
        f"host={view.machine.host or 'local'} status={view.status} "
        f"retained={view.logical} files={sum(s.st_size for s in files)} allocated={allocated}"
    )
