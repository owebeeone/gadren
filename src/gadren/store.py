"""Gyldan Shared. Publish independent time buckets through a live directory."""

import copy
import time
import uuid
from contextlib import AbstractContextManager, aclosing
from pathlib import Path
from weakref import WeakValueDictionary

import msgspec
from gyldan_core import HandleEnum, graph
from gyldan_shared import Catalog

from .model import Batch, Row, Snapshot, SystemIO, reduce_batch
from .records import (
    HistoryRows,
    ProcessView,
    define_processes,
    read_namespaces,
    set_changes,
    write_namespaces,
    write_rows,
)

encode = msgspec.msgpack.encode


def default_store():
    return Path.home() / ".gadren" / "records"


MACHINE_FIELDS = {
    "host": "string",
    "interval_ms": "number",
    "bucket": "number",
    "age": "number",
    "size": "number",
    "environment": "string",
    "version": "string",
    "metrics_only": "boolean",
    "machine_id": "string",
}
SESSION_FIELDS = {
    "started": "number",
    "stopped": "number",
    "status": "string",
    "version": "number",
    "received": "number",
    "epoch": "string",
    "sequence": "number",
    "gaps": "number",
    "buckets": "string",
    "directory": "string",
    "child_change": "number",
    "active_bytes": "number",
}
SAMPLE_FIELDS = {
    **dict.fromkeys(SystemIO.__struct_fields__, "number"),
    "received": "number",
    "previous": "number",
    "boot": "string",
    "epoch": "string",
    "seq": "number",
    "clock": "bigint",
    "wall": "bigint",
    "cpu": "number",
    "cpu_per_core": {
        "property_type": "number",
        "shape": "list",
        "element_type": "number",
    },
    "total": "number",
    "available": "number",
    "gap": "boolean",
    "gap_since": "number",
    "reason": "string",
    "commit_id": "string",
}


def io_values(entry):
    return SystemIO(**{key: entry.get(key) for key in SystemIO.__struct_fields__})


def core_values(record):
    return tuple(item["value"] for item in record["keyed"].get("cpu_per_core", ()))


class Machine(msgspec.Struct, frozen=True):
    host: str = ""
    interval_ms: int = 1000
    bucket: int = 3600
    age: int = 0
    size: int = 0
    environment: str = ""
    version: str = ""
    metrics_only: bool = False
    machine_id: str = "local"

    def __post_init__(self):
        if (
            not 250 <= self.interval_ms <= 60000
            or self.bucket <= 0
            or min(self.age, self.size) < 0
        ):
            raise ValueError("invalid monitoring policy")


class Bucket(msgspec.Struct):
    start: int
    first: int
    size: int = 0
    handle: str = ""
    sample: str = ""
    entry: str = ""


class State(msgspec.Struct):
    status: str = "starting"
    version: int = 0
    received: float = 0
    buckets: list[Bucket] = msgspec.field(default_factory=list)
    gaps: int = 0
    started: float = msgspec.field(default_factory=time.time)
    stopped: float = 0
    epoch: str = ""
    sequence: int = -1
    directory: str = ""
    child_change: int = 0


class Publication(msgspec.Struct, weakref=True):
    batch: Batch
    current: Snapshot
    fields: dict
    staged: dict | None = None
    namespaces: dict = msgspec.field(default_factory=dict)
    exits: dict[int, Row] = msgspec.field(default_factory=dict)


# A combined viewer may reuse the reducer's immutable rows only after the
# live query has resolved the same durable, visible child and commit token.
# Writers retain one publication each. This cache never drives delivery.
_publications = WeakValueDictionary()


def fresh(machine, status, received, now):
    return (
        status == "recording"
        and 0 <= now - received <= 3 * machine.interval_ms / 1000
        and (not machine.age or now - received < machine.age)
    )


