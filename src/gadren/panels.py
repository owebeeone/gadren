"""Portable Task Manager presentation, with per-binding state."""

import os
import sys
import time
from dataclasses import dataclass, replace

from gryth import ToolLink
from pyrolyze.desktop import PanelItem as Item

from .chart import Series
from .columns import COLUMNS, TEXT
from .control import act
from .history import position
from .metric_chart import NAMES
from .model import SystemIO
from .process_chart import COUNTERS, ProcessTrend, rate
from .protection import Keys
from .store import Reader, View
from .timeline import HistoryWorker

LIST = "gadren.tasks.list"
INSPECT = "gadren.tasks.inspector"
GRAPH = "gadren.graph"
CPU = "gadren.system.cpu"
CORES = "gadren.system.cores"
MEMORY = "gadren.system.memory"
WINDOWS = {60: "1 minute", 600: "10 minutes", 3600: "1 hour", 0: "All"}


def host_label(host):
    return host or ("This Mac" if sys.platform == "darwin" else "Local")


def when(received):
    return time.strftime("%d %b  %H:%M:%S", time.localtime(received))


def _amount(value):
    if value is None:
        return "—"
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{value:,} B" if unit == "B" else f"{value:,.1f} {unit}"
        value /= 1024


def _count(value):
    return "—" if value is None else f"{value:,}"


def size(value):
    return "—" if value is None else f"{value / 1048576:,.1f}"


