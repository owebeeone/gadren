"""Small multiples for logical CPUs, all using the total's time axis."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from PIL import Image, ImageDraw

from .appearance import mix
from .chart import PlotArea, _font, plot

if TYPE_CHECKING:
    from gryth_pyrolyze.appearance import Theme

    from ._types import Point
    from .chart import Series


def grid_layout(series: Series, width: int, size: int) -> tuple[int, int, int]:
    count = max(map(len, series.cores))
    # Prefer full rows near a square, within the available label width.
    capacity = max(1, int(width / (size * 6)))
    columns = min(capacity, math.ceil(math.sqrt(count)))
    if count % columns:
        if columns < capacity and count % (columns + 1) == 0:
            columns += 1
        elif columns > 2 and count % (columns - 1) == 0:
            columns -= 1
    rows = math.ceil(count / columns)
    return columns, rows, round(size * (6 + 3.7 * rows))


@dataclass(frozen=True)
class CoreAreas:
    total: PlotArea
    tiles: tuple[PlotArea, ...]

    def _hit(self, x: float, y: float) -> tuple[int | None, int | None]:
        for core, area in enumerate(self.tiles):
            i = area.index(x, y)
            if i is not None:
                return core, i
        return None, self.total.index(x, y)

    def target(self, x: float, y: float) -> Point | None:
        core, i = self._hit(x, y)
        if i is None or i < 0:
            return None
        series = self.total.series
        if core is not None and core >= len(series.cores[i]):
            return None
        return series.targets[i] if series.targets else None

    def hover(self, x: float, y: float) -> str:
        core, i = self._hit(x, y)
        if i is None:
            return ""
        if i < 0:
            return "No recorded sample"
        if core is None:
            return "Total  ·  " + self.total.hover(x, y)
        series = self.total.series
        if core >= len(series.cores[i]):
            return f"CPU {core}  ·  No recorded sample"
        return f"CPU {core}  ·  " + self.total.reading(i, series.cores[i][core])


def core_plot(
    series: Series,
    width: int,
    height: int,
    theme: Theme,
    size: int,
    *,
    background: bool = False,
) -> Image.Image:
    columns, rows, _ = grid_layout(series, width, size)
    total_height = max(6 * size, round(height * 1.35 / (rows + 1.35)))
    total = plot(series, width, total_height, theme, size, True, background=background)
    w, h = 2 * width, 2 * height
    image = Image.new("RGB", (w, h), theme.window)
    image.paste(total)
    draw = ImageDraw.Draw(image)
    base = mix(theme.window, theme.canvas, 0.5)
    grid = mix(base, theme.border, 0.65)
    fill = mix(base, theme.link, 0.17)
    gap = round(size * 0.95)
    tile_width = (w + gap) / columns
    tile_height = (h - 2 * total_height) / rows
    font = _font(min(size, max(10, int((tile_width - gap) / 8))))
    span = series.times[-1] - series.times[0]
    fractions = [(t - series.times[0]) / span if span else 1 for t in series.times]
    breaks = set(series.cuts)
    areas = []
    for core in range(max(map(len, series.cores))):
        row, col = divmod(core, columns)
        left = round(col * tile_width) + 8
        right = max(left + 1, round((col + 1) * tile_width) - gap - 12)
        y = 2 * total_height + round(row * tile_height) + size
        top = y + size
        bottom = 2 * total_height + round((row + 1) * tile_height) - size // 2
        areas.append(PlotArea(series, left / 2, right / 2, top / 2, bottom / 2))
        latest = series.cores[-1]
        value = series.label(latest[core]) if core < len(latest) else "—"
        draw.text((left, y), f"CPU {core}", font=font, fill=theme.text, anchor="lm")
        if not background:
            draw.text((right, y), value, font=font, fill=theme.link, anchor="rm")
        draw.rectangle((left, top, right, bottom), fill=base)
        for tick in range(5):
            x = left + (right - left) * tick / 4
            draw.line((x, top, x, bottom), grid, width=1)
        for tick in range(3):
            line = top + (bottom - top) * tick / 2
            draw.line((left, line, right, line), grid, width=1)

        if background:
            continue
        segment: list[tuple[float, float]] = []
        for i, (fraction, values) in enumerate(
            zip(fractions, series.cores, strict=True)
        ):
            if i in breaks or core >= len(values):
                _trace(draw, segment, bottom, fill, theme.link)
                segment.clear()
            if core < len(values):
                segment.append(
                    (
                        left + fraction * (right - left),
                        bottom - values[core] * (bottom - top) / 100,
                    )
                )
        _trace(draw, segment, bottom, fill, theme.link)
        if segment:
            px, py = segment[-1]
            draw.ellipse((px - 4, py - 4, px + 4, py + 4), fill=theme.link)
    if background:
        image.info["ticks"] = total.info["ticks"]
        image.info["tile_font"] = getattr(font, "size", size)
    image.info["plot_area"] = CoreAreas(total.info["plot_area"], tuple(areas))
    return image


def _trace(
    draw: ImageDraw.ImageDraw,
    points: list[tuple[float, float]],
    bottom: int,
    fill: str,
    ink: str,
) -> None:
    if len(points) == 1:
        x, y = points[0]
        draw.ellipse((x - 3, y - 3, x + 3, y + 3), fill=ink)
    elif points:
        draw.polygon(
            [(points[0][0], bottom), *points, (points[-1][0], bottom)], fill=fill
        )
        draw.line(points, fill=ink, width=3, joint="curve")