class View(msgspec.Struct, frozen=True):
    machine: Machine
    status: str
    sample: Snapshot | None = None
    version: int = 0
    received: float = 0
    boot: str = ""
    gap: bool = False
    gaps: int = 0
    exits: dict[int, Row] = msgspec.field(default_factory=dict)
    offset: int = 0
    logical: int = 0
    gap_since: float = 0
    reason: str = ""
    recording: str = ""
    commit_id: str = ""
    previous: int = 0
    floor: int = 0
    trend: tuple = ()

    def live(self, now=None):
        now = time.time() if now is None else now
        return (
            self.sample is not None
            and self.offset == 0
            and fresh(self.machine, self.status, self.received, now)
        )


def sessions(root: Path):
    if not root.is_dir():
        return []
    return sorted(
        (d.name for d in Catalog(root).databases() if d.name.startswith("gadren-")),
        reverse=True,
    )


def _session_values(state):
    values = msgspec.to_builtins(state)
    # Keep the directory stable between rotations. Only the live charge moves.
    if state.buckets:
        values["active_bytes"] = values["buckets"][-1]["size"]
        values["buckets"][-1]["size"] = 0
    values["buckets"] = msgspec.json.encode(values["buckets"]).decode()
    return values


def _state(handle, identity):
    fields = handle.record(identity)["properties"]
    fields["buckets"] = msgspec.json.decode(fields["buckets"], type=list[Bucket])
    if "active_bytes" in fields:
        fields["buckets"][-1].size = fields.pop("active_bytes")
    return State(**fields)


def _resolve(root, identity):
    # Shared currently resolves main by name and descendants by traversal.
    for child in root.iterator():
        if child.get_id() == identity:
            return child
    raise RuntimeError("published history handle unavailable")


def _entries(head, state):
    if not state.directory:
        return set()
    directory = head.record(state.directory)
    return {item["value"]["$ref"] for item in directory["keyed"].get("entries", ())}


def machine_record(handle, identity):
    return Machine(**handle.record(identity)["properties"])


