"""Saved Machine records and explicitly owned monitors for the Gadren desktop."""

from __future__ import annotations

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from dataclasses import field as dc_field
from typing import TYPE_CHECKING, cast

import msgspec
from grip_core import AtomValueTap, GripRegistry
from grip_core import create_atom_value_tap as atom
from gryth import Keys as GripKeys
from gyldan_core import PropertyType
from pyrolyze.desktop import PanelItem as Item

from . import directory
from .catalog_index import BOOK, CatalogIndex, connections
from .catalog_index import directory as read_index
from .database import Lease
from .feed import Monitor
from .history import READ_ERRORS, LiveStatus, Recording
from .live import Live
from .panel_state import host_label
from .protocol import MAX_BUFFER
from .recording_schema import DATABASE
from .records import set_changes
from .remote import check_source
from .store import Catalog, Machine, View, sessions

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path
    from typing import Any

    from gryth_pyrolyze.binding import Binding, Seed

    from ._types import Fields

MACHINES = "gadren.tasks.machines"


def _machine(record: Fields) -> Machine | None:
    fields = record["properties"]
    return Machine(**fields) if fields.get("machine_id") else None


def saved(root: Path) -> dict[str, Machine]:
    catalog = Catalog(root)
    names = {d.name for d in catalog.databases()}
    source = BOOK if BOOK in names else DATABASE
    if source not in names:
        return {}
    with Lease(catalog, source) as db:
        head = db.get_handle().snapshot(committed=True)
        concept = "Machine" if source == BOOK else "Connection"
        if source == DATABASE and head.change == 1:
            return {}
        return connections(head, concept)


def save(
    root: Path, key: str, previous: Machine | None, machine: Machine | None
) -> None:
    catalog = Catalog(root)
    names = {d.name for d in catalog.databases()}
    legacy = BOOK in names
    if key and not legacy and DATABASE not in names:
        raise ValueError("Connection no longer available.")
    with (
        Lease(catalog, BOOK, writer=lambda: catalog.open(name=BOOK))
        if legacy
        else directory.database(catalog)
    ) as db:
        handle = directory.acquire(db.get_handle)
        with directory.editing(handle):
            if not legacy:
                directory.install(handle)
            elif machine is not None:
                # Upgrade the saved connections book on write. Old recordings
                # stay read-only and default to the original PATH launcher.
                concept = handle.get_concept("Machine")
                if "collector_path" not in concept.get_property_definitions():
                    concept.define_property(
                        "collector_path", PropertyType.STRING, False
                    )
            if machine is not None:
                directory.ensure_buffer_field(
                    handle, "Machine" if legacy else "Connection"
                )
            if key:
                record = handle.record(key)
                if (
                    record["concept"] != ("Machine" if legacy else "Connection")
                    or _machine(record) != previous
                ):
                    raise ValueError("Connection changed. Refresh and try again.")
                if machine is None:
                    for field in handle.record(key)["properties"]:
                        handle.remove(key, field)
                else:
                    set_changes(
                        handle,
                        key,
                        msgspec.to_builtins(previous),
                        msgspec.to_builtins(machine),
                    )
            else:
                handle.create_record(
                    "Machine" if legacy else "Connection", msgspec.to_builtins(machine)
                )


class Sources:
    def __init__(self, default: Live, view_only: bool) -> None:
        self.default = default
        self.root = default.root
        self.view_only = view_only
        self.feeds = {default.name: default}
        self.index = CatalogIndex(self.root)
        self.lookup = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="gadren-select"
        )
        self.owned: dict[str, Monitor] = {}

    def resolve(self, name: str | None) -> Live:
        if not name:
            return self.default
        if name not in self.feeds:
            data = self.index.current
            if not (
                data and any(run.name == name for run in data.runs)
            ) and name not in sessions(self.root):
                raise ValueError("Unknown recording.")
            self.feeds[name] = Live(self.root, name)
        return self.feeds[name]

    def start(self, key: str, machine: Machine) -> None:
        if self.view_only or saved(self.root).get(key) != machine:
            raise ValueError("Refresh the connection before starting.")
        if key in self.owned and self.owned[key].thread.is_alive():
            raise ValueError("Already monitoring this connection.")
        monitor = Monitor(self.root, machine)
        monitor.start()
        self.owned[key] = monitor

    def stop(self, key: str) -> None:
        self.owned.pop(key).close()

    def close(self) -> None:
        self.index.close()
        self.lookup.shutdown(wait=False, cancel_futures=True)
        for monitor in self.owned.values():
            monitor.stop.set()
        for monitor in self.owned.values():
            monitor.close()
        self.owned.clear()


