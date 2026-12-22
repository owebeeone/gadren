"""Shared tab state, history navigation and panel header."""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from grip_core import AtomValueTap, GripRegistry
from grip_core import create_atom_value_tap as atom
from gryth import Keys as GripKeys
from gryth import ToolLink
from pyrolyze.desktop import PanelItem as Item

from .columns import TEXT
from .control import act
from .history import position
from .process_chart import ProcessTrend
from .protection import Keys
from .store import Reader, View
from .timeline import HistoryWorker

if TYPE_CHECKING:
    from collections.abc import Callable
    from concurrent.futures import Future

    from gryth_pyrolyze.binding import Binding

    from ._types import LiveUpdate, Point, ProcessDetails, SearchResult
    from .availability import Track
    from .backfill import Identity
    from .live import Live
    from .model import Row

LIST = "gadren.tasks.list"
INSPECT = "gadren.tasks.inspector"
GRAPH = "gadren.graph"
CPU = "gadren.system.cpu"
CORES = "gadren.system.cores"
MEMORY = "gadren.system.memory"
WINDOWS = {60: "1 minute", 600: "10 minutes", 3600: "1 hour", 0: "All"}


def host_label(host: str) -> str:
    return host or ("This Mac" if sys.platform == "darwin" else "Local")


def when(received: float) -> str:
    return time.strftime("%d %b  %H:%M:%S", time.localtime(received))


def _amount(value: float | None) -> str:
    if value is None:
        return "—"
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024:
            return f"{value:,} B" if unit == "B" else f"{value:,.1f} {unit}"
        value /= 1024
    return f"{value:,.1f} TiB"


def _count(value: int | None) -> str:
    return "—" if value is None else f"{value:,}"


def size(value: int | None) -> str:
    return "—" if value is None else f"{value / 1048576:,.1f}"


def inspect_link(
    row: Row, v: View, recording: str | None = None, origin: int | None = None
) -> ToolLink:
    assert v.sample is not None
    return ToolLink(
        INSPECT,
        {
            **({"recording": recording} if recording else {}),
            **({"origin": origin} if origin is not None else {}),
            "pid": row.pid,
            "birth": row.birth,
            "epoch": v.sample.epoch,
            "boot": v.boot,
            **({"history_recording": v.recording} if v.offset and v.recording else {}),
            **(
                {"received": float(v.received), "commit": v.commit_id}
                if v.offset or not row.birth
                else {}
            ),
            "version": v.version if v.offset or not row.birth else 0,
        },
    )


@dataclass(frozen=True)
class HistoryProgress:
    indexed: int = 0
    ready: bool = False
    fetching: bool = False
    partial: bool = False
    system: int = 0
    cores: int = 0
    io: int = 0
    process: int = 0
    process_pending: bool = False
    process_failed: int = 0
    process_progress: tuple[int, int] | None = None
    track: Track | None = None


