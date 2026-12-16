"""Shared chart links, metric choices and sample navigation."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from gryth import ToolLink
from pyrolyze.desktop import PanelItem as Item

from .chart import Series
from .metric_chart import NAMES
from .model import SystemIO
from .panel_state import CORES, CPU, LIST, WINDOWS, _state

if TYPE_CHECKING:
    from gryth_pyrolyze.binding import Binding

    from ._types import Point
    from .live import Live
    from .panel_state import State
    from .recording_schema import View


def _series(v: View, metric: str) -> Series:
    sample = v.sample
    assert sample is not None
    trend = v.trend or (
        (v.version, v.received, sample.cpu, sample.total, sample.available),
    )
    times = tuple(p[1] for p in trend)
    if metric in (CPU, CORES):
        return Series(times, tuple(p[2] for p in trend), 100, "%")
    return Series(times, tuple(p[3] - p[4] for p in trend), sample.total, "GiB")


def _graph_link(metric: str, source: Live, view: View, origin: int) -> ToolLink:
    params = {"recording": source.name, "origin": origin}
    if view.offset:
        params.update(history_recording=view.recording, version=view.version)
    return ToolLink(metric, params)


def _open_sample(tab: Binding, source: Live, point: Point) -> None:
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


def _metric_items(
    tab: Binding,
    state: State,
    items: list[Item],
    lines: dict[str, Series],
    title: str,
    status: str = "",
    system: bool = False,
) -> list[Item]:
    selected = tuple((key, lines[key]) for key in state.metrics if key in lines)
    series = replace(selected[0][1], lines=selected)
    items.append(Item("metric", "heading", title, row="metric", weight=2))
    options = tuple(
        (key, label)
        for key, label in NAMES.items()
        if key in lines or (system and key in SystemIO.__struct_fields__)
    )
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
