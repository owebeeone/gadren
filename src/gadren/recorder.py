"""Publish independent time buckets through a live directory."""

from __future__ import annotations

import copy
import time
import uuid
from contextlib import AbstractContextManager
from pathlib import Path
from typing import TYPE_CHECKING

import msgspec
from gyldan_shared import Catalog

from . import directory
from .model import Batch, reduce_batch
from .recording_schema import (
    Bucket,
    Machine,
    Publication,
    State,
    _publications,
    _resolve,
    encode,
)
from .records import (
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
        self.name = f"gadren-{time.time_ns()}-{uuid.uuid4().hex[:8]}-run"
        self.catalog = Catalog(root)
        self._lease = directory.database(self.catalog)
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
        try:
            self.h = directory.acquire(self._lease.session.get_handle)
            self.machine_id, self.session = directory.register(
                self.h, self.name, machine, self.state
            )
        except BaseException:
            self._lease.close()
            raise

    def configure(self, machine: Machine) -> None:
        if machine.host != self.machine.host:
            raise ValueError("cannot change a recording's machine")
        with directory.editing(self.h):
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
        if self.data is None or not self.state.buckets:
            with directory.editing(self.h):
                self.h.set(self.session, "status", proposed.status)
                self.h.set(self.session, "stopped", proposed.stopped)
        else:
            # Rotation may have stopped after creating an unpublished child.
            # Only the last published overlay owns the current session.
            bucket = self.state.buckets[-1]
            current = (
                self.data
                if self.data.get_id() == bucket.handle
                else _resolve(self.h, bucket.handle)
            )
            with current.transaction():
                set_changes(
                    current,
                    bucket.cursor,
                    directory.progress(self.state),
                    directory.progress(proposed),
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
                if rotate:
                    bucket.cursor = self.data.create_record(
                        "Session",
                        {
                            "recording": {"$ref": self.session},
                            **directory.progress(state),
                        },
                    )
                else:
                    set_changes(
                        self.data,
                        bucket.cursor,
                        directory.progress(self.state),
                        directory.progress(state),
                    )
        # A new baseline is durable before the folder exposes it. Routine
        # samples and their cursor are already one atomic overlay commit.
        directory.publish(self.h, self.session, self.state, state)

    def _commit(self, payload: Publication, state: State) -> None:
        bucket = state.buckets[-1]
        rotate = bucket.first == state.version
        if rotate:
            self.data = directory.create_overlay(self.h)
            bucket.handle = self.data.get_id()
        assert self.data is not None
        state.child_change = self.data.change + 1
        for attempt in range(3):
            try:
                self._publish(payload, state)
                return
            except Exception as error:  # Either commit may have lost its reply.
                self._lease.close(retire=True)
                self._lease = directory.database(self.catalog, create=False)
                self.h = directory.acquire(self._lease.session.get_handle)
                self.data = _resolve(self.h, bucket.handle)
                fixed = self.data.snapshot(committed=True)
                if fixed.change == state.child_change:
                    token = fixed.record(bucket.sample)["properties"].get("commit_id")
                    if token != payload.fields["commit_id"] or payload.staged is None:
                        raise RuntimeError("inconsistent bucket publication") from error
                    head = self.h.snapshot(committed=True)
                    found = directory.directory_state(head, self.session).buckets
                    handles = [b.handle for b in found]
                    if handles == [b.handle for b in state.buckets]:
                        bucket.entry = found[-1].entry
                        return
                    if handles != [b.handle for b in self.state.buckets]:
                        raise RuntimeError(
                            "recording directory changed unexpectedly"
                        ) from error
                elif fixed.change != state.child_change - 1:
                    raise RuntimeError(
                        "storage cursor unavailable or inconsistent"
                    ) from error
                if attempt == 2:
                    raise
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
        # Each independent child needs a baseline, including boundary exits. This estimate is never persisted as a blob.
        charge = len(encode(current if rotate or fresh else batch))
        # If publication must withdraw a bucket, stage the new sample in
        # an unpublished child so Main makes both changes visible together.
        if not rotate and m.size and sum(b.size for b in buckets) + charge > m.size:
            rotate = True
            charge = len(encode(current))
        # Logical positions are local to this recording. Status-only commits
        # leave holes, so history follows Sample.previous across them.
        if rotate:
            version = self.state.version + 1
        else:
            assert self.data is not None
            version = buckets[-1].first + self.data.change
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
            self._lease.close()
