"""Native Gyldan process lifetimes and sparse, versioned metric properties."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from gyldan_core import Condition, graph
from gyldan_core import Test as Predicate

from .model import NamespaceTraffic, Row, validate

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from gyldan_core import ConceptInstance, Version
    from gyldan_shared import CoreHandle

    from ._types import Check, Fields, NamespaceMap, RecordChange, RowPair
    from .model import Batch, Snapshot

METRICS = (
    "cpu",
    "rss",
    "shared",
    "threads",
    "idle_wakeups",
    "gpu_percent",
    "gpu_time_ns",
    "disk_read_bytes",
    "disk_written_bytes",
    "network_bytes_sent",
    "network_bytes_received",
    "network_packets_sent",
    "network_packets_received",
)
IDENTITY = ("kind", "uid", "username", "netns", "ppid", "pgid")
DETAILS = ("name", "detail", "sealed", *IDENTITY)
PROJECTIONS = {
    "Process": ("pid", "birth", *DETAILS, "closed_at", "exit_version"),
    "ProcessMetrics": ("process", *METRICS),
}


def define_processes(handle: CoreHandle) -> None:
    handle.define_concept(
        "NetworkNamespace",
        {
            "netns": "string",
            "boot": "string",
            "members": "number",
            **dict.fromkeys(NamespaceTraffic.__struct_fields__, "number"),
        },
    )
    handle.define_concept(
        "Process",
        {
            "pid": "number",
            "ppid": "number",
            "pgid": "number",
            "birth": "bigint",
            "boot": "string",
            "name": "string",
            "detail": "string",
            "kind": "string",
            "uid": "number",
            "username": "string",
            "netns": "string",
            "network_namespace": {
                "property_type": "concept_instance",
                "target_concept": "NetworkNamespace",
            },
            "sealed": "bytes",
            "observed_at": "number",
            "closed_at": "number",
            "exit_version": "number",
        },
    )
    handle.define_concept(
        "ProcessMetrics",
        {
            "process": {
                "property_type": "concept_instance",
                "target_concept": "Process",
            },
            "finished": "boolean",
            **dict.fromkeys(METRICS, "number"),
        },
    )


def set_changes(handle: CoreHandle, identity: str, old: Fields, new: Fields) -> None:
    for key, value in new.items():
        if old.get(key) != value:
            if value is None:
                handle.remove(identity, key)
            else:
                handle.set(identity, key, value)


@dataclass(frozen=True, slots=True)
class ActiveProcess:
    process: str
    metrics: str
    observed_at: float


def write_namespaces(
    handle: CoreHandle,
    existing: NamespaceMap,
    current: Snapshot,
    boot: str,
    carried: set[str],
) -> NamespaceMap:
    """Stage bucket-local references and write each namespace only once."""
    members = Counter(row.netns for row in current.rows.values() if row.netns)
    result = existing.copy()
    for key in members.keys() | existing.keys() | carried:
        traffic = current.namespaces.get(key)
        record = existing.get(key)
        values = {
            "members": members[key],
            **{
                k: getattr(traffic, k, None) for k in NamespaceTraffic.__struct_fields__
            },
        }
        if record:
            identity, previous = record
            if key not in members:
                values = {**previous, "members": 0}
            set_changes(handle, identity, previous, values)
        else:
            identity = handle.create_record(
                "NetworkNamespace",
                {
                    "netns": key,
                    "boot": boot,
                    **{k: v for k, v in values.items() if v is not None},
                },
            )
        result[key] = (identity, values)
    return result


def read_namespaces(
    handle: CoreHandle, rows: dict[int, Row], boot: str
) -> dict[str, NamespaceTraffic]:
    if not any(row.netns for row in rows.values()):
        return {}
    result = {}
    for obj in handle.instances_of(handle.concept_id("NetworkNamespace")):
        values = handle.record(obj.get_instance_id())["properties"]
        if (
            values["boot"] == boot
            and values["members"]
            and all(key in values for key in NamespaceTraffic.__struct_fields__)
        ):
            result[values["netns"]] = NamespaceTraffic(
                **{k: values[k] for k in NamespaceTraffic.__struct_fields__}
            )
    return result


def _insert(
    handle: CoreHandle,
    row: Row,
    boot: str,
    observed_at: float,
    namespaces: NamespaceMap,
) -> ActiveProcess:
    values = {
        "pid": row.pid,
        "birth": {"$bigint": str(row.birth)},
        "boot": boot,
        "name": row.name,
        "detail": row.detail,
        "observed_at": observed_at,
        **{key: getattr(row, key) for key in IDENTITY if getattr(row, key) is not None},
    }
    if row.netns:
        values["network_namespace"] = {"$ref": namespaces[row.netns][0]}
    if row.sealed:
        values["sealed"] = row.sealed
    process = handle.create_record("Process", values)
    metrics = handle.create_record(
        "ProcessMetrics",
        {
            "process": {"$ref": process},
            "finished": False,
            **{
                key: getattr(row, key)
                for key in METRICS
                if getattr(row, key) is not None
            },
        },
    )
    return ActiveProcess(process, metrics, observed_at)


def _finish(
    handle: CoreHandle, ids: ActiveProcess, now: float, exit_version: int | None
) -> None:
    # Close this tracked lifetime atomically. Only confirmed exits are events.
    handle.set(ids.process, "closed_at", now)
    handle.set(ids.metrics, "finished", True)
    if exit_version is not None:
        handle.set(ids.process, "exit_version", exit_version)


def _update(
    handle: CoreHandle, ids: ActiveProcess, old: Row, row: Row, namespaces: NamespaceMap
) -> None:
    if row.netns != old.netns:
        if row.netns:
            handle.set(
                ids.process, "network_namespace", {"$ref": namespaces[row.netns][0]}
            )
        else:
            handle.remove(ids.process, "network_namespace")
    for key in METRICS + DETAILS:
        before, after = getattr(old, key), getattr(row, key)
        if before == after:
            continue
        identity = ids.metrics if key in METRICS else ids.process
        if after is None or (key == "sealed" and not after):
            handle.remove(identity, key)
        else:
            handle.set(identity, key, after)


def write_rows(
    handle: CoreHandle,
    active: dict[int, ActiveProcess],
    previous: Snapshot | None,
    current: Snapshot,
    boot: str,
    previous_boot: str,
    batch: Batch,
    now: float,
    version: int,
    *,
    namespaces: NamespaceMap,
    baseline: bool = False,
) -> dict[int, ActiveProcess]:
    """Stage IDs until the enclosing sample transaction has definitely committed."""
    old = previous.rows if previous else {}
    rows = current.rows
    exited = {pid for pid, _ in batch.exits}

    def continuing(pid: int) -> bool:
        before, row = old.get(pid), rows.get(pid)
        return bool(
            before
            and row
            and row.birth
            and before.birth == row.birth
            and boot == previous_boot
        )

    if baseline:
        # Never reference another bucket. Carry an exit even on PID reuse.
        for pid in exited:
            carried = _insert(
                handle, old[pid], previous_boot, active[pid].observed_at, namespaces
            )
            _finish(handle, carried, now, version)
        return {
            pid: _insert(
                handle,
                row,
                boot,
                active[pid].observed_at if continuing(pid) else now,
                namespaces,
            )
            for pid, row in rows.items()
        }
    ids = active.copy()
    if batch.base == -1:
        touched = old.keys() | rows.keys()
    else:
        touched = exited | {r.pid for r in batch.adds} | {r.pid for r in batch.changes}
        # An unknown birth token is only valid for its original sample.
        touched.update(pid for pid, row in old.items() if not row.birth)
    for pid in touched:
        before, row = old.get(pid), rows.get(pid)
        if continuing(pid):
            assert before is not None and row is not None
            _update(handle, ids[pid], before, row, namespaces)
            continue
        if before:
            _finish(handle, ids.pop(pid), now, version if pid in exited else None)
        if row:
            ids[pid] = _insert(handle, row, boot, now, namespaces)
    return ids


def _row(info: Fields, metrics: Fields) -> Row:
    row = Row(
        info["pid"],
        info["birth"],
        info["name"],
        detail=info["detail"],
        sealed=info.get("sealed", b""),
        **{key: info.get(key) for key in IDENTITY},
        **{key: metrics.get(key) for key in METRICS},
    )
    validate(row)
    return row


@dataclass
class ProcessView:
    """Load a committed snapshot once, then use Gyldan's change index."""

    version: Version | None = None
    info: dict[str, Fields] = field(default_factory=dict)
    metrics: dict[str, Fields] = field(default_factory=dict)
    rows: dict[int, Row] = field(default_factory=dict)

    def _changes(
        self, handle: CoreHandle, target: Version, check: Check = lambda: None
    ) -> Iterator[RecordChange]:
        if self.version is None:
            for concept, fields in PROJECTIONS.items():
                # Old recordings have no extended identity or GPU fields.
                defined = handle.get_instance(
                    handle.concept_id(concept)
                ).get_property_definitions()
                fields = tuple(key for key in fields if key in defined)
                condition = Condition.leaf(fields[0], Predicate.exists())
                after = None
                while True:
                    check()
                    page = handle.read_committed_page(
                        handle.concept_id(concept),
                        condition,
                        fields=fields,
                        order=(),
                        after=after,
                    )
                    for identity, fields_read in page["rows"]:
                        yield (
                            identity,
                            concept,
                            {k: v for k, v in fields_read.items() if v is not None},
                        )
                    after = page["next_after"]
                    if after is None:
                        break
            return
        slots, created = graph.changes_between(handle, self.version, target)
        changed = {slot.record_id for slot in slots}
        yield from _read_changes(handle, changed | created, check)

    def read(self, handle: CoreHandle, version: int) -> RowPair:
        target = handle.get_version()
        info = self.info.copy()
        metrics = self.metrics.copy()
        touched = set()
        for identity, concept, values in self._changes(handle, target):
            if concept == "ProcessMetrics":
                process = values["process"]
                metrics[process] = values
            elif concept == "Process":
                process = identity
                info[process] = values
            else:
                continue
            touched.add(process)
        rows = self.rows.copy()
        exits = {}
        # A PID can already have a new owner in the same transaction.
        for process in touched:
            detail = info[process]
            if "closed_at" in detail:
                pid = detail["pid"]
                rows.pop(pid, None)
                if detail.get("exit_version") == version:
                    exits[pid] = _row(detail, metrics[process])
                del info[process], metrics[process]
        for process in touched:
            if process in info:
                row = _row(info[process], metrics[process])
                rows[row.pid] = row
        self.info, self.metrics, self.rows = info, metrics, rows
        self.version = target
        return rows, exits


