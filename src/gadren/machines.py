"""Saved Machine records and explicitly owned monitors for the Gadren desktop."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING

import msgspec
from gryth import ToolLink
from gyldan_core import PropertyType
from pyrolyze.desktop import PanelItem as Item

from .feed import Monitor, destination
from .history import inventory
from .live import Live
from .panel_state import LIST, host_label, when
from .protocol import MAX_BUFFER
from .records import set_changes
from .remote import check_id
from .store import MACHINE_FIELDS, Catalog, Machine, sessions

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from gryth_pyrolyze.binding import Binding

    from ._types import Fields
    from .history import Recording

MACHINES = "gadren.tasks.machines"
# Configuration has its own writer in the same Gyldan catalog. It never edits
# a running monitor's recording or appears in the recording inventory.
BOOK = "gadren_machines"


def _machine(record: Fields) -> Machine | None:
    fields = record["properties"]
    return Machine(**fields) if fields.get("machine_id") else None


def saved(root: Path) -> dict[str, Machine]:
    catalog = Catalog(root)
    if not any(d.name == BOOK for d in catalog.databases()):
        return {}
    with catalog.open(name=BOOK, read_only=True) as db:
        return {
            record["id"]: machine
            for record in db.get_handle().records("Machine")
            if (machine := _machine(record)) is not None
        }


def save(
    root: Path, key: str, previous: Machine | None, machine: Machine | None
) -> None:
    catalog = Catalog(root)
    exists = any(d.name == BOOK for d in catalog.databases())
    if key and not exists:
        raise ValueError("Connection no longer available.")
    with catalog.open(name=BOOK) if exists else catalog.create(BOOK) as db:
        handle = db.get_handle()
        with handle.transaction():
            if not exists:
                handle.define_concept("Machine", MACHINE_FIELDS)
            elif machine is not None:
                concept = handle.get_concept("Machine")
                if "buffer_samples" not in concept.get_property_definitions():
                    concept.define_property(
                        "buffer_samples", PropertyType.NUMBER, False
                    )
            if key:
                if _machine(handle.record(key)) != previous:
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
                handle.create_record("Machine", msgspec.to_builtins(machine))


class Sources:
    def __init__(self, default: Live, view_only: bool) -> None:
        self.default = default
        self.root = default.root
        self.view_only = view_only
        self.feeds = {default.name: default}
        self.owned: dict[str, Monitor] = {}

    def resolve(self, name: str | None) -> Live:
        if not name:
            return self.default
        if name not in self.feeds:
            if name not in sessions(self.root):
                raise ValueError("Unknown recording.")
            self.feeds[name] = Live(self.root, name)
        return self.feeds[name]

    def start(self, key: str, machine: Machine) -> None:
        if self.view_only or saved(self.root).get(key) != machine:
            raise ValueError("Refresh the connection before starting.")
        if key in self.owned and self.owned[key].thread.is_alive():
            raise ValueError("Already monitoring this connection.")
        if machine.host:
            destination(machine.host)
        if machine.environment and (
            not machine.host or not check_id(machine.environment)
        ):
            raise ValueError("Invalid remote environment.")
        monitor = Monitor(self.root, machine)
        monitor.start()
        self.owned[key] = monitor

    def stop(self, key: str) -> None:
        self.owned.pop(key).close()

    def close(self) -> None:
        for monitor in self.owned.values():
            monitor.stop.set()
        for monitor in self.owned.values():
            monitor.close()
        self.owned.clear()


@dataclass
class Editor:
    key: str
    original: Machine
    host: str
    environment: str
    interval: str
    buffer_samples: str
    metrics: bool

    def machine(self) -> Machine:
        m = self.original
        host = destination(self.host.strip()) if self.host.strip() else ""
        env = self.environment.strip()
        if env and (not host or not check_id(env)):
            raise ValueError(
                "Enter a valid managed environment ID and SSH destination."
            )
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
            interval_ms=interval,
            buffer_samples=capacity,
            metrics_only=self.metrics,
            version=m.version if (host, env) == (m.host, m.environment) else "",
            machine_id=m.machine_id if self.key else uuid.uuid4().hex,
        )


def connection_info(machine: Machine) -> str:
    info = "Metrics only" if machine.metrics_only else "Encrypted details"
    if machine.environment:
        info += " · managed"
    return f"{machine.interval_ms} ms · buffer {machine.buffer_samples} · {info}"


class MachinePanel:
    def __init__(self, sources: Sources) -> None:
        self.sources = sources
        self.editor: Editor | None = None
        self.notice = ""
        self.profiles: dict[str, Machine] = {}
        self.recordings: list[Recording] = []
        self.refresh()

    def refresh(self) -> None:
        self.notice = ""
        self.recordings = []
        self.profiles = {}
        try:
            self.profiles = saved(self.sources.root)
            self.recordings, unavailable = inventory(self.sources.root)
            if unavailable:
                self.notice = "Some recordings are unavailable."
        except (OSError, RuntimeError, ValueError, KeyError, msgspec.DecodeError):
            self.notice = "Cannot read the machine catalog."
        self.refreshed = time.time()

    def open_machine(self, tab: Binding, host: str) -> None:
        # Resolve again on activation. Another monitor may have started after
        # the panel opened. Never substitute the default machine on failure.
        self.refresh()
        selected = max(
            (run for run in self.recordings if run.machine.host == host),
            key=lambda run: run.rank(self.refreshed),
            default=None,
        )
        if selected:
            tab.desk.open(ToolLink(LIST, {"recording": selected.name}))
        else:
            self.notice = "No recording available for this machine."

    def edit(self, key: str = "", machine: Machine | None = None) -> None:
        self.notice = ""
        if machine is None:
            machine = Machine(metrics_only=True)
        self.editor = Editor(
            key,
            machine,
            machine.host,
            machine.environment,
            str(machine.interval_ms),
            str(machine.buffer_samples),
            machine.metrics_only,
        )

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
            self.editor = None
            self.refresh()

    def persist(self, remove: bool = False) -> None:
        e = self.editor
        assert e is not None
        if (remove and not e.key) or e.key in self.sources.owned:
            raise ValueError("Stop the monitor before changing the connection.")
        save(self.sources.root, e.key, e.original, None if remove else e.machine())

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
                ("environment", "Managed environment ID · optional"),
                ("interval", "Sample interval (ms)"),
                ("buffer_samples", f"Buffered samples (1–{MAX_BUFFER})"),
            ):
                yield Item(key + "-label", "label", label)
                yield Item(
                    key,
                    "input",
                    label,
                    lambda text, k=key: setattr(e, k, text),
                    getattr(e, key),
                )
            yield Item(
                "metrics-only",
                "button",
                "Metrics only · On"
                if e.metrics
                else "Metrics only · Off (encrypted details)",
                lambda: setattr(e, "metrics", not e.metrics),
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
            yield Item("viewer", "hint", "View only · choose a machine below.")
        # Profiles and monitor launches get distinct IDs. The local machine
        # and each exact SSH destination get one list, regardless of profile.
        groups: dict[str, list[tuple[str, Machine]]] = {}
        for key, machine in self.profiles.items():
            groups.setdefault(machine.host, []).append((key, machine))
        latest: dict[str, Recording] = {}
        for candidate in self.recordings:
            host = candidate.machine.host
            groups.setdefault(host, [])
            if host not in latest or candidate.rank(self.refreshed) > latest[host].rank(
                self.refreshed
            ):
                latest[host] = candidate
        for index, host in enumerate(sorted(groups)):
            yield Item(f"host-{index}", "heading", host_label(host))
            run = latest.get(host)
            if run:
                status = (
                    "Live"
                    if run.live(self.refreshed)
                    else ("Last sample" if run.state.version else run.state.status)
                )
                stamp = when(run.state.received or run.state.started)
                yield Item(f"state-{index}", "hint", f"{status} · {stamp}")
                yield Item(
                    "open-" + run.name,
                    "primary",
                    "Open process list",
                    lambda h=host: self.open_machine(tab, h),
                    row=f"open-{index}",
                )
                if not readonly and not groups[host]:
                    yield Item(
                        "copy-" + run.name,
                        "button",
                        "Save as…",
                        lambda m=run.machine: self.edit(machine=m),
                        row=f"open-{index}",
                    )
            for key, machine in groups[host]:
                yield from self.profile_controls(key, machine)

    def profile_controls(self, key: str, m: Machine) -> Iterator[Item]:
        readonly = self.sources.view_only
        yield Item("info-" + key, "hint", connection_info(m))
        if not readonly:
            if key in self.sources.owned:
                yield Item(
                    "stop-" + key,
                    "button",
                    "Stop monitor",
                    lambda k=key: self.apply(self.sources.stop, k),
                    row=key,
                )
            else:
                yield Item(
                    "start-" + key,
                    "button",
                    "Start monitor",
                    lambda k=key, machine=m: self.apply(self.sources.start, k, machine),
                    row=key,
                )
            yield Item(
                "edit-" + key,
                "button",
                "Edit",
                lambda k=key, machine=m: self.edit(k, machine),
                enabled=key not in self.sources.owned,
                row=key,
            )

    def cancel(self) -> None:
        self.editor = None
        self.notice = ""


def machines_form(tab: Binding) -> list[Item]:
    return list(tab.read(tab.keys.key("gadren.machines")).form(tab))
