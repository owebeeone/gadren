"""Aligned metric plots for one machine or one process lifetime."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from PIL import Image, ImageDraw

from .appearance import mix
from .chart import PlotArea, _clock, _font

if TYPE_CHECKING:
    from collections.abc import Sequence

    from gryth_pyrolyze.appearance import Theme

    from ._types import Point
    from .chart import Series

NAMES = {
    "cpu": "CPU",
    "rss": "Memory",
    "disk_read_bytes": "Disk read",
    "disk_written_bytes": "Disk write",
    "network_bytes_received": "Net in",
    "network_bytes_sent": "Net out",
    "network_packets_received": "Packets in",
    "network_packets_sent": "Packets out",
    "threads": "Threads",
    "idle_wakeups": "Wake-ups",
    "shared": "Shared RAM",
    "gpu_percent": "GPU",
    "gpu_time_ns": "GPU time",
}


type Lines = tuple[tuple[str, Series], ...]


def colour(theme: Theme, key: str) -> str:
    # Keep a metric's colour stable across selections.
    accents = (
        theme.link,
        theme.ok,
        theme.warn,
        theme.error,
        "#ac80ed",
        "#32b3c7",
        "#da789b",
        "#87b23b",
        "#b69155",
        "#748cee",
        "#ba70bb",
        "#28a799",
        "#db7546",
    )
    return mix(accents[list(NAMES).index(key)], theme.text, 0.13)


def groups(series: Series) -> list[list[tuple[str, Series]]]:
    units: dict[str, list[tuple[str, Series]]] = {}
    for key, line in series.lines:
        units.setdefault(line.unit, []).append((key, line))
    return list(units.values())


@dataclass(frozen=True)
class MetricAreas:
    areas: tuple[tuple[PlotArea, Lines], ...]
    lines: Lines

    def hit(self, x: float, y: float) -> tuple[int | None, Lines]:
        for area, lines in self.areas:
            i = area.index(x, y)
            if i is not None:
                return i, lines
        return None, ()

    def target(self, x: float, y: float) -> Point | None:
        i, lines = self.hit(x, y)
        if i is not None and i >= 0:
            for _, line in lines:
                if line.targets and line.values[i] is not None:
                    return line.targets[i]
        return None

    def hover(self, x: float, y: float) -> str:
        i, _ = self.hit(x, y)
        if i is None:
            return ""
        if i < 0:
            return "No recorded sample"
        area = self.areas[0][0]
        stamp = area.reading(i, 0).split("  ·  ", 1)[-1]
        return "\n".join(
            [stamp]
            + [
                f"{NAMES[key]}  {line.label(line.values[i])}"
                for key, line in self.lines
            ]
        )

    def cursor(self, x: float, y: float) -> int | None:
        i, _ = self.hit(x, y)
        if i is None or i < 0:
            return None
        first = self.areas[0][0]
        stamps = first.series.times
        span = stamps[-1] - stamps[0]
        return round(
            first.left + (first.right - first.left) * (stamps[i] - stamps[0]) / span
            if span
            else first.right
        )


def draw_metrics(
    series: Series,
    width: int,
    height: int,
    theme: Theme,
    size: int,
    *,
    background: bool = False,
) -> Image.Image:
    w, h = width * 2, height * 2
    image = Image.new("RGB", (w, h), theme.window)
    draw = ImageDraw.Draw(image)
    base = mix(theme.window, theme.canvas, 0.5)
    grid = mix(base, theme.border, 0.7)
    font = _font(min(size, max(15, width // 15)))
    groups_by_unit = groups(series)
    stacked = len(groups_by_unit) > 2
    panes = [[group] for group in groups_by_unit] if stacked else [groups_by_unit]

    def axis(group: Sequence[tuple[str, Series]]) -> tuple[float, list[str]]:
        maximum = max(line.maximum for _, line in group)
        unit = group[0][1].unit
        if unit == "threads":
            maximum = max(4, 4 * ((maximum + 3) // 4))
        return maximum, [group[0][1].label(maximum * i / 4) for i in range(5)]

    def margin(group: Sequence[tuple[str, Series]]) -> int:
        return int(max(font.getlength(s) for s in axis(group)[1])) + 26

    left = min(int(w * 0.32), max(margin(g) for g in groups_by_unit))
    right = w - (
        min(int(w * 0.32), margin(groups_by_unit[1]))
        if len(groups_by_unit) == 2
        else 16
    )
    right = max(left + 2, right)
    if series.progress is not None:
        done, total = series.progress
        draw.line((left, 6, right, 6), theme.border, 8)
        draw.line(
            (left, 6, left + (right - left) * (done / total if total else 0.25), 6),
            theme.link,
            8,
        )
    start, end = series.times[0], series.times[-1]
    span = end - start

    def xcoord(t: float) -> float:
        return left + (right - left) * (t - start) / span if span else right

    areas = []
    labels_at = []
    limits = {}
    # Label the visible lines without reserving space for unselected metrics.
    legend_x, legend_y = 12, 18 if series.progress is not None else 4
    for key, _ in series.lines:
        label = NAMES[key]
        length = round(font.getlength(label)) + 48
        if legend_x > 12 and legend_x + length > w:
            legend_y += size + 6
            legend_x = 12
        color = colour(theme, key)
        draw.line(
            (legend_x, legend_y + size // 2, legend_x + 20, legend_y + size // 2),
            color,
            5,
        )
        draw.text((legend_x + 26, legend_y), label, anchor="lt", font=font, fill=color)
        legend_x += length
    offset = legend_y + size + 6
    lane = (h - offset - size - 30) // len(panes)
    for j, pane in enumerate(panes):
        top = offset + j * lane + size + 6
        bottom = max(top + 2, offset + (j + 1) * lane - 10)
        draw.rounded_rectangle((left, top, right, bottom), 6, fill=base)
        for i in range(5):
            y = bottom - (bottom - top) * i / 4
            draw.line((left, y, right, y), grid, 2)
        ticks = max(
            1, min(8, int((right - left) / (font.getlength("00:00:00.000") + 16)))
        )
        for i in range(ticks + 1):
            x = left + (right - left) * i / ticks
            draw.line((x, top, x, bottom), grid, 2)
            if j == len(panes) - 1 and (
                i or span and right - left > 2 * font.getlength("00:00:00")
            ):
                if background:
                    labels_at.append((x / 2, (bottom + 16) / 2, i, ticks))
                    continue
                draw.text(
                    (x, bottom + 16),
                    _clock(start + span * i / ticks, 0 < span < 1),
                    font=font,
                    fill=theme.muted,
                    anchor="lt" if not i else "rt" if i == ticks else "mt",
                )
        lines = tuple(pair for group in pane for pair in group)
        areas.append(
            (PlotArea(series, left / 2, right / 2, top / 2, bottom / 2), lines)
        )
        for side, group in enumerate(pane):
            maximum, labels = axis(group)
            ink = colour(theme, group[0][0]) if len(group) == 1 else theme.text
            for i, label in enumerate(labels):
                y = bottom - (bottom - top) * i / 4
                draw.text(
                    (right + 12 if side else left - 12, y),
                    label,
                    font=font,
                    fill=ink,
                    anchor="lm" if side else "rm",
                )
            if group[0][1].unit == "%" and maximum > 100:
                y = bottom - (bottom - top) * 100 / maximum
                for x in range(left, right, 16):
                    draw.line((x, y, min(x + 9, right), y), theme.text, 2)
                draw.text(
                    (left + 8, y - 3),
                    "100%",
                    anchor="lb",
                    font=font,
                    fill=theme.text,
                    stroke_width=2,
                    stroke_fill=base,
                )
            if background:
                limits[group[0][1].unit] = maximum
                continue
            for key, line in group:
                ink = colour(theme, key)
                cuts = set(line.cuts)
                segment: list[tuple[float, float]] = []

                def flush(
                    segment: list[tuple[float, float]] = segment, ink: str = ink
                ) -> None:
                    if len(segment) > 1:
                        draw.line(segment, ink, 4, joint="curve")
                    if segment:
                        x, y = segment[-1]
                        draw.ellipse((x - 4, y - 4, x + 4, y + 4), fill=ink)
                    segment.clear()

                for i, (stamp, value) in enumerate(
                    zip(line.times, line.values, strict=True)
                ):
                    if i in cuts or value is None:
                        flush()
                    if value is not None:
                        segment.append(
                            (xcoord(stamp), bottom - (bottom - top) * value / maximum)
                        )
                flush()
    if background:
        image.info.update(
            ticks=labels_at, limits=limits, label_size=getattr(font, "size", size)
        )
    image.info["plot_area"] = MetricAreas(tuple(areas), series.lines)
    return image