@dataclass(init=False, eq=False)
class State:
    """Tab controller; tracked values live exclusively in its registered atoms."""

    source: Live
    atoms: dict[str, AtomValueTap]
    worker: HistoryWorker | None = None
    trend: ProcessTrend | None = None

    def __init__(
        self,
        source: Live,
        latest: LiveUpdate | None = None,
        window: int = 60,
        *,
        keys: GripKeys | None = None,
    ) -> None:
        self.source = source
        # Standalone controllers used without a desktop still have atom values.
        # Desktop controllers use the existing Binding registry and home.
        keys = keys or GripKeys(GripRegistry())
        self.atoms = {
            "progress": atom(
                keys.key("gadren.state.progress"), initial=HistoryProgress()
            ),
            "drag": atom(keys.key("gadren.state.drag")),
            "latest": atom(keys.key("gadren.state.latest"), initial=latest),
            "query": atom(keys.key("gadren.state.query"), initial=""),
            "sort": atom(keys.key("gadren.state.sort"), initial="cpu"),
            "reverse": atom(keys.key("gadren.state.reverse"), initial=True),
            "history": atom(keys.key("gadren.state.history"), initial=None),
            "notice": atom(keys.key("gadren.state.notice"), initial=""),
            "revealed": atom(keys.key("gadren.state.revealed"), initial=None),
            "blocked": atom(keys.key("gadren.state.blocked"), initial=False),
            "detail_page": atom(keys.key("gadren.state.detail_page"), initial=0),
            "window": atom(keys.key("gadren.state.window"), initial=window),
            "metrics": atom(keys.key("gadren.state.metrics"), initial=("cpu", "rss")),
            "process_identity": atom(
                keys.key("gadren.state.process_identity"), initial=None
            ),
            "target": atom(keys.key("gadren.state.target"), initial=None),
        }

    def observe_history(self) -> None:
        """Publish actual worker progress, including changes without a live sample."""
        timeline, trend = self.source.timeline, self.trend
        with timeline.lock:
            values = tuple(value for value in timeline.system.values() if value)
            identity = self.process_identity
            entry = timeline.availability.entries.get(identity) if identity else None
            progress = HistoryProgress(
                indexed=len(timeline.points),
                ready=timeline.ready,
                fetching=timeline.fetching,
                partial=timeline.skipped,
                system=len(values),
                cores=sum(value[4] is not None for value in values),
                io=sum(value[5] is not None for value in values),
                process=len(trend.values) if trend else 0,
                process_pending=trend.pending is not None if trend else False,
                process_failed=len(trend.failed) if trend else 0,
                process_progress=trend.progress if trend else None,
                track=entry.track if entry else None,
            )
        self.atoms["progress"].set(progress)

    @property
    def drag(self) -> tuple[Item, int] | None:
        return cast("tuple[Item, int] | None", self.atoms["drag"].get())

    @drag.setter
    def drag(self, value: tuple[Item, int] | None) -> None:
        self.atoms["drag"].set(value)

    @property
    def latest(self) -> LiveUpdate | None:
        return cast("LiveUpdate | None", self.atoms["latest"].get())

    @latest.setter
    def latest(self, value: LiveUpdate | None) -> None:
        self.atoms["latest"].set(value)

    @property
    def query(self) -> str:
        return cast("str", self.atoms["query"].get())

    @query.setter
    def query(self, value: str) -> None:
        self.atoms["query"].set(value)

    @property
    def sort(self) -> str:
        return cast("str", self.atoms["sort"].get())

    @sort.setter
    def sort(self, value: str) -> None:
        self.atoms["sort"].set(value)

    @property
    def reverse(self) -> bool:
        return cast("bool", self.atoms["reverse"].get())

    @reverse.setter
    def reverse(self, value: bool) -> None:
        self.atoms["reverse"].set(value)

    @property
    def history(self) -> View | None:
        return cast("View | None", self.atoms["history"].get())

    @history.setter
    def history(self, value: View | None) -> None:
        self.atoms["history"].set(value)

    @property
    def notice(self) -> str:
        return cast("str", self.atoms["notice"].get())

    @notice.setter
    def notice(self, value: str) -> None:
        self.atoms["notice"].set(value)

    @property
    def revealed(self) -> tuple[bytes, ProcessDetails] | None:
        return cast("tuple[bytes, ProcessDetails] | None", self.atoms["revealed"].get())

    @revealed.setter
    def revealed(self, value: tuple[bytes, ProcessDetails] | None) -> None:
        self.atoms["revealed"].set(value)

    @property
    def blocked(self) -> bool:
        return cast("bool", self.atoms["blocked"].get())

    @blocked.setter
    def blocked(self, value: bool) -> None:
        self.atoms["blocked"].set(value)

    @property
    def detail_page(self) -> int:
        return cast("int", self.atoms["detail_page"].get())

    @detail_page.setter
    def detail_page(self, value: int) -> None:
        self.atoms["detail_page"].set(value)

    @property
    def window(self) -> int:
        return cast("int", self.atoms["window"].get())

    @window.setter
    def window(self, value: int) -> None:
        self.atoms["window"].set(value)

    @property
    def metrics(self) -> tuple[str, ...]:
        return cast("tuple[str, ...]", self.atoms["metrics"].get())

    @metrics.setter
    def metrics(self, value: tuple[str, ...]) -> None:
        self.atoms["metrics"].set(value)

    @property
    def process_identity(self) -> Identity | None:
        return cast("Identity | None", self.atoms["process_identity"].get())

    @process_identity.setter
    def process_identity(self, value: Identity | None) -> None:
        self.atoms["process_identity"].set(value)

    @property
    def target(self) -> Point | None:
        return cast("Point | None", self.atoms["target"].get())

    @target.setter
    def target(self, value: Point | None) -> None:
        self.atoms["target"].set(value)

    def toggle(self, key: str) -> None:
        if key in self.metrics:
            if len(self.metrics) > 1:
                self.metrics = tuple(k for k in self.metrics if k != key)
        else:
            self.metrics = (*self.metrics, key)

    @property
    def loading(self) -> bool:
        return self.worker is not None and self.worker.pending is not None

    def choose(self, key: str) -> None:
        self.reverse = (
            not self.reverse
            if self.sort == key
            else key not in TEXT | {"pid", "uid", "pgid", "ppid"}
        )
        self.sort = key

    def search(self, text: str) -> None:
        self.query = text

    def seek(
        self,
        version: int,
        recording: str | None = None,
        *,
        received: float | None = None,
        commit: str = "",
    ) -> None:
        self.revealed = None
        self.notice = ""
        self.history = None
        self.blocked = bool(version)
        self.target = None
        if self.trend:
            self.trend.cancel()
        if self.worker:
            self.worker.cancel()
            if version:
                self.worker.submit(
                    (received, recording or self.source.name, version), commit=commit
                )
                if self.worker.pending and self.worker.pending.done():
                    self.finish(self.worker.pending)

    def slide(self, tip: Point, back: int, *, debounce: bool = True) -> None:
        if not back:
            self.seek(0)
            return
        target = self.source.timeline.target(tip, back)
        if target is None:
            self.notice = "No retained sample there."
            return
        self.jump(target, debounce=debounce)

    def jump(self, target: Point, *, debounce: bool = False) -> None:
        self.revealed = None
        self.target = target
        self.notice = ""
        if self.trend:
            self.trend.cancel()
        assert self.worker is not None
        self.worker.submit(target, debounce=debounce)

    def navigate(
        self, tip: Point, count: int, back: int, track: Track | None, direction: int = 0
    ) -> None:
        if track is not None:
            index = track.nearest(count - back, direction)
            if index is None:
                return
            back = count - index
            if (
                back
                and self.history
                and not self.loading
                and position(self.history) == self.source.timeline.target(tip, back)
            ):
                return
        self.slide(tip, back, debounce=not direction)

    def step(self, tip: Point, direction: int, track: Track | None = None) -> None:
        # Resolve from the pending destination too, so fast repeated clicks
        # advance once each while the worker is still reading the first one.
        selected = self.target or (position(self.history) if self.history else None)
        count, back = self.source.timeline.scale(tip, selected)
        self.navigate(
            tip, count, min(count, max(0, back + direction)), track, -direction
        )

    def finish(self, future: Future[SearchResult]) -> None:
        assert self.worker is not None
        self.worker.pending = self.worker.stop = None
        self.target = None
        self.revealed = None
        try:
            past, skipped = future.result()
        except Exception:  # noqa: BLE001 - keep the last valid selection
            self.notice = "Could not read history."
            return
        if (
            self.worker.generation != self.source.timeline.backfill.generation
            or not past
            or (past.machine.age and past.received + past.machine.age <= time.time())
        ):
            self.notice = "No retained sample there."
        else:
            self.blocked = False
            self.history = past
            self.notice = ""
            if past.recording != self.source.name:
                self.notice = "Recording boundary · Previous recording"
        if skipped:
            self.notice = (self.notice + " Some recordings are unavailable.").strip()

    def reveal(self, v: View, row: Row) -> None:
        self.revealed = None
        try:
            fields = Keys(self.source.root).open(row.sealed, v.boot, row.pid, row.birth)
            self.detail_page = 0
            self.revealed = (row.sealed, fields)
            self.notice = ""
        except Exception:  # noqa: BLE001 - never display a credential provider exception
            self.notice = "Protected details unavailable. Check the credential store."

    def action(
        self, v: View, row: Row, force: bool, confirm: Callable[[Row, bool], bool]
    ) -> None:
        def matches(view: LiveUpdate | None) -> bool:
            if not isinstance(view, View) or not view.sample or v.sample is None:
                return False
            candidate = view.sample.rows.get(row.pid)
            return (
                view.live()
                and not view.machine.host
                and view.boot == v.boot
                and view.sample.epoch == v.sample.epoch
                and candidate is not None
                and candidate.birth == row.birth
                and candidate.name == row.name
            )

        try:
            if (
                self.blocked
                or self.loading
                or self.history
                or not matches(v)
                or not matches(self.latest)
            ):
                raise ValueError
            if confirm(row, force) is not True:
                return
            # Modal dialogs can run a nested event loop. Check both the selected
            # target and the latest committed observation after the user replies.
            if self.blocked or self.loading or self.history or not matches(self.latest):
                raise ValueError
            with Reader(self.source.root, self.source.name) as reader:
                current = reader.read()
            if not matches(current):
                raise ValueError
            act(current, row.pid, row.birth, force=force, confirmed=True)
            self.notice = "Request sent. Waiting for the next observation."
        except Exception as exc:  # noqa: BLE001 - keep the action boundary fail-closed
            self.notice = f"Action refused ({type(exc).__name__})."


