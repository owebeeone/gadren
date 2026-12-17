"""The same ordered reducer handles local capture, SSH and history replay."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

import msgspec

if TYPE_CHECKING:
    from collections.abc import Iterable


# Linux can report a real start in boot tick zero. Reserve the largest positive
# wire integer for that tick so existing positive tokens retain their meaning.
LINUX_BOOT_TICK = (1 << 63) - 1


class Row(msgspec.Struct, frozen=True):
    pid: int
    birth: int  # OS birth token, zero is sample-scoped
    name: str
    cpu: float | None = None
    rss: int | None = None
    shared: int | None = None
    threads: int | None = None
    detail: str = "unavailable"
    sealed: bytes = b""
    kind: str | None = None
    uid: int | None = None
    username: str | None = None
    idle_wakeups: int | None = None
    gpu_percent: float | None = None
    gpu_time_ns: int | None = None
    disk_read_bytes: int | None = None
    disk_written_bytes: int | None = None
    network_bytes_sent: int | None = None
    network_bytes_received: int | None = None
    network_packets_sent: int | None = None
    network_packets_received: int | None = None
    netns: str | None = None
    ppid: int | None = None
    pgid: int | None = None


FIELDS = Row.__struct_fields__[2:]


class NamespaceTraffic(msgspec.Struct, frozen=True):
    received_bytes: int
    received_packets: int
    sent_bytes: int
    sent_packets: int


class SystemIO(msgspec.Struct, frozen=True, omit_defaults=True):
    disk_read_bytes: int | None = None
    disk_written_bytes: int | None = None
    network_bytes_received: int | None = None
    network_bytes_sent: int | None = None
    network_packets_received: int | None = None
    network_packets_sent: int | None = None


class Snapshot(msgspec.Struct, frozen=True):
    epoch: str
    seq: int
    clock: int  # monotonic nanoseconds at source
    cpu: float
    total: int
    available: int
    rows: dict[int, Row]
    wall: int = 0
    cpu_per_core: tuple[float, ...] = ()
    namespaces: dict[str, NamespaceTraffic] = msgspec.field(default_factory=dict)
    system_io: SystemIO = SystemIO()


class Change(msgspec.Struct, frozen=True):
    pid: int
    birth: int
    values: dict[str, Any]


class Batch(msgspec.Struct, frozen=True):
    epoch: str
    seq: int
    base: int
    clock: int
    cpu: float
    total: int
    available: int
    adds: list[Row]
    changes: list[Change]
    exits: list[tuple[int, int]]
    wall: int = 0
    cpu_per_core: tuple[float, ...] = ()
    namespaces: dict[str, NamespaceTraffic] = msgspec.field(default_factory=dict)
    system_io: SystemIO = SystemIO()

    def copy(self, **kwargs: Any) -> Batch:
        return msgspec.structs.replace(self, **kwargs)


def difference(
    previous: Snapshot | None, current: Snapshot, touched: Iterable[int] | None = None
) -> Batch:
    old = previous.rows if previous else {}
    adds, changes, exits = [], [], []
    # The native adapter reports every changed or removed PID. A portable
    # full inventory still needs a union to discover exits.
    for pid in touched if touched is not None else old.keys() | current.rows.keys():
        before = old.get(pid)
        row = current.rows.get(pid)
        if (
            before
            and before.birth
            and (row is None or (row.birth and before.birth != row.birth))
        ):
            exits.append((pid, before.birth))
        if row is None:
            continue
        if not row.birth or before is None or row.birth != before.birth:
            adds.append(row)
        elif before != row:
            changes.append(
                Change(
                    pid,
                    row.birth,
                    {
                        key: getattr(row, key)
                        for key in FIELDS
                        if getattr(before, key) != getattr(row, key)
                    },
                )
            )
    return Batch(
        current.epoch,
        current.seq,
        previous.seq if previous else -1,
        current.clock,
        current.cpu,
        current.total,
        current.available,
        adds,
        changes,
        exits,
        current.wall,
        current.cpu_per_core,
        current.namespaces,
        current.system_io,
    )


def validate(row: Row) -> None:
    if (
        row.pid < 0
        or row.pid > 2**32 - 1
        or (row.ppid is not None and not 0 <= row.ppid < 2**32)
        or (row.pgid is not None and not 0 <= row.pgid < 2**32)
        or row.birth < 0
        or len(row.name) > 1024
        or (
            row.netns is not None
            and (
                not row.netns.isascii()
                or not row.netns.isdecimal()
                or len(row.netns) > 20
            )
        )
        or (row.kind is not None and len(row.kind) > 64)
        or (row.uid is not None and not 0 <= row.uid < 2**32)
        or (row.username is not None and len(row.username) > 1024)
        or (row.gpu_percent is not None and not 0 <= row.gpu_percent <= 100)
        or any(
            n is not None and n < 0
            for n in (
                row.rss,
                row.shared,
                row.threads,
                row.idle_wakeups,
                row.gpu_time_ns,
                row.disk_read_bytes,
                row.disk_written_bytes,
                row.network_bytes_sent,
                row.network_bytes_received,
                row.network_packets_sent,
                row.network_packets_received,
            )
        )
        or (
            row.cpu is not None
            and (not math.isfinite(row.cpu) or row.cpu < 0 or not row.birth)
        )
        or row.detail
        not in {"unavailable", "denied", "protected", "restricted", "oversized"}
        or (row.detail == "protected") != bool(row.sealed)
        or (
            row.sealed
            and (not 68 <= len(row.sealed) <= 512 * 1024 + 128 or not row.birth)
        )
    ):
        raise ValueError("invalid process observation")


def reduce_batch(previous: Snapshot | None, b: Batch) -> Snapshot:
    if (
        not b.epoch
        or b.clock <= 0
        or b.total <= 0
        or not 0 <= b.available <= b.total
        or not 0 <= b.cpu <= 100
        or any(not 0 <= value <= 100 for value in b.cpu_per_core)
        or any(
            value is not None and value < 0
            for value in msgspec.structs.astuple(b.system_io)
        )
        or b.seq != b.base + 1
        or (previous is None and b.base != -1)
        or (
            previous is not None
            and (
                previous.epoch != b.epoch
                or previous.seq != b.base
                or b.clock <= previous.clock
            )
        )
    ):
        raise ValueError("discontinuous or invalid batch")
    rows = {pid: r for pid, r in previous.rows.items() if r.birth} if previous else {}
    removed = {}
    for pid, birth in b.exits:
        if pid not in rows or rows[pid].birth != birth:
            raise ValueError("unknown exit")
        removed[pid] = rows.pop(pid)
    touched = set()
    for change in b.changes:
        old = rows.get(change.pid)
        if (
            old is None
            or old.birth != change.birth
            or change.pid in touched
            or not change.values
            or not change.values.keys() <= set(FIELDS)
        ):
            raise ValueError("invalid change")
        row = msgspec.structs.replace(old, **change.values)
        validate(row)
        rows[row.pid] = row
        touched.add(row.pid)
    for row in b.adds:
        validate(row)
        if (
            row.pid in touched
            or (row.birth and row.pid in rows)
            or (row.pid in removed and row.birth in (0, removed[row.pid].birth))
            or (previous is not None and row.cpu is not None)
        ):
            raise ValueError("conflicting process identity")
        touched.add(row.pid)
        rows[row.pid] = row
    if b.namespaces and (
        not b.namespaces.keys() <= {row.netns for row in rows.values()}
        or any(
            value < 0
            for ns in b.namespaces.values()
            for value in msgspec.structs.astuple(ns)
        )
    ):
        raise ValueError("invalid network namespace counters")
    return Snapshot(
        b.epoch,
        b.seq,
        b.clock,
        b.cpu,
        b.total,
        b.available,
        rows,
        b.wall,
        b.cpu_per_core,
        b.namespaces,
        b.system_io,
    )