def _properties(instance: ConceptInstance, fields: tuple[str, ...]) -> Fields:
    # These are Gadren-owned scalar fields with no schema defaults. Read the
    # stored values without looking up each field definition for every row.
    return {
        key: prop.value
        for key in fields
        if (prop := instance.get_property_or(key)) is not None
    }


def _read_changes(
    handle: CoreHandle, identities: Iterable[str], check: Check
) -> Iterator[RecordChange]:
    concepts = {handle.concept_id(name): name for name in PROJECTIONS}
    for identity in identities:
        check()
        obj = handle.get_instance(identity)
        concept = concepts.get(obj.get_concept_id())
        if concept is not None:
            yield identity, concept, _properties(obj, PROJECTIONS[concept])


def _baseline(fixed: CoreHandle, check: Check) -> Iterator[RecordChange]:
    for concept, fields in PROJECTIONS.items():
        for obj in fixed.instances_of(fixed.concept_id(concept)):
            check()
            yield obj.get_instance_id(), concept, _properties(obj, fields)


class HistoryRows:
    """One detached, reversible set of record values per history worker."""

    def __init__(self) -> None:
        self.key: str | None = None
        self.change: int | None = None
        self.records: dict[str, tuple[str, Fields]] = {}

    def read(
        self, child: CoreHandle | None, fixed: CoreHandle, version: int, check: Check
    ) -> RowPair:
        key = fixed.get_id()
        # Read the change index on the newer snapshot, values on the target.
        # Independent buckets have unrelated identities and need a fresh base.
        if (
            child is not None
            and self.change is not None
            and self.key == key
            and abs(fixed.change - self.change) <= 8
        ):
            reverse = fixed.change < self.change
            other = child.at(self.change)
            newer, older = (other, fixed) if reverse else (fixed, other)
            slots, created = graph.changes_between(
                newer, older.get_version(), newer.get_version()
            )
            ids = {slot.record_id for slot in slots} | created
            records = self.records.copy()
            if reverse:
                for identity in created:
                    records.pop(identity, None)
                ids -= created
            updates = _read_changes(fixed, ids, check)
        else:
            records = {}
            updates = _baseline(fixed, check)
        for identity, concept, values in updates:
            records[identity] = (concept, values)
        # Keep closed identities in the base so rewinding can resurrect them.
        # Never join by PID, which can be reused within a single sample.
        metrics = {
            v["process"]: v for kind, v in records.values() if kind == "ProcessMetrics"
        }
        rows, exits = {}, {}
        for identity, (kind, info) in records.items():
            if kind != "Process":
                continue
            if "closed_at" not in info:
                rows[info["pid"]] = _row(info, metrics[identity])
            elif info.get("exit_version") == version:
                exits[info["pid"]] = _row(info, metrics[identity])
        check()
        self.key, self.change, self.records = key, fixed.change, records
        return rows, exits
