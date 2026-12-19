"""Publish independent time buckets through a live directory."""

from __future__ import annotations

import copy
import time
import uuid
from contextlib import AbstractContextManager
from pathlib import Path
from typing import TYPE_CHECKING

import msgspec
from gyldan_core import HandleEnum
from gyldan_shared import Catalog

from .model import Batch, reduce_batch
from .recording_schema import (
    MACHINE_FIELDS,
    SAMPLE_FIELDS,
    SESSION_FIELDS,
    Bucket,
    Machine,
    Publication,
    State,
    _publications,
    _resolve,
    _session_values,
    _state,
    encode,
)
from .records import (
    define_processes,
    set_changes,
    write_namespaces,
    write_rows,
)

if TYPE_CHECKING:
    from gyldan_shared import CoreHandle

    from ._types import Fields, NamespaceMap
    from .model import Snapshot
    from .records import ActiveProcess


class Recorder(AbstractContextManager["Recorder"]):
    def __init__(self, root: Path, machine: Machine) -> None:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.name = f"gadren-{time.time_ns()}-{uuid.uuid4().hex[:8]}"
        self.catalog = Catalog(root)
        self.db = self.catalog.create(self.name)
        self.h = self.db.get_handle("main")
        self.machine = machine
        self.state = State()
        self.current: Snapshot | None = None
        self.last: Batch | None = None
        self._min_offset_ns: int | None = None
        self.publication: Publication | None = None
        self.epochs: set[str] = set()
        self.active: dict[int, ActiveProcess] = {}
        self.namespaces: NamespaceMap = {}
        self.boot = ""
        self.sample_fields: Fields = {}
        self.data: CoreHandle | None = None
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

    def configure(self, machine: Machine) -> None:
        with self.h.transaction():
            set_changes(
                self.h,
                self.machine_id,
                msgspec.to_builtins(self.machine),
                msgspec.to_builtins(machine),
            )
        self.machine = machine

    def mark(self, status: str) -> None:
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

    def _publish(self, payload: Publication, state: State) -> None:
        bucket = state.buckets[-1]
        rotate = bucket.first == state.version
        assert self.data is not None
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
                prior: tuple[float, ...] = ()
                if not rotate:
                    assert self.current is not None
                    prior = self.current.cpu_per_core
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

    def _commit(self, payload: Publication, state: State) -> None:
        bucket = state.buckets[-1]
        if bucket.first == state.version:
            self.data = self.h.create_handle(HandleEnum.OVERLAY)
            bucket.handle = self.data.get_id()
        assert self.data is not None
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

    @property
    def continuous(self) -> bool:
        return self.state.status in ("recording", "delayed")

    def append(self, batch: Batch, boot: str, received: float | None = None) -> None:
        if self.last == batch and self.continuous:
            return
        old = self.current
        fresh = batch.base == -1
        if fresh and batch.epoch in self.epochs:
            raise ValueError("repeated epoch")
        if not fresh and (not self.continuous or boot != self.boot):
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
        # Keep receipt time for retention. An SSH backlog may keep arriving
        # regularly while its source clock falls behind. Compare elapsed time
        # against the least delayed observation in this epoch, including time
        # spent queued before this append. Only advance the anchor on commit.
        offset = time.monotonic_ns() - batch.clock
        anchor = (
            offset
            if fresh or self._min_offset_ns is None
            else min(self._min_offset_ns, offset)
        )
        delayed = m.host and offset - anchor > 3 * m.interval_ms * 1_000_000
        state.status = "delayed" if delayed else "recording"
        state.gaps += int(gap)
        state.received = now
        state.epoch = batch.epoch
        state.sequence = batch.seq
        if old:
            payload.exits = {pid: old.rows[pid] for pid, _ in batch.exits}
        _publications[payload.fields["commit_id"]] = payload
        self._commit(payload, state)
        self.publication = payload
        assert payload.staged is not None
        self.active = payload.staged
        self.namespaces = payload.namespaces
        self.sample_fields = payload.fields
        self.state = state
        self.current = current
        self.boot = boot
        self._min_offset_ns = anchor
        self.last = batch
        self.epochs.add(batch.epoch)

    def __exit__(self, *exc: object) -> None:
        try:
            if exc[0] is None:
                self.mark("stopped")
            elif self.continuous:
                self.mark("storage or capture failed")
        finally:
            self.publication = None
            self.db.close()