def _state(tab: Binding) -> State:
    return cast("State", tab.read(tab.keys.key("gadren.panel")))


def _header(s: State) -> tuple[View | None, list[Item]]:
    if s.blocked and s.loading:
        return None, [Item("loading", "heading", "Loading history…")]
    if s.blocked:
        return None, [
            Item("expired", "hint", "This history is unavailable or expired."),
            Item("return", "button", "Return to current", lambda: s.seek(0)),
        ]
    v = s.history or s.latest
    if not isinstance(v, View):
        return None, [Item("msg", "hint", v or "Connecting to recording…")]
    label = (
        "History"
        if s.history
        else ("Live" if v.live() else "Stale" if v.status == "recording" else v.status)
    )
    host = host_label(v.machine.host)
    items = [
        Item("source", "heading", host, row="time", weight=1.6),
        Item("status", "label", "● " + label.capitalize(), row="time", weight=1.1),
    ]
    if v.sample:
        items.append(Item("stamp", "label", when(v.received), row="time", weight=1.85))
        tip = (
            position(s.latest)
            if isinstance(s.latest, View) and s.latest.sample
            else position(v)
        )
        selected = s.target or (position(s.history) if s.history else None)
        timeline = s.source.timeline
        count, back = timeline.scale(tip, selected)
        identity = s.process_identity
        track = timeline.process_track(identity, v).through(count) if identity else None
        previous = track.nearest(count - back - 1, -1) if track else None
        following = track.nearest(count - back + 1, 1) if track else None
        text = f"{back:,} back" if back else "Current"
        if s.loading:
            text = f"Loading…  −{back:,}" if s.target else "Loading…"
        elif not timeline.ready or (track and track.pending):
            text = "Indexing…"
        items.extend(
            [
                Item(
                    "step-back",
                    "button",
                    "‹",
                    lambda: s.step(tip, 1, track),
                    enabled=back < count and (track is None or previous is not None),
                    row="timeline",
                    weight=0.48,
                ),
                Item(
                    "timeline",
                    "slider",
                    "Process history in samples",
                    lambda n: s.navigate(tip, count, n, track),
                    (count, back, track) if track else (count, back),
                    enabled=count > 0 and (track is None or bool(track.runs)),
                    row="timeline",
                    weight=3.3,
                ),
                Item(
                    "step-forward",
                    "button",
                    "›",
                    lambda: s.step(tip, -1, track),
                    enabled=back > 0 and (track is None or following is not None),
                    row="timeline",
                    weight=0.48,
                ),
                Item(
                    "loading" if s.loading else "distance",
                    "label",
                    text,
                    row="timeline",
                    weight=1.3,
                ),
            ]
        )
        if track and track.exits:
            exit_point = timeline.target(tip, count - track.exits[-1])
            if exit_point:
                items.append(
                    Item("confirmed-exit", "hint", "Exited · " + when(exit_point[0]))
                )
        if track and track.partial:
            items.append(
                Item(
                    "availability-error",
                    "hint",
                    "Some observation times are unavailable.",
                )
            )
        if s.history and not back:
            items.append(
                Item("return", "button", "Return to current", lambda: s.seek(0))
            )
    if v.gap or v.gaps or not v.live() and not s.history:
        text = (
            f"Gap from {when(v.gap_since)} to {when(v.received)}   ·   {v.reason}"
            if v.gap
            else f"{v.gaps} recorded gaps"
        )
        items.append(Item("gaps", "hint", f"{text}   ·   {v.status}"))
    if s.notice:
        items.append(Item("notice", "hint", s.notice))
    return v if v.sample else None, items
