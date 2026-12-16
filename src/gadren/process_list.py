"""Process list filters, table and preview controls."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pyrolyze.desktop import PanelItem as Item

from .columns import COLUMNS, TEXT
from .graph_controls import _graph_link, _series
from .panel_state import CPU, MEMORY, _amount, _header, _state, inspect_link, size
from .store import View

if TYPE_CHECKING:
    from gryth import ToolLink
    from gryth_pyrolyze.binding import Binding

    from .model import Row


def process_form(tab: Binding) -> list[Item]:
    s = _state(tab)
    v, items = _header(s)
    if not v or v.sample is None:
        return items
    sample = v.sample
    q = s.query.strip().casefold()
    rows = [
        r
        for r in sample.rows.values()
        if not q or q in r.name.casefold() or q in str(r.pid)
    ]

    def key(r: Row) -> str | float:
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
    rows: tuple[Row, ...]
    order: tuple[str, str, bool]
    recording: str
    origin: int
    fields: tuple[str, ...] = tuple(COLUMNS)
    start: int = 0

    def link(self, index: int) -> ToolLink:
        return inspect_link(self.rows[index], self.view, self.recording, self.origin)

    def text(self, index: int, column: int) -> str:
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