@dataclass(frozen=True)
class Editor:
    key: str
    original: Machine
    host: str
    environment: str
    collector_path: str
    interval: str
    buffer_samples: str
    metrics: bool

    def machine(self) -> Machine:
        m = self.original
        host = self.host.strip()
        env = self.environment.strip()
        path = self.collector_path.strip()
        check_source(host, env, path)
        same_source = (host, env, path) == (m.host, m.environment, m.collector_path)
        try:
            interval = int(self.interval)
            if not 250 <= interval <= 60000:
                raise ValueError
        except ValueError:
            raise ValueError("Sample interval must be 250–60000 ms.") from None
        try:
            capacity = int(self.buffer_samples)
            if not 1 <= capacity <= MAX_BUFFER:
                raise ValueError
        except ValueError:
            raise ValueError(f"Sample buffer must be 1–{MAX_BUFFER}.") from None
        return msgspec.structs.replace(
            m,
            host=host,
            environment=env,
            collector_path=path,
            interval_ms=interval,
            buffer_samples=capacity,
            metrics_only=self.metrics,
            version=m.version if same_source else "",
            machine_id=m.machine_id if self.key else uuid.uuid4().hex,
        )


@dataclass(frozen=True)
class DirectoryState:
    notice: str = ""
    profiles: dict[str, Machine] = dc_field(default_factory=dict)
    recordings: list[Recording] = dc_field(default_factory=list)
    refreshed: float = 0
    host: str | None = None
    editor: Editor | None = None


class MachineDirectory:
    @property
    def notice(self) -> str:
        return cast("DirectoryState", self.state.get()).notice

    @notice.setter
    def notice(self, value: str) -> None:
        self.state.update(lambda prior: replace(prior, notice=value))

    @property
    def profiles(self) -> dict[str, Machine]:
        return cast("DirectoryState", self.state.get()).profiles

    @profiles.setter
    def profiles(self, value: dict[str, Machine]) -> None:
        self.state.update(lambda prior: replace(prior, profiles=value))

    @property
    def recordings(self) -> list[Recording]:
        return cast("DirectoryState", self.state.get()).recordings

    @recordings.setter
    def recordings(self, value: list[Recording]) -> None:
        self.state.update(lambda prior: replace(prior, recordings=value))

    @property
    def refreshed(self) -> float:
        return cast("DirectoryState", self.state.get()).refreshed

    @refreshed.setter
    def refreshed(self, value: float) -> None:
        self.state.update(lambda prior: replace(prior, refreshed=value))

    @property
    def host(self) -> str | None:
        return cast("DirectoryState", self.state.get()).host

    @host.setter
    def host(self, value: str | None) -> None:
        self.state.update(lambda prior: replace(prior, host=value))

    @property
    def editor(self) -> Editor | None:
        return cast("DirectoryState", self.state.get()).editor

    @editor.setter
    def editor(self, value: Editor | None) -> None:
        self.state.update(lambda prior: replace(prior, editor=value))

    def __init__(
        self,
        sources: Sources,
        seed: Seed | None = None,
    ) -> None:
        self.sources, self.seed = sources, seed
        keys = seed.keys if seed else GripKeys(GripRegistry())
        self.state: AtomValueTap = atom(
            keys.key("gadren.directory"), initial=DirectoryState()
        )
        self.notice = ""
        self.profiles: dict[str, Machine] = {}
        self.recordings: list[Recording] = []
        self.generation = 0
        index = sources.index
        if seed:
            callback = seed.ui_guard(self.changed)
            with index.lock:
                index.listeners.add(callback)
            seed.cleanup(self.detach, callback)
            self.sync()
        else:
            self.refresh()

    def detach(self, callback: Callable[[], None]) -> None:
        self.generation += 1
        with self.sources.index.lock:
            self.sources.index.listeners.discard(callback)

    def changed(self) -> None:
        self.sync()

    def sync(self) -> None:
        data = self.sources.index.current
        self.profiles = data.profiles if data else {}
        self.notice = data.notice if data else "Loading machines…"
        runs = {r.name: r for r in data.runs} if data else {}
        for name, feed in self.sources.feeds.items():
            v = feed.latest
            if (
                isinstance(v, View)
                and v.recording == name
                and (not data or name in runs)
            ):
                runs[name] = Recording(
                    name, v.machine, LiveStatus(v.status, v.version, v.received)
                )
        self.recordings = list(runs.values())
        self.refreshed = time.time()

    def refresh(self) -> None:
        self.generation += 1
        if self.seed:
            self.notice = "Refreshing machines…"
            self.sources.index.update.set()
        else:
            try:
                self.sources.index.current = read_index(self.sources.root)
                self.sync()
            except READ_ERRORS:
                self.notice = "Cannot read the machine catalog."

    def latest(self, host: str) -> Recording | None:
        return max(
            (run for run in self.recordings if run.machine.host == host),
            key=lambda run: run.rank(self.refreshed),
            default=None,
        )

    def hosts(self) -> list[str]:
        return sorted(
            {m.host for m in self.profiles.values()}
            | {r.machine.host for r in self.recordings}
        )

    def connections(self, host: str) -> Iterator[tuple[str, Machine]]:
        for key, machine in self.profiles.items():
            if machine.host == host:
                yield key, machine

    def apply(self, operation: Callable[..., None], *args: object) -> None:
        if self.sources.view_only:
            return
        try:
            operation(*args)
        except ValueError as exc:
            self.notice = str(exc)
        except (OSError, RuntimeError, KeyError, msgspec.DecodeError) as exc:
            self.notice = f"Machine action failed ({type(exc).__name__})."
        else:
            self.refresh()


