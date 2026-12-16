"""Shared chart links, metric choices and sample navigation."""

from __future__ import annotations

from typing import TYPE_CHECKING

from gryth import ToolLink

from .chart import Series
from .panel_state import CORES, CPU, LIST, _state

if TYPE_CHECKING:
    from gryth_pyrolyze.binding import Binding

    from ._types import Point
    from .live import Live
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


def _open_sample(tab: Binding, source: Live, point: Point) -> Binding | None:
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
            return None
    # Use the plotted recording and version even if a fresh sample arrived.
    _state(target).jump(point)
    desk.workbench.select(target.id)
    return target