def inspect_link(row, v, recording=None, origin=None):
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
    window: int = 60
    metrics: tuple = ("cpu", "rss")

    def toggle(self, key):
        if key in self.metrics:
            if len(self.metrics) > 1:
                self.metrics = tuple(k for k in self.metrics if k != key)
        else:
            self.metrics = (*self.metrics, key)

    worker: HistoryWorker | None = None
    trend: ProcessTrend | None = None
    target: tuple | None = None

    @property
    def loading(self):
        return self.worker is not None and self.worker.pending is not None

    def choose(self, key):
        self.reverse = (
            not self.reverse
            if self.sort == key
            else key not in TEXT | {"pid", "uid", "pgid", "ppid"}
        )
        self.sort = key

    def search(self, text):
        self.query = text

    def seek(self, version, recording=None):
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
                self.worker.submit((None, recording or self.source.name, version))

    def slide(self, tip, back):
        if not back:
            self.seek(0)
            return
        target = self.source.timeline.target(tip, back)
        if target is None:
            self.notice = "No retained sample there."
            return
        self.jump(target)

    def jump(self, target):
        self.revealed = None
        self.target = target
        self.notice = ""
        if self.trend:
            self.trend.cancel()
        self.worker.submit(target)

    def step(self, tip, direction):
        # Resolve from the pending destination too, so fast repeated clicks
        # advance once each while the worker is still reading the first one.
        selected = self.target or (position(self.history) if self.history else None)
        count, back = self.source.timeline.scale(tip, selected)
        self.slide(tip, min(count, max(0, back + direction)))

    def finish(self, future):
        self.worker.pending = self.worker.stop = None
        self.target = None
        self.revealed = None
        try:
            past, skipped = future.result()
        except Exception:  # noqa: BLE001 - keep the last valid selection
            self.notice = "Could not read history."
            return
        if not past or (
            past.machine.age and past.received + past.machine.age <= time.time()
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


def _state(tab):
    tab.read(tab.keys.key("gadren.frame"))
    s = tab.read(tab.keys.key("gadren.panel"))
    if not s.loaded:
        s.loaded = True
        if tab.params.get("version"):
            s.seek(tab.params["version"], tab.params.get("history_recording"))
    return s


def _header(s):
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
        text = f"{back:,} back" if back else "Current"
        if s.loading:
            text = f"Loading…  −{back:,}" if s.target else "Loading…"
        elif not timeline.ready:
            text = "Indexing…"
        items.extend(
            [
                Item(
                    "step-back",
                    "button",
                    "‹",
                    lambda: s.step(tip, 1),
                    enabled=back < count,
                    row="timeline",
                    weight=0.48,
                ),
                Item(
                    "timeline",
                    "slider",
                    "Process history in samples",
                    lambda n: s.slide(tip, n),
                    (count, back),
                    enabled=count > 0,
                    row="timeline",
                    weight=3.3,
                ),
                Item(
                    "step-forward",
                    "button",
                    "›",
                    lambda: s.step(tip, -1),
                    enabled=back > 0,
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


def _series(v, metric):
    sample = v.sample
    trend = v.trend or (
        (v.version, v.received, sample.cpu, sample.total, sample.available),
    )
    times = tuple(p[1] for p in trend)
    if metric in (CPU, CORES):
        return Series(times, tuple(p[2] for p in trend), 100, "%")
    return Series(times, tuple(p[3] - p[4] for p in trend), sample.total, "GiB")


def _graph_link(metric, source, view, origin):
    params = {"recording": source.name, "origin": origin}
    if view.offset:
        params.update(history_recording=view.recording, version=view.version)
    return ToolLink(metric, params)


def _open_sample(tab, source, point):
    desk = tab.desk
    # A graph can outlive its originating list. Only reuse a tab on this feed.
    candidates = [
        t for t in desk.sessions.values() if t.tool_id == LIST and desk.live(t.id)
    ]
    candidates.sort(key=lambda t: t.id != tab.params.get("origin"))
    target = next((t for t in candidates if _state(t).source is source), None)
    if target is None:
        result = desk.open(ToolLink(LIST, {"recording": source.name}))
        target = desk.sessions.get(getattr(result, "tab_id", None))
        if target is None:
            _state(tab).notice = "Could not open the Process List."
            return
    # Use the plotted recording and version even if a fresh sample arrived.
    _state(target).jump(point)
    desk.workbench.select(target.id)
    for surface in desk.host.views.values():
        if getattr(surface.mount, "tab", None) is target:
            surface.raise_list()
            break


def _metric_items(tab, state, items, lines, title, status="", system=False):
    selected = tuple((key, lines[key]) for key in state.metrics if key in lines)
    series = replace(selected[0][1], lines=selected)
    items.append(Item("metric", "heading", title, row="metric", weight=2))
    options = tuple((key, NAMES[key]) for key in NAMES if key in lines)
    items.append(
        Item(
            "metrics",
            "button",
            "Metrics  ▾",
            state.toggle,
            value=(state.metrics, options),
            row="metric",
            weight=1.25,
        )
    )
    if system:
        items.append(
            Item(
                "menu",
                "button",
                WINDOWS[state.window] + "  ▾",
                lambda seconds: setattr(state, "window", seconds),
                value=(state.window, WINDOWS),
                row="metric",
            )
        )
    if not status and all(all(v is None for v in line.values) for _, line in selected):
        status = "No readings in this range"
    items.append(Item("period", "label", status or series.period))
    items.append(
        Item(
            "detail-plot",
            "chart",
            title + " · " + series.period,
            lambda point: _open_sample(tab, state.source, point),
            value=series,
        )
    )
    return items


def graph_form(tab):
    if tab.tool_id == GRAPH and "pid" in tab.params:
        return inspector_form(tab)
    state = _state(tab)
    v, items = _header(state)
    if not v:
        return items
    rows, status, progress = state.source.timeline.window(
        v,
        state.window,
        cores=tab.tool_id == CORES,
        io=tab.tool_id == GRAPH
        and any(k in SystemIO.__struct_fields__ for k in state.metrics),
    )
    if rows:
        times = tuple(point[0] for point, _ in rows)
        cuts = tuple(
            i
            for i, (point, values) in enumerate(rows)
            if i and (values[3] or point[1] != rows[i - 1][0][1])
        )
        if tab.tool_id in (CPU, CORES):
            series = Series(times, tuple(data[0] for _, data in rows), 100, "%", cuts)
        else:
            series = Series(
                times,
                tuple(data[1] - data[2] for _, data in rows),
                max(data[1] for _, data in rows),
                "GiB",
                cuts,
            )
    else:
        series = _series(v, tab.tool_id)
    targets = (
        tuple(p for p, _ in rows)
        if rows
        else tuple((stamp, v.recording, version) for version, stamp, *_ in v.trend)
        or (position(v),)
    )
    series = replace(series, progress=progress, targets=targets)
    if tab.tool_id == GRAPH:
        cpu = (
            Series(
                series.times, tuple(data[0] for _, data in rows), 100, "%", series.cuts
            )
            if rows
            else _series(v, CPU)
        )
        cpu = replace(cpu, progress=progress, targets=targets)
        lines = {"cpu": cpu, "rss": series}
        breaks = set(series.cuts)
        for key in SystemIO.__struct_fields__:
            values = (
                tuple(
                    rate(rows[i - 1][1][5], data[5], key)
                    if i and i not in breaks
                    else None
                    for i, (_, data) in enumerate(rows)
                )
                if rows and key in state.metrics
                else (None,) * len(series.times)
            )
            peak = max((n for n in values if n is not None), default=0)
            lines[key] = replace(
                series, values=values, maximum=max(1, peak), unit=COUNTERS[key]
            )
        return _metric_items(
            tab,
            state,
            items,
            lines,
            "System metrics",
            status,
            True,
        )
    title = {CPU: "System CPU", MEMORY: "Memory in use", CORES: "CPU Cores"}[
        tab.tool_id
    ]
    if tab.tool_id == CORES:
        cores = (
            tuple(values[4] or () for _, values in rows)
            if rows
            else ((),) * (len(targets) - 1) + (v.sample.cpu_per_core,)
        )
        if any(cores):
            series = replace(series, cores=cores)
        elif not status:
            status = "No per-core readings in this time range"
    current = series.label(series.values[-1])
    if tab.tool_id == CORES:
        current = "Total  " + current
    items.extend(
        [
            Item("metric", "heading", title, row="metric", weight=1.4),
            Item("reading", "label", current, row="metric"),
            Item(
                "menu",
                "button",
                WINDOWS[state.window] + "  ▾",
                lambda seconds: setattr(state, "window", seconds),
                value=(state.window, WINDOWS),
                row="metric",
                weight=1.15,
            ),
            Item("period", "label", status or series.period),
            Item(
                "detail-plot",
                "chart",
                title + " · " + series.period,
                lambda point: _open_sample(tab, state.source, point),
                value=series,
            ),
        ]
    )
    return items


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
        return x.casefold() if s.sort in TEXT else x

    present = [r for r in rows if getattr(r, s.sort) is not None]
    missing = [r for r in rows if getattr(r, s.sort) is None]
    rows = sorted(present, key=key, reverse=s.reverse) + missing
    result = ProcessRows(v, tuple(rows), (q, s.sort, s.reverse), s.source.name, tab.id)
    used = sample.total - sample.available
    cpu = _series(v, CPU)
    memory = _series(v, MEMORY)
    items.extend(
        [
            Item("cpu-key", "label", "SYSTEM CPU", row="keys"),
            Item("mem-key", "label", "MEMORY IN USE", row="keys"),
            Item("cpu", "label", f"{sample.cpu:.1f}%", row="stats"),
            Item(
                "mem",
                "label",
                f"{used / 2**30:.1f} / {sample.total / 2**30:.1f} GiB",
                row="stats",
            ),
            Item(
                "cpu-chart",
                "chart",
                "Open System CPU · " + cpu.period,
                lambda: tab.desk.open(_graph_link(CPU, s.source, v, tab.id)),
                value=cpu,
                row="charts",
            ),
            Item(
                "mem-chart",
                "chart",
                "Open Memory in use · " + memory.period,
                lambda: tab.desk.open(_graph_link(MEMORY, s.source, v, tab.id)),
                value=memory,
                row="charts",
            ),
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
                f"{len(rows):,} of {len(sample.rows):,}"
                if q
                else f"{len(rows):,} processes",
                value=result,
                row="find",
                weight=1.1,
            ),
        ]
    )
    for k, title in COLUMNS.items():
        w = {"name": 2.5, "cpu": 1.17, "rss": 1.52}.get(k, 1)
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
    origin: int
    fields: tuple = tuple(COLUMNS)
    start: int = 0

    def link(self, index):
        return inspect_link(self.rows[index], self.view, self.recording, self.origin)

    def text(self, index, column):
        row = self.rows[index]
        key = self.fields[column]
        value = getattr(row, key)
        if key == "name":
            return value or "Restricted"
        if value is None:
            return "—"
        if key in ("cpu", "gpu_percent"):
            return f"{value:.1f}"
        if key in ("rss", "shared"):
            return size(value)
        if key == "gpu_time_ns":
            return f"{value / 1e9:,.2f}"
        if key.endswith("_bytes") or "_bytes_" in key:
            return _amount(value)
        return str(value)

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
                "Process no longer observed in this sample. Move the slider back to inspect its history.",
            )
        ]
    title = r.name or f"PID {pid}"
    if tab.tool_id == GRAPH:
        title += " · Graph"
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
    if tab.tool_id == GRAPH:
        lines = s.trend.series(v, r, ended, expanded=True)
        return _metric_items(
            tab,
            s,
            items,
            lines,
            f"{r.name}   ·   PID {pid}",
            "Some process history is unavailable." if s.trend.failed else "",
        )

    def open_metrics():
        params = dict(
            inspect_link(r, v, s.source.name, tab.params.get("origin")).params
        )
        if s.history:
            params.update(version=v.version, history_recording=v.recording)
        tab.desk.open(ToolLink(GRAPH, params))

    cpu, memory = s.trend.series(v, r, ended)
    items.extend(
        [
            Item(
                "process",
                "heading",
                f"{r.name}   ·   PID {pid}" + ("   ·   Exited" if ended else ""),
            ),
            Item("cpu-key", "label", f"CPU  ·  0–{cpu.maximum}%", row="keys"),
            Item("mem-key", "label", "RESIDENT MEMORY", row="keys"),
            Item(
                "cpu",
                "label",
                cpu.label(r.cpu) if r.cpu is not None else "—",
                row="stats",
            ),
            Item(
                "mem",
                "label",
                memory.label(r.rss) if r.rss is not None else "—",
                row="stats",
            ),
            Item(
                "process-cpu",
                "chart",
                "Process CPU · " + cpu.period,
                lambda point: _open_sample(tab, s.source, point),
                value=cpu,
                row="process-charts",
            ),
            Item(
                "process-rss",
                "chart",
                "Resident memory · " + memory.period,
                lambda point: _open_sample(tab, s.source, point),
                value=memory,
                row="process-charts",
            ),
        ]
    )
    items.append(Item("open-metrics", "button", "Graph process metrics", open_metrics))
    if s.trend.failed:
        items.append(Item("partial", "hint", "Some process history is unavailable."))
    items.extend(
        [
            Item(
                "owner",
                "label",
                f"User   {r.username or '—'}     •     UID   {r.uid if r.uid is not None else '—'}",
            ),
            Item(
                "parentage",
                "label",
                f"Parent PID   {r.ppid if r.ppid is not None else '—'}     •     Process group   {r.pgid if r.pgid is not None else '—'}",
            ),
            Item(
                "kind",
                "label",
                f"Kind   {r.kind or '—'}     •     Idle wake-ups   {_count(r.idle_wakeups)}",
            ),
            Item(
                "usage",
                "label",
                f"Threads   {_count(r.threads)}     •     Shared memory   {_amount(r.shared)}",
            ),
            Item(
                "gpu",
                "label",
                f"GPU   {f'{r.gpu_percent:g}%' if r.gpu_percent is not None else '—'}     •     GPU time   {f'{r.gpu_time_ns / 1e9:.3f} s' if r.gpu_time_ns is not None else '—'}",
            ),
            Item(
                "disk",
                "label",
                f"Disk read   {_amount(r.disk_read_bytes)}     •     Written   {_amount(r.disk_written_bytes)}",
            ),
            Item(
                "traffic",
                "label",
                f"Sent   {_amount(r.network_bytes_sent)}     •     Received   {_amount(r.network_bytes_received)}",
            ),
            Item(
                "packets",
                "label",
                f"Packets sent   {_count(r.network_packets_sent)}     •     Received   {_count(r.network_packets_received)}",
            ),
        ]
    )
    if r.netns:
        traffic = v.sample.namespaces.get(r.netns)
        members = sum(p.netns == r.netns for p in v.sample.rows.values())
        items.extend(
            [
                Item(
                    "ns-title",
                    "heading",
                    f"Shared network traffic  ·  Namespace {r.netns}",
                ),
                Item(
                    "ns-count",
                    "hint",
                    f"{members} monitored processes  ·  All interfaces including loopback",
                ),
            ]
        )
        if traffic:
            items.extend(
                [
                    Item(
                        "ns-bytes",
                        "label",
                        f"Sent   {_amount(traffic.sent_bytes)}     •     Received   {_amount(traffic.received_bytes)}",
                    ),
                    Item(
                        "ns-packets",
                        "label",
                        f"Packets sent   {_count(traffic.sent_packets)}     •     Received   {_count(traffic.received_packets)}",
                    ),
                ]
            )
        else:
            items.append(
                Item(
                    "ns-missing", "hint", "Shared counters unavailable for this sample"
                )
            )
    can_act = (
        not s.loading
        and not s.history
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
