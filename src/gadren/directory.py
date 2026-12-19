"""Shared Main directory. Only registration, rotation and expiry need its writer."""

from __future__ import annotations

import threading
import time
from contextlib import ExitStack, contextmanager
from typing import TYPE_CHECKING
from weakref import WeakValueDictionary

import msgspec
from gyldan_core import HandleEnum, PropertyType, PropertyValue
from gyldan_core.errors import DatabaseRefused, NotThere, WriterBusy

from .database import Lease
from .recording_schema import (
    DATABASE,
    MACHINE_FIELDS,
    SAMPLE_FIELDS,
    SESSION_FIELDS,
    Bucket,
    State,
    create_database,
)
from .records import define_processes

if TYPE_CHECKING:
    from _thread import LockType
    from collections.abc import Callable, Iterator

    from gyldan_shared import Catalog, CoreHandle, NativeDatabaseSession

    from ._types import Fields
    from .recording_schema import Machine


_writers: WeakValueDictionary[str, LockType] = WeakValueDictionary()
_guard = threading.Lock()


def _writer(main: CoreHandle) -> LockType:
    """Queue local monitors for Main without serializing their overlay writes."""
    key = main.get_id()
    with _guard:
        return _writers.setdefault(key, threading.Lock())


def acquire[T](operation: Callable[[], T], *, attempts: int = 10) -> T:
    """Shared's writer lease is non-blocking. Retry acquisition only."""
    for attempt in range(attempts):
        try:
            return operation()
        except (WriterBusy, DatabaseRefused) as error:
            if attempt == attempts - 1 or (
                isinstance(error, DatabaseRefused) and error.reason != "busy"
            ):
                raise
            time.sleep(min(0.005 * 2**attempt, 0.2))
    raise AssertionError


class RotationWriterTimeout(TimeoutError):
    """A new bucket could not acquire Main before any data was written."""


def create_overlay(main: CoreHandle) -> CoreHandle:
    """Creating a child needs the same Main writer as publishing a folder entry."""
    with _writer(main):
        try:
            # Other processes can still own Main. Allow about five seconds
            # of backoff without changing the shorter reader retry budget.
            return acquire(lambda: main.create_handle(HandleEnum.OVERLAY), attempts=30)
        except (WriterBusy, DatabaseRefused) as error:
            if isinstance(error, DatabaseRefused) and error.reason != "busy":
                raise
            # No handle was allocated. The monitor can mark a gap and restart
            # from a new baseline if the lease remains unavailable.
            raise RotationWriterTimeout("Main writer busy during rotation") from error


@contextmanager
def editing(main: CoreHandle) -> Iterator[None]:
    with _writer(main), ExitStack() as stack:
        acquire(lambda: stack.enter_context(main.transaction()))
        yield


def database(catalog: Catalog, *, create: bool = True) -> Lease:
    def open_writer() -> NativeDatabaseSession:
        if create:
            return _open(catalog)
        return catalog.open(name=DATABASE)

    return acquire(lambda: Lease(catalog, DATABASE, writer=open_writer))


def _open(catalog: Catalog) -> NativeDatabaseSession:
    if not any(info.name == DATABASE for info in catalog.databases()):
        try:
            return create_database(catalog, DATABASE)
        except DatabaseRefused as error:
            if error.reason != "role_conflict":
                raise
            # A concurrent monitor may have just created the shared database.
            if not any(info.name == DATABASE for info in catalog.databases()):
                raise
    return catalog.open(name=DATABASE)


def install(main: CoreHandle) -> None:
    """Install the recording schema or update its handle field on Main."""
    typed = hasattr(PropertyType, "HANDLE")
    try:
        main.concept_id("Recording")
    except NotThere:
        if main.change != 1:
            raise ValueError("unrecognised Gadren database") from None
    else:
        if not typed:
            return
        definition = main.get_concept("Bucket").get_property_definition("handle_id")
        if definition.get_property("property_type").value == "string":
            definition.set_property(
                "property_type", PropertyValue("handle", PropertyType.STRING)
            )
        return
    main.define_concept("Sample", SAMPLE_FIELDS)
    define_processes(main)
    main.define_concept("Machine", MACHINE_FIELDS)
    main.define_concept("Connection", MACHINE_FIELDS)
    main.install_folders()
    main.define_concept(
        "Recording",
        {
            "name": "string",
            "machine": {
                "property_type": "concept_instance",
                "target_concept": "Machine",
            },
            "directory": {
                "property_type": "concept_instance",
                "target_concept": "Folder",
            },
            "started": "number",
            "stopped": "number",
            "status": "string",
            "latest_handle": "string",
        },
    )
    main.define_concept(
        "Bucket",
        {
            "handle_id": "handle" if typed else "string",
            "recording": {
                "property_type": "concept_instance",
                "target_concept": "Recording",
            },
            "start": "number",
            "first": "number",
            "last": "number",
            "size": "number",
            "sample": "string",
            "cursor": "string",
        },
        extends=("FolderEntry",),
    )
    main.define_concept(
        "Session",
        {key: kind for key, kind in SESSION_FIELDS.items() if key != "buckets"}
        | {
            "recording": {
                "property_type": "concept_instance",
                "target_concept": "Recording",
            }
        },
    )


