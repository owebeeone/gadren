"""System charts for the selected recording and time range."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from pyrolyze.desktop import PanelItem as Item

from .chart import Series
from .graph_controls import _metric_items, _open_sample, _series
from .history import position
from .model import SystemIO
from .panel_state import CORES, CPU, GRAPH, MEMORY, WINDOWS, _header, _state
from .process_chart import COUNTERS, rate
from .process_inspector import inspector_form

if TYPE_CHECKING:
    from gryth_pyrolyze.binding import Binding


def graph_form(tab: Binding) -> list[Item]:
    if tab.tool_id == GRAPH and "pid" in tab.params:
        return inspector_form(tab)
    state = _state(tab)
    v, items = _header(state)
    if not v or v.sample is None:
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
            if key not in state.metrics:
                continue
            values = (
                tuple(
                    rate(rows[i - 1][1][5], data[5], key)
                    if i and i not in breaks
                    else None
                    for i, (_, data) in enumerate(rows)
                )
                if rows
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
        empty: tuple[float, ...] = ()
        cores = (
            tuple(values[4] or () for _, values in rows)
            if rows
            else (empty,) * (len(targets) - 1) + (v.sample.cpu_per_core,)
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
