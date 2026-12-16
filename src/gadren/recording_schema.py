"""Gyldan schema and shared recording identities."""

import time
from pathlib import Path
from weakref import WeakValueDictionary

import msgspec
from gyldan_shared import Catalog

from .model import Batch, Row, Snapshot, SystemIO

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
