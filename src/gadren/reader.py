"""Read retained recordings and follow committed directory changes."""

from __future__ import annotations

import sys
import time
from contextlib import AbstractContextManager, aclosing
from typing import TYPE_CHECKING

import msgspec
from gyldan_core import PropertyKey, graph
from gyldan_shared import Catalog

from . import position_cache
from .database import Lease
from .directory import acquire, directory_state
from .model import Snapshot
from .recording_schema import (
    DATABASE,
    SESSION_FIELDS,
    State,
    View,
    _entries,
    _publications,
    _state,
    core_values,
    database_name,
    io_values,
    machine_record,
)
from .records import (
    HistoryRows,
    ProcessView,
    _properties,
    read_namespaces,
)

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Iterator
    from pathlib import Path

    from gyldan_shared import CoreHandle

    from ._types import Check, Fields, Point, TrendPoint
    from .model import Row
    from .recording_schema import Bucket, Machine


_CURSOR_FIELDS = ("recording", *(k for k in SESSION_FIELDS if k != "buckets"))


class Reader(AbstractContextManager["Reader"]):
    """Resolve visibility on every request. Published samples never mutate."""

    def __init__(
        self, root: Path, name: str, *, charts: bool = False, isolated: bool = False
    ) -> None:
        self.charts = charts
        self.name = name
        self.catalog = Catalog(root)
        database = database_name(name)
        self.shared = database == DATABASE
        self._lease = acquire(lambda: Lease(self.catalog, database, isolated=isolated))
        try:
            self.h = acquire(self._lease.session.get_handle)
            self.session, self.machine_id = self._identities()
        except BaseException:
            self._lease.close()
            raise
        self._directory: State | None = None
        self._revision = -1
        self.retained: set[str] | None = None
        self.children: dict[str, CoreHandle] = {}
        self.links: dict[tuple[str, str, int, int], tuple[int, tuple[str, ...]]] = {}
        self._tip: CoreHandle | None = None
        self._committed: CoreHandle | None = None
        self.data: CoreHandle | None = None
        self.cached_handle: str | None = None
        self.sample: str | None = None
        self.processes = ProcessView()
        self.cached: View | None = None

    def _identities(self) -> tuple[str, str]:
        if not self.shared:
            return self.h.records("Session")[0]["id"], self.h.records("Machine")[0][
                "id"
            ]
        for run in self.h.snapshot(committed=True).records("Recording"):
            if run["properties"]["name"] == self.name:
                return run["id"], run["properties"]["machine"]["$ref"]
        raise ValueError("unknown recording")

    def child(self, identity: str) -> CoreHandle:
        """Cache handle wrappers for this reader's native session."""
        if identity not in self.children:
            if self.shared and (lookup := getattr(self.h, "child_by_id", None)):
                self.children[identity] = lookup(identity)
                return self.children[identity]
            # Older providers enumerate eagerly, even for the first match.
            # Legacy nested recordings also require traversal.
            self.children = {
                h.get_id(): h
                for h in self.h.iterator()
                if self.retained is None or h.get_id() in self.retained
            }
        return self.children[identity]

    def _manifest(self, head: CoreHandle) -> State:
        if self._directory is None or self._revision != head.change:
            state = directory_state(head, self.session)
            retained = self.retained = {b.handle for b in state.buckets}
            self.children = {
                key: h for key, h in self.children.items() if key in retained
            }
            if state.buckets:
                active = state.buckets[-1].handle
                if self._tip is None or self._tip.get_id() != active:
                    self._tip = self.child(active)
            else:
                self._tip = None
            self._directory = state
            self._revision = head.change
        return self._directory

    def state_at(self, head: CoreHandle) -> State:
        if not self.shared:
            return _state(head, self.session)
        state = self._manifest(head)
        if self._tip is None:
            self._committed = None
            return state
        bucket = state.buckets[-1]
        self._committed = self._tip.snapshot(committed=True)
        fields = _properties(self._committed.get_instance(bucket.cursor), _CURSOR_FIELDS)
        if fields.pop("recording") != self.session:
            raise ValueError("mismatched recording cursor")
        if bucket.last:
            # If the active entry was withdrawn, the last sealed bucket
            # remains browseable but cannot become live again.
            fields["status"] = "retired"
        newest = msgspec.structs.replace(bucket, size=fields.pop("active_bytes"))
        return State(buckets=[*state.buckets[:-1], newest], **fields)

    def metadata(self) -> tuple[Machine, State]:
        head = self.h.snapshot(committed=True)
        return machine_record(head, self.machine_id), self.state_at(head)

    def sample_positions(self, stop: Check) -> Iterator[Point]:
        """Read only published version changes, skipping status-only transactions."""
        head = self.h.snapshot(committed=True)
        state = self.state_at(head)
        if self.shared:
            for bucket in state.buckets:
                stop()
                child = self.child(bucket.handle)
                version = min(bucket.last or state.version, state.version)
                path = position_cache.location(self.session, bucket.handle, bucket.sample)
                prefix = position_cache.load(path, bucket.first, version)
                tail: list[tuple[float, int]] = []
                points = []
                token = ""
                # The published samples already form a linked history. Native
                # iterator_for eagerly materializes every matching transaction
                # under the shared connection lock, starving the live reader
                # and writer while an old bucket is indexed.
                while version >= bucket.first:
                    stop()
                    fixed = child.at(version - bucket.first + 1)
                    sample = fixed.get_instance(bucket.sample)
                    # Only splice at a reachable immutable commit. The same
                    # version number alone can also occur on a restored fork.
                    boundary = prefix is not None and prefix.points[-1][1] == version
                    if not tail or boundary:
                        prop = sample.get_property_or("commit_id")
                        identity = prop.value if prop else ""
                        if not tail:
                            token = identity
                        if boundary and prefix and identity == prefix.token:
                            points = prefix.points
                            break
                    stamp = sample.get_property_or("received").value
                    tail.append((stamp, version))
                    previous = sample.get_property_or("previous").value
                    if previous >= version:
                        raise ValueError("sample history does not move backwards")
                    version = previous
                stop()
                points.extend(reversed(tail))
                if tail and token:
                    position_cache.save(path, position_cache.Prefix(token, points))
                for stamp, change in points:
                    yield stamp, self.name, change
        else:
            entries = _entries(head, state)
            for cursor in head.iterator_for(
                {PropertyKey(self.session, "version", None)}
            ):
                stop()
                found = next(
                    (b for b in reversed(state.buckets) if b.first <= cursor.change),
                    None,
                )
                if found and (not state.directory or found.entry in entries):
                    stamp = (
                        cursor.get_instance(self.session)
                        .get_property_or("received")
                        .value
                    )
                    yield stamp, self.name, cursor.change

    def change_at(self, head: CoreHandle, bucket: Bucket, version: int) -> int:
        if self.shared:
            return version - bucket.first + 1
        session = head.at(version).get_instance(self.session)
        return int(session.get_property_or("child_change").value)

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
            if self.shared:
                bucket = next(b for b in reversed(state.buckets) if b.first <= mid)
                child = self.child(bucket.handle)
                # A withdrawn middle bucket can leave a hole in the search.
                change = min(child.change, mid - bucket.first + 1)
                props = child.at(change).record(bucket.cursor)["properties"]
                received, number = props["received"], props["version"]
            else:
                candidate = _state(self.h.at(mid), self.session)
                received, number = candidate.received, candidate.version
            if (received, self.name, number) < cursor:
                version = number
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
        if self.shared:
            bucket = next(b for b in reversed(state.buckets) if b.first <= version)
            if self.data is None or self.data.get_id() != bucket.handle:
                self.data = (
                    self._tip
                    if bucket is state.buckets[-1]
                    else self.child(bucket.handle)
                )
            assert self.data is not None
            if version == state.version:
                # The cursor and rows came from one snapshot. Status-only
                # commits leave the last sample and its process rows intact.
                assert self._committed is not None
                return self._committed, bucket.sample, bucket.handle
            change = self.change_at(head, bucket, version)
            fixed = self.data.at(change)
            if (
                fixed.get_instance(bucket.cursor).get_property_or("version").value
                != version
            ):
                raise ValueError("unknown sample cursor")
            return fixed, bucket.sample, bucket.handle
        # Older recordings published each sample on Main.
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
            self.data = self.child(bucket.handle)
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
            if (
                bucket is None
                or bucket.handle not in handles
                or (bucket.last and previous > bucket.last)
            ):
                break
            if reuse is not None and previous in cache:
                for prior in reversed(reuse.trend):
                    if prior[0] > previous:
                        continue
                    bucket = bucket_at(prior[0])
                    if (
                        not bucket
                        or bucket.handle not in handles
                        or (bucket.last and prior[0] > bucket.last)
                        or prior[1] <= cutoff
                        or len(points) == 60
                    ):
                        break
                    points.append(prior)
                break
            if child is None or child.get_id() != bucket.handle:
                child = self.child(bucket.handle)
            change = self.change_at(head, bucket, previous)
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
        state = self.state_at(head)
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
            if (
                bucket is None
                or bucket.handle not in current_handles
                or (bucket.last and version > bucket.last)
            ):
                return empty
            fixed, sample_id, handle_id = self._snapshot(head, state, version)
            if step < offset:
                version = fixed.record(sample_id)["properties"]["previous"]
        latest = not offset and at is None
        # The committed token is the authority even when the recorder is local.
        # A missed publication (including another process) uses the full record.
        local = None
        if latest and self.shared and not system_only and _publications:
            token = fixed.get_instance(sample_id).get_property_or("commit_id")
            if token is not None:
                local = _publications.get(token.value)
        if local is None:
            record = fixed.record(sample_id)
            entry = record["properties"]
        else:
            entry = local.fields
        if latest and self.cached_handle != handle_id:
            self.cached_handle = handle_id
            self.processes = ProcessView()
            self.cached = None
        if m.age and now - entry["received"] >= m.age:
            return empty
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
            frozenset(entries),
        )
        if not offset and at is None:
            self.cached = result
        return result

    async def watch(self) -> AsyncGenerator[View, None]:
        if self.shared:
            from .recording_changes import changes_for

            with changes_for(self.catalog, self.session) as changes:
                async for _ in changes:
                    yield self.read()
            return
        rules = [graph.Rule("session", graph.Scan("Session"))]
        if self.metadata()[1].directory:
            rules.append(graph.Rule("directory", graph.Scan("Folder")))
        selection = graph.Selection(tuple(rules))
        async with (
            self.catalog.open_changes(
                self._lease.session.database_id(), interval=0.5
            ) as changes,
            aclosing(graph.watch_selection(changes, self.h, selection)) as events,
        ):
            async for _ in events:
                yield self.read()

    def __exit__(self, *args: object) -> None:
        self._lease.close()


def usage(root: Path, name: str) -> str:
    """Report retained payload separately from the current filesystem footprint."""
    with Reader(root, name) as reader:
        view = reader.read(system_only=True)
    label = DATABASE if reader.shared else name
    files = [f.stat() for f in (root / ".gyldan").glob(label + ".*") if f.is_file()]
    allocated: int | str = "unknown"
    if sys.platform != "win32":
        if files and hasattr(files[0], "st_blocks"):
            allocated = sum(s.st_blocks * 512 for s in files)
    scope = "database_" if reader.shared else ""
    return (
        f"host={view.machine.host or 'local'} status={view.status} "
        f"retained={view.logical} database={label} "
        f"{scope}files={sum(s.st_size for s in files)} {scope}allocated={allocated}"
    )
