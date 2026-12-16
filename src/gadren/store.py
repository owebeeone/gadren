"""Gyldan Shared. Each run owns one writer unit and a versioned sample record."""

import time
import uuid
from contextlib import AbstractContextManager, aclosing
from pathlib import Path

import msgspec
from gyldan_core import graph
from gyldan_shared import Catalog

from .model import Batch, Row, Snapshot, reduce_batch

encode = msgspec.msgpack.encode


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


class Entry(msgspec.Struct):
    received: float
    previous: int
    boot: str
    gap: bool
    full: Snapshot | None
    delta: Batch | None
    exits: dict[int, Row]
    gap_since: float = 0
    reason: str = ""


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


def _state(handle, identity):
    return msgspec.msgpack.decode(
        handle.record(identity)["properties"]["data"], type=State
    )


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
        self.epochs = set()
        with self.h.transaction():
            for name in ("Machine", "Session", "Sample"):
                self.h.define_concept(name, {"data": "bytes"})
            self.machine_id = self.h.create_record("Machine", {"data": encode(machine)})
            self.session = self.h.create_record("Session", {"data": encode(self.state)})
            self.sample = self.h.create_record("Sample", {"data": b""})

    def configure(self, machine):
        with self.h.transaction():
            self.h.set(self.machine_id, "data", encode(machine))
        self.machine = machine

    def mark(self, status):
        if self.state.status == status:
            return
        proposed = msgspec.structs.replace(self.state, status=status)
        if status == "stopped":
            proposed.stopped = time.time()
        with self.h.transaction():
            self.h.set(self.session, "data", encode(proposed))
        self.state = proposed

    def _publish(self, payload, state):
        with self.h.transaction():
            self.h.set(self.sample, "data", payload)
            self.h.set(self.session, "data", encode(state))

    def _commit(self, payload, state):
        # Only the owner writes this database. Resolve a lost result against
        # the durable cursor and exact payload before advancing the reducer.
        for attempt in range(3):
            try:
                self._publish(payload, state)
                return
            except Exception:  # noqa: BLE001 - the provider can lose a commit result
                self.db.close()
                self.db = self.catalog.open(name=self.name)
                self.h = self.db.get_handle("main")
                head = self.h.snapshot(committed=True)
                cursor = _state(head, self.session)
                if (
                    cursor == state
                    and head.record(self.sample)["properties"]["data"] == payload
                ):
                    return
                if (
                    cursor != self.state
                    or self.h.change + 1 != state.version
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
        state = msgspec.msgpack.decode(encode(self.state), type=State)
        buckets = state.buckets
        gap = fresh and bool(state.version)
        exits = {pid: old.rows[pid] for pid, _ in batch.exits}
        rotate = not buckets or start != buckets[-1].start
        version = self.h.change + 1

        def packet(full):
            return encode(
                Entry(
                    now,
                    state.version,
                    boot,
                    gap,
                    current if full else None,
                    None if full else batch,
                    exits,
                    state.received if gap else 0,
                    state.status if gap else "",
                )
            )

        payload = packet(rotate or fresh or batch.seq % 60 == 0)
        if not rotate and m.size and buckets[-1].size + len(payload) > m.size:
            rotate = True
            payload = packet(True)
        if rotate:
            buckets.append(Bucket(start, version))
        if m.size and len(payload) > m.size:
            self.mark("size limit smaller than baseline")
            raise OverflowError("storage limit reached")
        buckets[-1].size += len(payload)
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
        self._commit(payload, state)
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
            self.db.close()


class Reader(AbstractContextManager):
    """Resolve visibility on every request. Published samples never mutate."""

    def __init__(self, root, name):
        self.name = name
        self.catalog = Catalog(root)
        self.db = self.catalog.open(name=name, read_only=True)
        self.h = self.db.get_handle("main")
        self.session = self.h.records("Session")[0]["id"]
        self.sample = self.h.records("Sample")[0]["id"]
        self.machine_id = self.h.records("Machine")[0]["id"]
        self.cached = None

    def _entry(self, version):
        return msgspec.msgpack.decode(
            self.h.at(version).record(self.sample)["properties"]["data"], type=Entry
        )

    def metadata(self):
        head = self.h.snapshot(committed=True)
        state = _state(head, self.session)
        machine = msgspec.msgpack.decode(
            head.record(self.machine_id)["properties"]["data"], type=Machine
        )
        return machine, state

    def before(self, cursor, now):
        """Find a retained sample before (receipt time, recording, version)."""
        machine, state = self.metadata()
        if not state.version or not state.buckets:
            return None
        # Session advances atomically with Sample. Search the small session
        # states, including intervening non-sample commits, before replaying.
        low, high = state.buckets[0].first, state.version
        version = None
        if (state.received, self.name, state.version) < cursor:
            return self.read(at=state.version, now=now)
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
        result = self.read(at=version, now=now)
        if result.sample and result.machine.host == machine.host:
            return result
        return None

    def read(self, offset=0, now=None, *, at=None):
        now = time.time() if now is None else now
        head = self.h.snapshot(committed=True)
        state = _state(head, self.session)
        m = msgspec.msgpack.decode(
            head.record(self.machine_id)["properties"]["data"], type=Machine
        )
        visible = [
            b for b in state.buckets if not m.age or b.start + m.bucket > now - m.age
        ]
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
        for _ in range(offset):
            version = self._entry(version).previous
            if version < floor:
                return empty
        # Latest Session and Sample are in the same committed snapshot.
        # Avoid opening historical handles on the live path.
        entry = (
            msgspec.msgpack.decode(
                head.record(self.sample)["properties"]["data"], type=Entry
            )
            if version == state.version
            else self._entry(version)
        )
        if m.age and now - entry.received >= m.age:
            return empty
        chunks = []
        cursor = version
        current = entry
        while True:
            if self.cached and cursor == self.cached.version:
                sample = self.cached.sample
                break
            if current.full is not None:
                sample = current.full
                break
            chunks.append(current.delta)
            cursor = current.previous
            if cursor < floor or len(chunks) > 60:
                raise ValueError("missing retained baseline")
            if self.cached and cursor == self.cached.version:
                sample = self.cached.sample
                break
            current = self._entry(cursor)
        for batch in reversed(chunks):
            sample = reduce_batch(sample, batch)
        result = View(
            m,
            state.status,
            sample,
            version,
            entry.received,
            entry.boot,
            entry.gap,
            state.gaps,
            entry.exits,
            offset or int(at is not None),
            sum(b.size for b in visible),
            entry.gap_since,
            entry.reason,
            self.name,
        )
        if not offset and at is None:
            self.cached = result
        return result

    async def watch(self):
        selection = graph.Selection((graph.Rule("session", graph.Scan("Session")),))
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
