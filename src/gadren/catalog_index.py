"""Small catalog directory shared by desktop panels. No child handles here."""

from __future__ import annotations

import threading
from contextlib import ExitStack
from typing import TYPE_CHECKING, NamedTuple

from gyldan_shared import Catalog

from .history import READ_ERRORS, LiveStatus, Recording
from .recording_schema import DATABASE, Machine, machine_record

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from gyldan_shared import CoreHandle

BOOK = "gadren_machines"


class Directory(NamedTuple):
    profiles: dict[str, Machine]
    runs: tuple[Recording, ...]
    notice: str = ""


def connections(head: CoreHandle, concept: str) -> dict[str, Machine]:
    return {
        item["id"]: Machine(**item["properties"])
        for item in head.records(concept)
        if item["properties"].get("machine_id")
    }


def directory(root: Path) -> Directory:
    catalog = Catalog(root)
    names = {info.name for info in catalog.databases()}
    profiles = {}
    runs = []
    notice = ""
    if BOOK in names:
        with catalog.open(name=BOOK, read_only=True) as db:
            profiles = connections(db.get_handle().snapshot(committed=True), "Machine")
    if DATABASE in names:
        with catalog.open(name=DATABASE, read_only=True) as db:
            head = db.get_handle().snapshot(committed=True)
            if head.change > 1:
                if BOOK not in names:
                    profiles = connections(head, "Connection")
                folders = {item["id"] for item in head.records("Folder")}
                for item in head.records("Recording"):
                    fields = item["properties"]
                    try:
                        if fields["directory"]["$ref"] not in folders:
                            raise ValueError("missing machine directory")
                        machine = machine_record(head, fields["machine"]["$ref"])
                        state = LiveStatus("Unverified", 0, 0, fields["started"])
                        runs.append(Recording(fields["name"], machine, state))
                    except READ_ERRORS:
                        notice = "Some recordings are unavailable."
    for name in sorted(names, reverse=True):
        if not name.startswith("gadren-"):
            continue
        try:
            with catalog.open(name=name, read_only=True) as db:
                head = db.get_handle().snapshot(committed=True)
                machine = Machine(**head.records("Machine")[0]["properties"])
                runs.append(Recording(name, machine, LiveStatus("Unverified", 0, 0)))
        except READ_ERRORS:
            notice = "Some recordings are unavailable."
    return Directory(profiles, tuple(runs), notice)


class CatalogIndex:
    """One background subscription per desktop, retained across panel closes."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.current: Directory | None = None
        self.listeners: set[Callable[[], None]] = set()
        self.lock = threading.Lock()
        self.update = threading.Event()
        self.stop = threading.Event()
        self.thread = threading.Thread(
            target=self._watch, daemon=True, name="gadren-directory"
        )

    def start(self) -> None:
        with self.lock:
            if self.thread.ident is None:
                self.thread.start()

    def _watch(self) -> None:
        while not self.stop.is_set():
            self.update.clear()
            try:
                with ExitStack() as stack:
                    catalog = Catalog(self.root)
                    info = next(
                        (d for d in catalog.databases() if d.name == DATABASE), None
                    )
                    changes = (
                        stack.enter_context(catalog.open_changes(info.database_id))
                        if info
                        else None
                    )
                    self._publish(directory(self.root))
                    while not self.stop.is_set() and not self.update.is_set():
                        if changes is None:
                            self.update.wait()
                        elif changes.read_sync(timeout=0.25) is not None:
                            self._publish(directory(self.root))
            except READ_ERRORS:
                previous = self.current or Directory({}, ())
                self._publish(
                    previous._replace(notice="Cannot read the machine catalog.")
                )
                self.update.wait(1)

    def _publish(self, data: Directory) -> None:
        with self.lock:
            self.current = data
            callbacks = tuple(self.listeners)
        for callback in callbacks:
            callback()

    def close(self) -> None:
        self.stop.set()
        self.update.set()
        if self.thread.is_alive():
            self.thread.join(timeout=1)
