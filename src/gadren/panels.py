"""Portable Task Manager presentation, with per-binding state."""

import os
import sys
import time
from dataclasses import dataclass

from gryth import ToolLink
from pyrolyze.desktop import PanelItem as Item

from .control import act
from .history import query as query_history
from .protection import Keys
from .store import Reader, View, sessions

LIST = "gadren.tasks.list"
INSPECT = "gadren.tasks.inspector"


def host_label(host):
    return host or ("This Mac" if sys.platform == "darwin" else "Local")


def when(received):
    return time.strftime("%d %b  %H:%M:%S", time.localtime(received))


def size(value):
    return "—" if value is None else f"{value / 1048576:,.1f}"


def inspect_link(row, v, recording=None):
    return ToolLink(
        INSPECT,
        {
            **({"recording": recording} if recording else {}),
            "pid": row.pid,
            "birth": row.birth,
            "epoch": v.sample.epoch,
            "boot": v.boot,
            **({"history_recording": v.recording} if v.offset and v.recording else {}),
            "version": v.version if v.offset or not row.birth else 0,
        },
    )


@dataclass
class State:
    source: object
    latest: object = None
    revision: int = 0
    query: str = ""
    sort: str = "cpu"
    reverse: bool = True
    history: View | None = None
    notice: str = ""
    revealed: tuple | None = None
    loaded: bool = False
    blocked: bool = False
    detail_page: int = 0
    time_input: str | None = None

    def choose(self, key):
        self.reverse = not self.reverse if self.sort == key else key in ("cpu", "rss")
        self.sort = key

    def search(self, text):
        self.query = text

    def seek(self, version, recording=None):
        self.revealed = None
        self.notice = ""
        self.time_input = None
        self.history = None
        self.blocked = bool(version)
        if not version:
            return
        root = self.source.root
        try:
            with Reader(root, self.source.name) as reader:
                if not recording or recording == self.source.name:
                    past = reader.read(at=version)
                else:
                    machine, _ = reader.metadata()
                    if recording not in sessions(root):
                        return
                    with Reader(root, recording) as other:
                        past = other.read(at=version)
                    if past.machine.host != machine.host:
                        return
        except Exception:  # noqa: BLE001 - inaccessible history must disable actions
            return
        if past.sample:
            self.blocked = False
            self.history = past

    def browse(self, current, until=None):
        self.revealed = None
        try:
            past, skipped = query_history(self.source.root, current, until=until)
        except Exception:  # noqa: BLE001 - keep the last valid selection
            self.notice = "Could not read history."
            return
        if not past:
            self.notice = "No retained sample there."
        else:
            self.time_input = None
            self.history = past
            self.notice = ""
            if past.recording != current.recording and until is None:
                self.notice = f"Recording boundary · {when(past.received)} to {when(current.received)}"
        if skipped:
            self.notice = (self.notice + " Some recordings are unavailable.").strip()

    def toggle_history(self, v):
        self.time_input = (
            time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(v.received))
            if self.time_input is None
            else None
        )
        self.notice = ""

    def jump(self, current):
        try:
            value = time.mktime(
                time.strptime(self.time_input.strip(), "%Y-%m-%d %H:%M:%S")
            )
        except (ValueError, OverflowError, OSError):
            self.notice = "Enter local time as YYYY-MM-DD HH:MM:SS."
            return
        self.browse(current, until=value)

    def reveal(self, v, row):
        self.revealed = None
        try:
            fields = Keys(self.source.root).open(row.sealed, v.boot, row.pid, row.birth)
            self.detail_page = 0
            self.revealed = (row.sealed, fields)
            self.notice = ""
        except Exception:  # noqa: BLE001 - never display a credential provider exception
            self.notice = "Protected details unavailable. Check the credential store."

    def action(self, v, row, force, confirm):
        def matches(view):
            if not isinstance(view, View) or not view.sample:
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
                or self.history
                or not matches(v)
                or not matches(self.latest)
            ):
                raise ValueError
            if confirm(row, force) is not True:
                return
            # Modal dialogs can run a nested event loop. Check both the selected
            # target and the latest committed observation after the user replies.
            if self.blocked or self.history or not matches(self.latest):
                raise ValueError
            with Reader(self.source.root, self.source.name) as reader:
                current = reader.read()
            if not matches(current):
                raise ValueError
            act(current, row.pid, row.birth, force=force, confirmed=True)
            self.notice = "Request sent. Waiting for the next observation."
        except Exception as exc:  # noqa: BLE001 - keep the action boundary fail-closed
            self.notice = f"Action refused ({type(exc).__name__})."