class Recorder(AbstractContextManager):
    def __init__(self, root: Path, machine: Machine):
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.name = f"gadren-{time.time_ns()}-{uuid.uuid4().hex[:8]}"
        self.catalog = Catalog(root)
        self.db = self.catalog.create(self.name)
        self.h = self.db.get_handle("main")
        self.machine = machine
        self.state = State()
        self.current = None
        self.last = None
        self.publication = None
        self.epochs = set()
        self.active = {}
        self.namespaces = {}
        self.boot = ""
        self.sample_fields = {}
        self.data = None
        # Keep all concepts and the live directory on main. Each time
        # bucket inherits them while owning its own sample and process data.
        with self.h.transaction():
            self.h.define_concept("Sample", SAMPLE_FIELDS)
            define_processes(self.h)
            self.h.define_concept("Machine", MACHINE_FIELDS)
            self.h.define_concept("Session", SESSION_FIELDS)
            self.h.install_folders()
            self.h.define_concept(
                "Bucket",
                {"handle_id": "string", "start": "number", "first": "number"},
                extends=("FolderEntry",),
            )
            self.state.directory = self.h.create_record("Folder", {"name": "History"})
            self.machine_id = self.h.create_record(
                "Machine", msgspec.to_builtins(machine)
            )
            self.session = self.h.create_record("Session", _session_values(self.state))

    def configure(self, machine):
        with self.h.transaction():
            set_changes(
                self.h,
                self.machine_id,
                msgspec.to_builtins(self.machine),
                msgspec.to_builtins(machine),
            )
        self.machine = machine

    def mark(self, status):
        if self.state.status == status:
            return
        proposed = msgspec.structs.replace(self.state, status=status)
        if status == "stopped":
            proposed.stopped = time.time()
        with self.h.transaction():
            set_changes(
                self.h,
                self.session,
                _session_values(self.state),
                _session_values(proposed),
            )
        self.state = proposed

    def _publish(self, payload, state):
        bucket = state.buckets[-1]
        rotate = bucket.first == state.version
        if self.data.change < state.child_change:
            with self.data.transaction():
                if rotate:
                    bucket.sample = self.data.create_record("Sample")
                carried = (
                    {row.netns for row in payload.exits.values() if row.netns}
                    if rotate
                    else set()
                )
                payload.namespaces = write_namespaces(
                    self.data,
                    {}
                    if rotate or self.boot != payload.fields["boot"]
                    else self.namespaces,
                    payload.current,
                    payload.fields["boot"],
                    carried,
                )
                payload.staged = write_rows(
                    self.data,
                    self.active,
                    self.current,
                    payload.current,
                    payload.fields["boot"],
                    self.boot,
                    payload.batch,
                    state.received,
                    state.version,
                    namespaces=payload.namespaces,
                    baseline=rotate,
                )
                set_changes(
                    self.data,
                    bucket.sample,
                    {} if rotate else self.sample_fields,
                    payload.fields,
                )
                # The list index is the OS logical CPU number. A fresh
                # overlay needs every element even when values match.
                prior = () if rotate else self.current.cpu_per_core
                cores = payload.current.cpu_per_core
                for index in reversed(range(len(cores), len(prior))):
                    self.data.remove(bucket.sample, "cpu_per_core", key=index)
                for index, value in enumerate(cores):
                    if index >= len(prior) or prior[index] != value:
                        self.data.set(bucket.sample, "cpu_per_core", value, key=index)
        # Publish the exact child version only after its data is durable.
        with self.h.transaction():
            if rotate:
                label = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(bucket.start))
                bucket.entry = self.h.create_record(
                    "Bucket",
                    {
                        "name": f"{label} · {bucket.first}",
                        "start": bucket.start,
                        "first": bucket.first,
                        "handle_id": bucket.handle,
                    },
                )
                self.h.add_to_folder(state.directory, bucket.entry)
                retained = {b.entry for b in state.buckets}
                for old in self.state.buckets:
                    if old.entry not in retained:
                        self.h.remove_from_folder(state.directory, old.entry)
            set_changes(
                self.h,
                self.session,
                _session_values(self.state),
                _session_values(state),
            )

    def _commit(self, payload, state):
        bucket = state.buckets[-1]
        if bucket.first == state.version:
            self.data = self.h.create_handle(HandleEnum.OVERLAY)
            bucket.handle = self.data.get_id()
        state.child_change = self.data.change + 1
        for attempt in range(3):
            try:
                self._publish(payload, state)
                return
            except Exception:  # noqa: BLE001 - either publication can lose its reply
                self.db.close()
                self.db = self.catalog.open(name=self.name)
                self.h = self.db.get_handle("main")
                self.data = _resolve(self.h, bucket.handle)
                cursor = _state(self.h.snapshot(committed=True), self.session)
                written = self.data.change == state.child_change
                if written:
                    token = self.data.record(bucket.sample)["properties"].get(
                        "commit_id"
                    )
                    if token != payload.fields["commit_id"] or payload.staged is None:
                        raise RuntimeError("inconsistent bucket publication") from None
                    if cursor == state:
                        return
                if (
                    cursor != self.state
                    or self.h.change + 1 != state.version
                    or self.data.change
                    not in (state.child_change - 1, state.child_change)
                    or attempt == 2
                ):
                    raise RuntimeError(
                        "storage cursor unavailable or inconsistent"
                    ) from None
                time.sleep(0.05 * (2**attempt))

    def append(self, batch: Batch, boot: str, received=None):
        if self.last == batch and self.state.status == "recording":
            return
        old = self.current
        fresh = batch.base == -1
        if fresh and batch.epoch in self.epochs:
            raise ValueError("repeated epoch")
        if not fresh and (self.state.status != "recording" or boot != self.boot):
            raise ValueError("new baseline required")
        current = reduce_batch(None if fresh else old, batch)
        now = time.time() if received is None else received
        if now < self.state.received:
            raise ValueError("monitor clock moved backwards")
        m = self.machine
        start = int(now // m.bucket) * m.bucket
        state = copy.deepcopy(self.state)
        buckets = state.buckets
        gap = fresh and bool(state.version)
        rotate = not buckets or start != buckets[-1].start
        version = self.h.change + 1
        payload = Publication(
            batch,
            current,
            {
                "received": now,
                "previous": state.version,
                "boot": boot,
                "gap": gap,
                "gap_since": state.received if gap else 0,
                "reason": state.status if gap else "",
                "epoch": current.epoch,
                "seq": current.seq,
                **msgspec.structs.asdict(current.system_io),
                "clock": {"$bigint": str(current.clock)},
                "wall": {"$bigint": str(current.wall)},
                "cpu": current.cpu,
                "total": current.total,
                "available": current.available,
                "commit_id": uuid.uuid4().hex,
            },
        )
        # Each independent child needs a baseline, including boundary exits. This estimate is never persisted as a blob.
        charge = len(encode(current if rotate or fresh else batch))
        if not rotate and m.size and buckets[-1].size + charge > m.size:
            rotate = True
            charge = len(encode(current))
        if rotate:
            if old and batch.exits:
                charge += len(encode([old.rows[pid] for pid, _ in batch.exits]))
            buckets.append(Bucket(start, version))
        if m.size and charge > m.size:
            self.mark("size limit smaller than baseline")
            raise OverflowError("storage limit reached")
        buckets[-1].size += charge
        total = sum(b.size for b in buckets)
        while len(buckets) > 1 and (
            (m.size and total > m.size)
            or (m.age and buckets[0].start + m.bucket <= now - m.age)
        ):
            total -= buckets.pop(0).size
        state.version = version
        state.status = "recording"
        state.gaps += int(gap)
        state.received = now
        state.epoch = batch.epoch
        state.sequence = batch.seq
        if old:
            payload.exits = {pid: old.rows[pid] for pid, _ in batch.exits}
        _publications[payload.fields["commit_id"]] = payload
        self._commit(payload, state)
        self.publication = payload
        self.active = payload.staged
        self.namespaces = payload.namespaces
        self.sample_fields = payload.fields
        self.state = state
        self.current = current
        self.boot = boot
        self.last = batch
        self.epochs.add(batch.epoch)

    def __exit__(self, *exc):
        try:
            if exc[0] is None:
                self.mark("stopped")
            elif self.state.status == "recording":
                self.mark("storage or capture failed")
        finally:
            self.publication = None
            self.db.close()


class Reader(AbstractContextManager):
    """Resolve visibility on every request. Published samples never mutate."""

    def __init__(self, root, name, *, charts=False):
        self.charts = charts
        self.name = name
        self.catalog = Catalog(root)
        self.db = self.catalog.open(name=name, read_only=True)
        self.h = self.db.get_handle("main")
        self.session = self.h.records("Session")[0]["id"]
        self.data = None
        self.cached_handle = None
        self.sample = None
        self.machine_id = self.h.records("Machine")[0]["id"]
        self.processes = ProcessView()
        self.cached = None

    def metadata(self):
        head = self.h.snapshot(committed=True)
        state = _state(head, self.session)
        machine = machine_record(head, self.machine_id)
        return machine, state

    def before(self, cursor, now, *, history=None, check=lambda: None):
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

    def _snapshot(self, head, state, version):
        # Resolve the cursor from main, never from a child's unpublished tip.
        if not state.directory:
            if self.sample is None:
                self.sample = head.records("Sample")[0]["id"]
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

    def _trend(self, head, state, handles, version, entry, cutoff, reuse, check):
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
        def bucket_at(value):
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
            if previous in cache:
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
        offset=0,
        now=None,
        *,
        at=None,
        history=None,
        reuse=None,
        system_only=False,
        check=lambda: None,
    ):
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
            sample, exits = self.cached.sample, self.cached.exits
        else:
            if system_only:
                rows, exits = {}, {}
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
        trend = ()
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

    async def watch(self):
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

    def __exit__(self, *args):
        self.db.close()


def usage(root, name):
    """Report retained payload separately from the current filesystem footprint."""
    with Reader(root, name) as reader:
        view = reader.read()
    files = [f.stat() for f in (root / ".gyldan").glob(name + ".*") if f.is_file()]
    allocated = (
        sum(s.st_blocks * 512 for s in files)
        if files and hasattr(files[0], "st_blocks")
        else "unknown"
    )
    return (
        f"host={view.machine.host or 'local'} status={view.status} "
        f"retained={view.logical} files={sum(s.st_size for s in files)} allocated={allocated}"
    )
