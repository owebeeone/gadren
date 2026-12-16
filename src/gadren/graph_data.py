"""System charts for the selected recording and time range."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from pyrolyze.desktop import PanelItem as Item

from .chart import Series
from .graph_controls import _series
from .history import position
from .metric_chart import NAMES
from .model import SystemIO
from .panel_state import CORES, CPU, MEMORY, _header, _state
from .process_chart import COUNTERS, rate
from .process_inspector import selected_process

if TYPE_CHECKING:
    from gryth_pyrolyze.binding import Binding

    from .panel_state import State
    from .store import View


@dataclass(frozen=True)
class Graph:
    title: str
    series: Series
    status: str
    reading: str = ""
    options: tuple[tuple[str, str], ...] = ()


def metrics(
    state: State,
    lines: dict[str, Series],
    title: str,
    status: str,
    *,
    system: bool = False,
) -> Graph:
    selected = tuple((key, lines[key]) for key in state.metrics if key in lines)
    series = replace(selected[0][1], lines=selected)
    options = tuple(
        (key, label)
        for key, label in NAMES.items()
        if key in lines or (system and key in SystemIO.__struct_fields__)
    )
    if not status and all(all(v is None for v in line.values) for _, line in selected):
        status = "No readings in this range"
    return Graph(title, series, status or series.period, options=options)


def graph_data(tab: Binding) -> tuple[list[Item], Graph | None]:
    state = _state(tab)
    v, items = _header(state)
    if not v or v.sample is None:
        return items, None
    if "pid" in tab.params:
        row = selected_process(tab, state, v, items)
        if row is None:
            return items, None
        assert state.trend is not None
        lines = state.trend.series(
            v, row, row is v.exits.get(row.pid), expanded=True, seconds=state.window
        )
        status = state.trend.status
        return items, metrics(state, lines, f"{row.name}   ·   PID {row.pid}", status)
    return items, system_graph(tab.tool_id, state, v)


def system_graph(tool: str, state: State, v: View) -> Graph:
    assert v.sample is not None
    rows, status, progress = state.source.timeline.window(
        v,
        state.window,
        cores=tool == CORES,
        io=tool != CORES
        and any(k in SystemIO.__struct_fields__ for k in state.metrics),
    )
    if rows:
        times = tuple(point[0] for point, _ in rows)
        cuts = tuple(
            i
            for i, (point, values) in enumerate(rows)
            if i and (values[3] or point[1] != rows[i - 1][0][1])
        )
        cpu = Series(times, tuple(data[0] for _, data in rows), 100, "%", cuts)
    else:
        cpu = _series(v, CPU)
    targets = (
        tuple(p for p, _ in rows)
        if rows
        else tuple((stamp, v.recording, version) for version, stamp, *_ in v.trend)
        or (position(v),)
    )
    cpu = replace(cpu, progress=progress, targets=targets)
    if tool == CORES:
        empty: tuple[float, ...] = ()
        cores = (
            tuple(values[4] or () for _, values in rows)
            if rows
            else (empty,) * (len(targets) - 1) + (v.sample.cpu_per_core,)
        )
        if any(cores):
            cpu = replace(cpu, cores=cores)
        elif not status:
            status = "No per-core readings in this time range"
        return Graph(
            "CPU Cores",
            cpu,
            status or cpu.period,
            "Total  " + cpu.label(cpu.values[-1]),
        )

    memory = (
        Series(
            cpu.times,
            tuple(data[1] - data[2] for _, data in rows),
            max(data[1] for _, data in rows),
            "GiB",
            cpu.cuts,
        )
        if rows
        else _series(v, MEMORY)
    )
    lines = {"cpu": cpu, "rss": replace(memory, progress=progress, targets=targets)}
    breaks = set(cpu.cuts)
    for key in SystemIO.__struct_fields__:
        if key not in state.metrics:
            continue
        values = (
            tuple(
                rate(rows[i - 1][1][5], data[5], key) if i and i not in breaks else None
                for i, (_, data) in enumerate(rows)
            )
            if rows
            else (None,) * len(cpu.times)
        )
        peak = max((n for n in values if n is not None), default=0)
        lines[key] = replace(
            cpu, values=values, maximum=max(1, peak), unit=COUNTERS[key]
        )
    graph = metrics(state, lines, "System metrics", status, system=True)
    if len(graph.series.lines) == 1:
        key, line = graph.series.lines[0]
        title = {"cpu": "System CPU", "rss": "Memory in use"}.get(key, NAMES[key])
        return replace(graph, title=title, reading=line.label(line.values[-1]))
    return graph