def _state(tab):
    tab.read(tab.keys.key("gadren.frame"))
    s = tab.read(tab.keys.key("gadren.panel"))
    if not s.loaded:
        s.loaded = True
        if tab.params.get("version"):
            s.seek(tab.params["version"], tab.params.get("history_recording"))
    return s


def _header(s):
    if s.blocked:
        return None, [
            Item("expired", "hint", "This history is unavailable or expired."),
            Item("latest", "button", "Latest", lambda: s.seek(0)),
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
        items.extend(
            [
                Item("stamp", "label", when(v.received), row="time", weight=1.85),
                Item(
                    "earlier",
                    "button",
                    "Earlier",
                    lambda: s.browse(v),
                    row="time",
                ),
                Item(
                    "history",
                    "button",
                    "History",
                    lambda: s.toggle_history(v),
                    row="time",
                ),
                Item(
                    "latest",
                    "button",
                    "Latest",
                    lambda: s.seek(0),
                    enabled=bool(s.history),
                    row="time",
                ),
            ]
        )
        if s.time_input is not None:
            items.extend(
                [
                    Item(
                        "local-time",
                        "input",
                        "YYYY-MM-DD HH:MM:SS",
                        lambda text: setattr(s, "time_input", text),
                        s.time_input,
                        row="jump",
                        weight=3,
                    ),
                    Item("go", "button", "Go", lambda: s.jump(v), row="jump"),
                ]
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


def process_form(tab):
    s = _state(tab)
    v, items = _header(s)
    if not v:
        return items
    sample = v.sample
    q = s.query.strip().casefold()
    rows = [
        r
        for r in sample.rows.values()
        if not q or q in r.name.casefold() or q in str(r.pid)
    ]

    def key(r):
        x = getattr(r, s.sort)
        return x.casefold() if s.sort == "name" else (-1 if x is None else x)

    rows.sort(key=key, reverse=s.reverse)
    result = ProcessRows(v, tuple(rows), (q, s.sort, s.reverse), s.source.name)
    used = sample.total - sample.available
    items.extend(
        [
            Item("cpu-key", "label", "SYSTEM CPU", row="keys", weight=1.12),
            Item("mem-key", "label", "MEMORY IN USE", row="keys", weight=1.9),
            Item("count-key", "label", "PROCESSES", row="keys"),
            Item("cpu", "label", f"{sample.cpu:.1f}%", row="stats", weight=1.12),
            Item(
                "mem",
                "label",
                f"{used / 2**30:.1f} / {sample.total / 2**30:.1f} GiB",
                row="stats",
                weight=1.9,
            ),
            Item("count", "label", f"{len(sample.rows):,}", row="stats"),
            Item(
                "filter",
                "input",
                "Filter by process or PID",
                s.search,
                s.query,
                row="find",
                weight=3,
            ),
            Item(
                "results",
                "label",
                f"{len(rows):,} of {len(sample.rows):,}",
                value=result,
                row="find",
                weight=1.1,
            ),
        ]
    )
    for k, title, w in (
        ("pid", "PID", 1),
        ("name", "Process", 2.5),
        ("cpu", "CPU %", 1.17),
        ("rss", "RSS MiB", 1.52),
    ):
        arrow = (" ↓" if s.reverse else " ↑") if s.sort == k else ""
        items.append(
            Item(
                "sort-" + k,
                "choice",
                title + arrow,
                lambda k=k: s.choose(k),
                s.sort == k,
                row="sort",
                weight=w,
            )
        )
    if not rows:
        items.append(Item("empty", "hint", "No matching processes"))
    return items


@dataclass(frozen=True)
class ProcessRows:
    """One immutable display order for both rendering and identity-bound links."""

    view: View
    rows: tuple
    order: tuple
    recording: str

    def link(self, index):
        return inspect_link(self.rows[index], self.view, self.recording)

    def text(self, index, column):
        row = self.rows[index]
        if column == 0:
            return str(row.pid)
        if column == 1:
            return row.name or "Restricted"
        if column == 2:
            return "—" if row.cpu is None else f"{row.cpu:.1f}"
        return size(row.rss)

    def fallback(self, tab):
        # Providers without a virtual table can use the standard scroll panel.
        for index in range(len(self.rows)):
            slot = str(index)
            yield Item("pid-" + slot, "number", self.text(index, 0), row=slot)
            yield Item(
                "proc-" + slot,
                "button",
                self.text(index, 1),
                lambda index=index: tab.desk.open(self.link(index)),
                row=slot,
                weight=2.5,
            )
            for column, key, weight in ((2, "cpu", 1.17), (3, "rss", 1.52)):
                yield Item(
                    key + "-" + slot,
                    "number",
                    self.text(index, column),
                    row=slot,
                    weight=weight,
                )


def inspector_form(tab):
    s = _state(tab)
    v, items = _header(s)
    if not v:
        return items
    pid = tab.params.get("pid")
    if pid is None:
        return items + [
            Item(
                "pick",
                "hint",
                "Select a name in Process List to open a separate inspector.",
            ),
            Item(
                "list",
                "button",
                "Open Process List",
                lambda: tab.desk.open(ToolLink(LIST)),
            ),
        ]
    birth = tab.params["birth"]
    r = v.sample.rows.get(pid)
    if r is None or r.birth != birth:
        r = v.exits.get(pid)
    boot = tab.params.get("boot")
    same_identity = v.sample.epoch == tab.params["epoch"]
    if birth and boot:
        # A process can survive a monitor restart. Never cross a machine reboot.
        same_identity = v.boot == boot
    if not birth:
        same_identity = (
            same_identity
            and s.history is not None
            and v.recording == tab.params.get("history_recording", s.source.name)
            and v.version == tab.params["version"]
        )
    if not r or not same_identity or r.birth != birth:
        s.revealed = None
        return items + [
            Item(
                "absent",
                "hint",
                "Process no longer observed in this sample. Choose Earlier to inspect its history.",
            )
        ]
    title = r.name or f"PID {pid}"
    if title != tab.title:
        tab.atoms[tab.keys.TITLE].set(title)
    ended = r is v.exits.get(pid)
    if not r.birth:
        items.append(
            Item(
                "uncertain",
                "hint",
                "Identity unavailable. This observation belongs only to this sample.",
            )
        )
    items.extend(
        [
            Item(
                "process",
                "heading",
                f"{r.name}   ·   PID {pid}" + ("   ·   Exited" if ended else ""),
            ),
            Item(
                "usage",
                "label",
                f"CPU   {r.cpu if r.cpu is not None else '—'} %     •     Threads   {r.threads if r.threads is not None else '—'}",
            ),
            Item(
                "memory",
                "label",
                f"Resident   {size(r.rss)} MiB     •     Shared   {size(r.shared)} MiB",
            ),
        ]
    )
    can_act = (
        not s.history
        and v.live()
        and v.sample.epoch == tab.params["epoch"]
        and not ended
        and bool(r.birth)
        and not v.machine.host
        and pid > 1
        and pid != os.getpid()
    )
    if not can_act:
        items.append(
            Item("inactive", "hint", "Actions require a verified live local process.")
        )
    else:
        items.extend(
            [
                Item(
                    "grace",
                    "button",
                    "Request exit…",
                    lambda confirm: s.action(v, r, False, confirm),
                    enabled=sys.platform != "win32",
                    row="action",
                ),
                Item(
                    "force",
                    "button",
                    "Force terminate…",
                    lambda confirm: s.action(v, r, True, confirm),
                    row="action",
                ),
            ]
        )
    if not r.sealed:
        s.revealed = None
        items.append(
            Item(
                "unavailable",
                "hint",
                "Details unavailable · "
                + ("metrics only" if v.machine.metrics_only else r.detail),
            )
        )
    elif s.revealed and s.revealed[0] == r.sealed:
        items.append(
            Item(
                "hide",
                "button",
                "Hide protected details",
                lambda: setattr(s, "revealed", None),
            )
        )
        lines = []
        for field_name, content in s.revealed[1].items():
            values = (
                [f"{k}={v}" for k, v in content.items()]
                if isinstance(content, dict)
                else content
                if isinstance(content, list)
                else [content]
            )
            for index, value in enumerate(values or ["(empty)"]):
                text = str(value) if value is not None else "Unavailable"
                for start in range(0, max(1, len(text)), 94):
                    lines.append(
                        f"{field_name.title()} {index + 1}   {text[start : start + 94]}"
                    )
        i = s.detail_page
        items.extend(
            [
                Item(
                    "detail-prev",
                    "button",
                    "Previous",
                    lambda: setattr(s, "detail_page", i - 10),
                    enabled=i > 0,
                    row="details",
                ),
                Item(
                    "detail-pos",
                    "label",
                    f"{i + 1}–{min(i + 10, len(lines))} of {len(lines)}",
                    row="details",
                ),
                Item(
                    "detail-next",
                    "button",
                    "Next",
                    lambda: setattr(s, "detail_page", i + 10),
                    enabled=i + 10 < len(lines),
                    row="details",
                ),
            ]
        )
        for n, line in enumerate(lines[i : i + 10]):
            items.append(Item("detail-" + str(n), "hint", line))
    else:
        s.revealed = None
        items.append(
            Item("show", "button", "Reveal protected details", lambda: s.reveal(v, r))
        )
    return items