def connection_info(machine: Machine) -> str:
    info = "Metrics only" if machine.metrics_only else "Encrypted details"
    if machine.collector_path:
        info += f" · {machine.collector_path}"
    elif machine.environment:
        info += f" · {machine.environment}"
    return f"{machine.interval_ms} ms · buffer {machine.buffer_samples} · {info}"


class MachinePanel(MachineDirectory):
    def __init__(
        self,
        sources: Sources,
        seed: Seed | None = None,
    ) -> None:
        super().__init__(sources, seed)

    def edit(self, key: str = "", machine: Machine | None = None) -> None:
        self.notice = ""
        if machine is None:
            machine = Machine(metrics_only=True)
        self.editor = Editor(
            key,
            machine,
            machine.host,
            machine.environment,
            machine.collector_path,
            str(machine.interval_ms),
            str(machine.buffer_samples),
            machine.metrics_only,
        )

    def edit_field(self, key: str, value: str | bool) -> None:
        if self.editor is not None:
            updates: dict[str, Any] = {key: value}
            self.editor = replace(self.editor, **updates)

    def persist(self, remove: bool = False) -> None:
        e = self.editor
        assert e is not None
        if (remove and not e.key) or e.key in self.sources.owned:
            raise ValueError("Stop the monitor before changing the connection.")
        save(self.sources.root, e.key, e.original, None if remove else e.machine())

        self.editor = None

    def form(self, tab: Binding) -> Iterator[Item]:
        if self.notice:
            yield Item("machine-notice", "hint", self.notice)
        if self.editor:
            e = self.editor
            yield Item(
                "edit-title", "heading", "Edit machine" if e.key else "Add machine"
            )
            for key, label in (
                ("host", "SSH destination · leave blank for local"),
                ("collector_path", "Remote collector path · blank for PATH"),
                ("environment", "Managed environment ID · instead of a path"),
                ("interval", "Sample interval (ms)"),
                ("buffer_samples", f"Buffered samples (1–{MAX_BUFFER})"),
            ):
                yield Item(key + "-label", "label", label)
                yield Item(
                    key,
                    "input",
                    label,
                    lambda text, k=key: self.edit_field(k, text),
                    getattr(e, key),
                )
            yield Item(
                "metrics-only",
                "button",
                "Metrics only · On"
                if e.metrics
                else "Metrics only · Off (encrypted details)",
                lambda: self.edit_field("metrics", not e.metrics),
                e.metrics,
            )
            yield Item(
                "save",
                "primary",
                "Save",
                lambda: self.apply(self.persist),
                row="editor",
            )
            yield Item("discard", "button", "Cancel", self.cancel, row="editor")
            if e.key:
                yield Item(
                    "forget",
                    "button",
                    "Forget connection",
                    lambda: self.apply(self.persist, True),
                    enabled=e.key not in self.sources.owned,
                )
            return
        readonly = self.sources.view_only
        yield Item("connections", "heading", "Machines")
        if not readonly:
            yield Item("add-machine", "primary", "Add machine", self.edit, row="manage")
        yield Item("refresh-machines", "button", "Refresh", self.refresh, row="manage")
        if readonly:
            yield Item("viewer", "hint", "View only · open recordings from Launcher.")
        for index, host in enumerate(self.hosts()):
            yield Item(f"host-{index}", "heading", host_label(host))
            profiles = list(self.connections(host))
            if not readonly and not profiles and (run := self.latest(host)):
                yield Item(
                    "copy-" + run.name,
                    "button",
                    "Save as…",
                    lambda m=run.machine: self.edit(machine=m),
                )
            for key, machine in profiles:
                yield Item("info-" + key, "hint", connection_info(machine))
                if not readonly:
                    yield Item(
                        "edit-" + key,
                        "button",
                        "Edit",
                        lambda k=key, m=machine: self.edit(k, m),
                        enabled=key not in self.sources.owned,
                    )

    def cancel(self) -> None:
        self.editor = None
        self.notice = ""


def machines_form(tab: Binding) -> list[Item]:
    return list(tab.read(tab.keys.key("gadren.machines")).form(tab))
