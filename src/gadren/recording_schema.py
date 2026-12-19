"""Gyldan schema and shared recording identities."""

from __future__ import annotations

import logging
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any
from weakref import WeakValueDictionary

import msgspec
from gyldan_shared import Catalog

from .database import Lease
from .model import Batch, Row, Snapshot, SystemIO
from .protocol import DEFAULT_BUFFER, MAX_BUFFER
from .records import ActiveProcess

if TYPE_CHECKING:
    from gyldan_shared import CoreHandle, NativeDatabaseSession

    from ._types import Fields

encode = msgspec.msgpack.encode
DATABASE = "gadren"


def database_name(recording: str) -> str:
    """Legacy recordings each own their database."""
    return DATABASE if recording.endswith("-run") else recording


def default_store() -> Path:
    return Path.home() / ".gadren" / "records"


def create_database(catalog: Catalog, name: str) -> NativeDatabaseSession:
    # Gyldan checks the actual volume and keeps strict sync on local NTFS.
    policy = "allow_best_effort" if sys.platform == "win32" else "required"
    db = catalog.create(name, directory_durability=policy)
    for warning in db.creation_warnings:
        logging.getLogger(__name__).warning("%s: %s", name, warning.message)
    return db


MACHINE_FIELDS = {
    "host": "string",
    "interval_ms": "number",
    "buffer_samples": "number",
    "bucket": "number",
    "age": "number",
    "size": "number",
    "environment": "string",
    "collector_path": "string",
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


def io_values(entry: Fields) -> SystemIO:
    return SystemIO(**{key: entry.get(key) for key in SystemIO.__struct_fields__})


def core_values(record: Fields) -> tuple[float, ...]:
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
    collector_path: str = ""
    buffer_samples: int = DEFAULT_BUFFER

    def __post_init__(self) -> None:
        if (
            not 250 <= self.interval_ms <= 60000
            or type(self.buffer_samples) is not int
            or not 1 <= self.buffer_samples <= MAX_BUFFER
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
    cursor: str = ""
    last: int = 0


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
    fields: dict[str, Any]
    staged: dict[int, ActiveProcess] | None = None
    namespaces: dict[str, tuple[str, dict[str, Any]]] = msgspec.field(
        default_factory=dict
    )
    exits: dict[int, Row] = msgspec.field(default_factory=dict)


# A combined viewer may reuse the reducer's immutable rows only after the
# live query has resolved the same durable, visible child and commit token.
# Writers retain one publication each. This cache never drives delivery.
_publications: WeakValueDictionary[str, Publication] = WeakValueDictionary()


def fresh(machine: Machine, status: str, received: float, now: float) -> bool:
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
    trend: tuple[tuple[int, float, float, int, int], ...] = ()

    visible_entries: frozenset[str] = frozenset()

    def live(self, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        return (
            self.sample is not None
            and self.offset == 0
            and fresh(self.machine, self.status, self.received, now)
        )


def sessions(root: Path) -> list[str]:
    if not root.is_dir():
        return []
    from gyldan_core.errors import NotThere

    catalog = Catalog(root)
    names = {info.name for info in catalog.databases()}
    runs = [name for name in names if name.startswith("gadren-")]
    if DATABASE in names:
        with Lease(catalog, DATABASE) as db:
            head = db.get_handle().snapshot(committed=True)
            try:
                records = head.records("Recording")
            except NotThere:
                if head.change != 1:
                    raise
            else:
                runs.extend(item["properties"]["name"] for item in records)
    return sorted(runs, reverse=True)


def _session_values(state: State) -> Fields:
    values = msgspec.to_builtins(state)
    # Keep the directory stable between rotations. Only the live charge moves.
    if state.buckets:
        values["active_bytes"] = values["buckets"][-1]["size"]
        values["buckets"][-1]["size"] = 0
    values["buckets"] = msgspec.json.encode(values["buckets"]).decode()
    return values


def _state(handle: CoreHandle, identity: str) -> State:
    fields = handle.record(identity)["properties"]
    fields["buckets"] = msgspec.json.decode(fields["buckets"], type=list[Bucket])
    if "active_bytes" in fields:
        fields["buckets"][-1].size = fields.pop("active_bytes")
    return State(**fields)


def _resolve(root: CoreHandle, identity: str) -> CoreHandle:
    # Current recordings publish direct Main children. An unknown UUID on
    # a capable provider must stay an error, never trigger a tree scan.
    if lookup := getattr(root, "child_by_id", None):
        return lookup(identity)
    for child in root.iterator():
        if child.get_id() == identity:
            return child
    raise RuntimeError("published history handle unavailable")


def _entries(head: CoreHandle, state: State) -> set[str]:
    if not state.directory:
        return set()
    directory = head.record(state.directory)
    return {item["value"]["$ref"] for item in directory["keyed"].get("entries", ())}


def machine_record(handle: CoreHandle, identity: str) -> Machine:
    return Machine(**handle.record(identity)["properties"])
