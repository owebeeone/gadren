"""The same ordered reducer handles local capture, SSH and history replay."""

import math

import msgspec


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


FIELDS = Row.__struct_fields__[2:]


class Snapshot(msgspec.Struct, frozen=True):
    epoch: str
    seq: int
    clock: int  # monotonic nanoseconds at source
    cpu: float
    total: int
    available: int
    rows: dict[int, Row]
    wall: int = 0


class Change(msgspec.Struct, frozen=True):
    pid: int
    birth: int
    values: dict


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

    def copy(self, **kwargs):
        return msgspec.structs.replace(self, **kwargs)


def difference(previous: Snapshot | None, current: Snapshot, touched=None) -> Batch:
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
    )


def validate(row: Row):
    if (
        row.pid < 0
        or row.pid > 2**32 - 1
        or row.birth < 0
        or len(row.name) > 1024
        or any(n is not None and n < 0 for n in (row.rss, row.shared, row.threads))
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
    return Snapshot(b.epoch, b.seq, b.clock, b.cpu, b.total, b.available, rows, b.wall)
