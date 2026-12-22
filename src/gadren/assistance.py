"""Optional Gryth tool for a single read-only Glial supplier."""

from __future__ import annotations

import asyncio
import json
import os
import re
import threading
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from queue import Empty, SimpleQueue
from typing import TYPE_CHECKING, cast
from uuid import uuid4

from grip_core import AtomValueTap
from grip_core import create_atom_value_tap as atom
from gryth import Plugin, Tool
from pyrolyze.desktop import PanelItem as Item

from .store import View

if TYPE_CHECKING:
    from collections.abc import Callable

    from glial import Binding as ValueBinding
    from grip_core.core.interfaces import Tap
    from gryth import Keys
    from gryth_pyrolyze.binding import Binding, Seed

    from ._types import LiveUpdate
    from .live import Live

TOOL = "gadren.assistance"
FRAME = TOOL + ".frame"
type Offer = tuple[str, str]
type Origin = tuple[str, str, str]


def _origin(value: LiveUpdate | None) -> Origin | None:
    if isinstance(value, View) and value.sample and value.live():
        return value.recording, value.boot, value.sample.epoch
    return None


class Connection:
    """Only this worker's loop owns the Glial bindings and consent."""

    def __init__(
        self,
        source: Live,
        origin: Origin,
        config: Path,
        cpu: bool,
        post: Callable[[Connection, str, Offer | None, bool], None],
    ) -> None:
        self.source = source
        self.origin = origin
        self.config = config
        self.cpu = cpu
        self.post = post
        self.thread = threading.Thread(
            target=self._run, name="gadren-assistance", daemon=True
        )
        self.stop_requested = threading.Event()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.task: asyncio.Task[None] | None = None
        self.decisions: SimpleQueue[tuple[str, bool]] = SimpleQueue()
        self.label = f"Gadren {uuid4().hex[:8]}"

    def stop(self) -> None:
        self.stop_requested.set()
        loop, task = self.loop, self.task
        if loop and task:
            try:
                loop.call_soon_threadsafe(task.cancel)
            except RuntimeError:
                pass  # worker has already closed its loop
        self.thread.join()

    def _run(self) -> None:
        try:
            asyncio.run(self._share())
            notice = "Disconnected. Connect again for a new pairing."
        except asyncio.CancelledError:
            notice = "Stopped. The recording ended or changed."
        except ImportError:
            notice = "Install the local Glial checkout with grip and live extras."
        except FileNotFoundError:
            notice = "Check the config and both schema files."
        except (OSError, TimeoutError):
            notice = "Connection failed. Check the node and config directory."
        except Exception as exc:  # noqa: BLE001 - report transport errors without leaking details
            notice = (
                "Provision a fresh host. No unused routes remain."
                if "route capacity exhausted" in str(exc)
                else "Connection failed. Check the local assistance configuration."
            )
        self.post(self, notice, None, True)

    async def _share(self) -> None:
        from glial import GripSource, Runtime, Scope
        from glial.live import Supplier

        config = self.config.resolve()
        if not all(
            config.with_name(filename).is_file()
            for filename in (config.name, "glade.ir.json", "assistance.ir.json")
        ):
            raise FileNotFoundError
        url = json.loads(config.read_bytes())["nodeUrl"]
        if not re.fullmatch(r"ws://127\.0\.0\.1:[0-9]{1,5}/?", url):
            raise ValueError("expected a loopback node")
        self.loop = asyncio.get_running_loop()
        task = asyncio.current_task()
        assert task is not None
        self.task = task
        if self.stop_requested.is_set():
            return
        initial = self.source.latest
        if (
            not isinstance(initial, View)
            or not initial.sample
            or _origin(initial) != self.origin
        ):
            raise asyncio.CancelledError
        runtime = Runtime()
        document = str(uuid4())

        def bind(name: str, value: float) -> ValueBinding:
            return runtime.bind(
                Scope(name, document), value, lambda _: None, source=GripSource
            )

        try:
            fields = {"sampleSequence": bind("sampleSequence", initial.sample.seq)}
            if self.cpu:
                fields["systemCpuPercent"] = bind(
                    "systemCpuPercent", initial.sample.cpu
                )
            supplier = Supplier("gadren", "local", self.label, document, fields)
            loop = asyncio.get_running_loop()

            def deliver(update: LiveUpdate) -> None:
                if (
                    not isinstance(update, View)
                    or not update.sample
                    or _origin(update) != self.origin
                ):
                    loop.call_soon_threadsafe(task.cancel)
                    return
                # Never queue a View or any process data on the supplier loop.
                loop.call_soon_threadsafe(
                    fields["sampleSequence"].set, update.sample.seq
                )
                if self.cpu:
                    loop.call_soon_threadsafe(
                        fields["systemCpuPercent"].set, update.sample.cpu
                    )

            self.source.subscribe(deliver)
            try:
                await supplier.start(
                    config,
                    config.with_name("glade.ir.json"),
                    config.with_name("assistance.ir.json"),
                )
                last = None
                approved_until = 0.0
                while (
                    supplier.error is None
                    and _origin(self.source.latest) == self.origin
                ):
                    pending = supplier.pending
                    try:
                        decision = self.decisions.get_nowait()
                    except Empty:
                        decision = None
                    if pending and decision and decision[0] == pending[0]:
                        try:
                            if decision[1]:
                                supplier.accept(pending[0])
                                approved_until = loop.time() + 300
                            else:
                                supplier.decline(pending[0])
                        except ValueError:
                            approved_until = 0.0
                        pending = supplier.pending
                    if pending:
                        approved_until = 0.0
                    status = (
                        "Pairing requested"
                        if pending
                        else "Approved for up to five minutes"
                        if loop.time() < approved_until
                        else "Connected. Waiting for a pairing request."
                    )
                    if (status, pending) != last:
                        self.post(self, status, pending, False)
                        last = status, pending
                    await asyncio.sleep(0.1)
            finally:
                self.source.unsubscribe(deliver)
                await supplier.stop()
        finally:
            runtime.close()