def ensure_buffer_field(handle: CoreHandle, name: str) -> None:
    """Upgrade only the concept being written. Old records default to eight."""
    from gyldan_core import PropertyType

    concept = handle.get_concept(name)
    if "buffer_samples" not in concept.get_property_definitions():
        concept.define_property("buffer_samples", PropertyType.NUMBER, False)


def register(
    main: CoreHandle, name: str, machine: Machine, state: State
) -> tuple[str, str]:
    with editing(main):
        install(main)
        ensure_buffer_field(main, "Machine")
        # Gadren groups historical and live lists by SSH destination. Connection
        # settings are a per-run snapshot so later edits cannot rewrite history.
        for item in () if main.change == 1 else main.records("Recording"):
            fields = item["properties"]
            host = main.record(fields["machine"]["$ref"])["properties"].get("host", "")
            if host == machine.host:
                state.directory = fields["directory"]["$ref"]
                break
        else:
            state.directory = main.create_record(
                "Folder", {"name": machine.host or "Local"}
            )
        settings = main.create_record("Machine", msgspec.to_builtins(machine))
        recording = main.create_record(
            "Recording",
            {
                "name": name,
                "machine": {"$ref": settings},
                "directory": {"$ref": state.directory},
                "started": state.started,
                "stopped": 0,
                "status": state.status,
            },
        )
    return settings, recording


def progress(state: State) -> Fields:
    return {
        k: getattr(state, k)
        for k in SESSION_FIELDS
        if k not in ("buckets", "active_bytes")
    } | {
        "active_bytes": state.buckets[-1].size,
    }


def publish(main: CoreHandle, recording: str, old: State, state: State) -> None:
    bucket = state.buckets[-1]
    rotating = bucket.first == state.version
    if not rotating and len(old.buckets) == len(state.buckets):
        return
    retained = {b.handle for b in state.buckets}
    expired = [b for b in old.buckets if b.handle not in retained]
    with editing(main):
        if rotating:
            if old.buckets and old.buckets[-1].handle in retained:
                sealed = old.buckets[-1]
                main.set(sealed.entry, "size", sealed.size)
                main.set(sealed.entry, "last", old.version)
            stamp = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(state.received))
            host = main.record(state.directory)["properties"]["name"]
            bucket.entry = main.create_record(
                "Bucket",
                {
                    "name": f"{host} · {stamp} · {bucket.first}",
                    "recording": {"$ref": recording},
                    "handle_id": bucket.handle,
                    "start": bucket.start,
                    "first": bucket.first,
                    "sample": bucket.sample,
                    "cursor": bucket.cursor,
                },
            )
            main.add_to_folder(state.directory, bucket.entry)
            main.set(recording, "latest_handle", bucket.handle)
            if not old.buckets:
                main.remove(recording, "status")
                main.remove(recording, "stopped")
        for item in expired:
            main.remove_from_folder(state.directory, item.entry)


def directory_state(head: CoreHandle, recording: str) -> State:
    fields = head.record(recording)["properties"]
    folder = fields["directory"]["$ref"]
    state = State(
        directory=folder,
        started=fields["started"],
        status=fields.get("status", "outside retention"),
        stopped=fields.get("stopped", 0),
    )
    for entry in head.record(folder)["keyed"].get("entries", ()):
        identity = entry["value"]["$ref"]
        row = head.record(identity)["properties"]
        if row.get("recording") != {"$ref": recording}:
            continue
        state.buckets.append(
            Bucket(
                row["start"],
                row["first"],
                row.get("size", 0),
                row["handle_id"],
                row["sample"],
                identity,
                row["cursor"],
                row.get("last", 0),
            )
        )
    state.buckets.sort(key=lambda item: item.first)
    return state