@dataclass(frozen=True)
class AssistanceState:
    config: str = ""
    cpu: bool = False
    status: str = "Disconnected"
    connection: Connection | None = None
    pending: Offer | None = None


class Panel:
    @property
    def config(self) -> str:
        return cast("AssistanceState", self.state.get()).config

    @config.setter
    def config(self, value: str) -> None:
        self.state.update(lambda prior: replace(prior, config=value))

    @property
    def cpu(self) -> bool:
        return cast("AssistanceState", self.state.get()).cpu

    @cpu.setter
    def cpu(self, value: bool) -> None:
        self.state.update(lambda prior: replace(prior, cpu=value))

    @property
    def status(self) -> str:
        return cast("AssistanceState", self.state.get()).status

    @status.setter
    def status(self, value: str) -> None:
        self.state.update(lambda prior: replace(prior, status=value))

    @property
    def connection(self) -> Connection | None:
        return cast("AssistanceState", self.state.get()).connection

    @connection.setter
    def connection(self, value: Connection | None) -> None:
        self.state.update(lambda prior: replace(prior, connection=value))

    @property
    def pending(self) -> Offer | None:
        return cast("AssistanceState", self.state.get()).pending

    @pending.setter
    def pending(self, value: Offer | None) -> None:
        self.state.update(lambda prior: replace(prior, pending=value))

    def __init__(self, source: Live, seed: Seed) -> None:
        self.source = source
        self.state: AtomValueTap = atom(seed.keys.key(FRAME), initial=AssistanceState())
        self.config = os.environ.get("GADREN_ASSISTANCE_CONFIG", "")
        self.cpu = False
        self.status = "Disconnected"
        self.post = seed.ui_guard(self._update)

    def _update(
        self, owner: Connection, status: str, pending: Offer | None, ended: bool
    ) -> None:
        if owner is self.connection:
            if ended:
                self.connection = None
            self.status, self.pending = status, pending

    def connect(self) -> None:
        if self.connection:
            return
        origin = _origin(self.source.latest)
        if not origin:
            self.status = (
                "Waiting for a live recording. Try again after a sample arrives."
            )
            return
        self.connection = Connection(
            self.source, origin, Path(self.config), self.cpu, self.post
        )
        self.status = "Connecting…"
        self.connection.thread.start()

    def stop(self) -> None:
        if self.connection:
            self.connection.stop()
            self.connection = None
        self.pending = None
        self.status = "Disconnected"

    def configure(self, path: str) -> None:
        self.stop()
        self.config = path

    def toggle(self) -> None:
        self.stop()
        self.cpu = not self.cpu

    def decide(self, token: str, accept: bool) -> None:
        if self.connection and self.pending and token == self.pending[0]:
            self.connection.decisions.put((token, accept))
            self.pending = None
            self.status = "Updating pairing…"


def form(tab: Binding) -> list[Item]:
    panel: Panel | None = tab.read(tab.keys.key(TOOL))
    if panel is None:
        return [
            Item(
                "assist-unavailable",
                "hint",
                "Open assistance in Gadren desktop to share a live recording.",
            )
        ]
    connected = panel.connection is not None
    items = [
        Item("assist-title", "heading", "Read-only assistance"),
        Item("assist-status", "hint", panel.status),
        Item(
            "assist-path",
            "input",
            "Local host config.json",
            panel.configure,
            value=panel.config,
            enabled=not connected,
        ),
        Item(
            "assist-fields",
            "hint",
            "Share the desktop startup recording’s sample sequence"
            + (" and system CPU percentage." if panel.cpu else " only."),
        ),
        Item(
            "assist-cpu",
            "button",
            "Exclude system CPU" if panel.cpu else "Include system CPU",
            panel.toggle,
            enabled=not connected,
        ),
    ]
    if not connected:
        items.append(
            Item(
                "assist-connect",
                "primary",
                "Connect",
                panel.connect,
                enabled=bool(panel.config),
            )
        )
    else:
        assert panel.connection is not None
        items.append(
            Item("assist-label", "selectable", "Session: " + panel.connection.label)
        )
        items.append(Item("assist-stop", "button", "Stop sharing", panel.stop))
    if panel.pending:
        token, consumer = panel.pending
        items.extend(
            [
                Item(
                    "assist-request",
                    "selectable",
                    f"Unverified client: {consumer!a}",
                ),
                Item(
                    "assist-decline",
                    "button",
                    "Decline",
                    partial(panel.decide, token, False),
                ),
                Item(
                    "assist-approve",
                    "primary",
                    "Approve read-only access",
                    partial(panel.decide, token, True),
                ),
            ]
        )
    return items


def plugin(keys: Keys, *, source: Live | None = None) -> Plugin:
    from .views import Assistance

    def taps(seed: Seed) -> tuple[Tap, ...]:
        if source is None:
            return atom(seed.keys.key(FRAME)), atom(seed.keys.key(TOOL))

        # Live clears its latest sample when the last subscriber leaves.
        # Keep this tab independent of Process List, even between connections.
        def keep_live(_update: LiveUpdate) -> None:
            pass

        source.subscribe(keep_live)
        seed.cleanup(source.unsubscribe, keep_live)
        panel = Panel(source, seed)
        seed.cleanup(panel.stop)
        return panel.state, atom(seed.keys.key(TOOL), initial=panel)

    return Plugin(
        keys.plugin(TOOL),
        tools={
            TOOL: Tool("Glade Assistance", views={"qt6": Assistance}, tab_taps=taps)
        },
    )
