"""Machine and process samples plotted by local receipt time in Qt."""

from __future__ import annotations

import time
from bisect import bisect_left
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING, cast

from PIL import Image, ImageDraw, ImageFont

from .appearance import mix

if TYPE_CHECKING:
    from gryth_pyrolyze.appearance import Theme
    from pyrolyze.desktop import PanelItem as Item

    from ._types import Box, Point
    from ._ui_types import Surface


def _clock(timestamp: float, fine: bool = False) -> str:
    label = time.strftime("%H:%M:%S", time.localtime(timestamp))
    return label + (f".{int(timestamp * 1000) % 1000:03d}" if fine else "")


@dataclass(frozen=True)
class Series:
    times: tuple[float, ...]
    values: tuple[float | None, ...]
    maximum: float
    unit: str
    cuts: tuple[int, ...] = ()
    progress: tuple[int, int] | None = None
    targets: tuple[Point, ...] = ()
    cores: tuple[tuple[float, ...], ...] = ()
    per_process: bool = False
    lines: tuple[tuple[str, Series], ...] = ()

    def label(self, value: float | None) -> str:
        if value is None:
            return "Unavailable"
        if self.unit == "B/s":
            for prefix in ("", "Ki", "Mi", "Gi", "Ti"):
                if value < 1024 or prefix == "Ti":
                    return f"{value:,.1f} {prefix}B/s"
                value /= 1024
        if self.unit == "threads":
            return f"{value:,.0f}"
        if self.unit in ("pkt/s", "wake/s", "s"):
            return f"{value:,.1f} {self.unit}"
        if self.unit == "MiB":
            if 0 < value < 1024:
                return f"{value:g} B"
            if 0 < value < 2**20:
                return f"{value / 1024:,.1f} KiB"
            return f"{value / 2**20:,.1f} MiB"
        if self.unit == "%":
            return f"{value:g}%" if value == int(value) else f"{value:.1f}%"
        return f"{value / 2**30:.2f}".rstrip("0").rstrip(".") + " GiB"

    @property
    def period(self) -> str:
        if len(self.times) == 1:
            return f"{_clock(self.times[-1])}  ·  1 sample"
        fine = self.times[-1] - self.times[0] < 1
        return f"{_clock(self.times[0], fine)} – {_clock(self.times[-1], fine)}  ·  {len(self.times)} samples"


@dataclass(frozen=True)
class PlotArea:
    series: Series
    left: float
    right: float
    top: float
    bottom: float

    def index(self, x: float, y: float) -> int | None:
        if not (self.left - 1 <= x <= self.right + 1 and self.top <= y <= self.bottom):
            return None
        times = self.series.times
        span = times[-1] - times[0]
        width = self.right - self.left
        if not span:
            if abs(x - self.right) > 6:
                return None
            i = len(times) - 1
        else:
            stamp = times[0] + span * (x - self.left) / width
            i = min(bisect_left(times, stamp), len(times) - 1)
            if i and times[i - 1] < stamp < times[i]:
                before, after = stamp - times[i - 1], times[i] - stamp
                if i in self.series.cuts and min(before, after) * width / span > 3:
                    return -1
                if before < after:
                    i -= 1
        return i

    def target(self, x: float, y: float) -> Point | None:
        i = self.index(x, y)
        if (
            i is not None
            and i >= 0
            and self.series.targets
            and self.series.values[i] is not None
        ):
            return self.series.targets[i]
        return None

    def hover(self, x: float, y: float) -> str:
        i = self.index(x, y)
        if i is None:
            return ""
        if i < 0:
            return "No recorded sample"
        return self.reading(i, self.series.values[i])

    def reading(self, i: int, value: float | None) -> str:
        times = self.series.times
        date = (
            time.strftime("%d %b  ", time.localtime(times[i]))
            if times[-1] - times[0] >= 86400
            else ""
        )
        fine = len(times) > 1 and times[-1] - times[0] < 0.9 * (len(times) - 1)
        return f"{self.series.label(value)}  ·  {date}{_clock(times[i], fine)}"


@lru_cache(maxsize=32)
def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return ImageFont.load_default(size=size)


def plot(
    series: Series,
    width: int,
    height: int,
    theme: Theme,
    size: int,
    detail: bool,
    *,
    background: bool = False,
) -> Image.Image:
    w, h = width * 2, height * 2
    ink = theme.link if series.unit == "%" else theme.ok
    image = Image.new("RGB", (w, h), theme.window)
    draw = ImageDraw.Draw(image)
    base = mix(theme.window, theme.canvas, 0.5)
    font = _font(size)
    start, end = series.times[0], series.times[-1]
    span = end - start
    ymax = series.maximum
    divisions = 4 if h < 26 * size else 10 if series.unit == "%" else 8
    if series.per_process and series.unit == "%" and ymax > 100:
        divisions = int(ymax / 100) if ymax > 200 else 4
        divisions = min(12, divisions)
    labels = [series.label(ymax * i / divisions) for i in range(divisions + 1)]
    left = round(max(font.getlength(t) for t in labels)) + 30 if detail else 8
    right = max(left + 1, w - 12)
    top = size if detail else 6
    bottom = max(top + 1, h - size - (30 if detail else 13))
    if series.progress is not None:
        completed, total = series.progress
        # Keep the progress track separate from the plotted values and axes.
        draw.rounded_rectangle((left, 2, right, 12), 5, fill=theme.border)
        if total and completed and not background:
            draw.rounded_rectangle(
                (left, 2, left + (right - left) * completed / total, 12), 5, fill=ink
            )
        if not total and not background:
            for block in range(left, right, 32):
                draw.rectangle((block, 2, min(right, block + 16), 12), fill=ink)
        top += 16
    image.info["plot_area"] = PlotArea(series, left / 2, right / 2, top / 2, bottom / 2)
    grid = mix(base, theme.border, 0.8)
    draw.rounded_rectangle((left, top, right, bottom), 6, fill=base)
    for i, label in enumerate(labels):
        y = bottom - i * (bottom - top) / divisions
        draw.line((left, y, right, y), grid, width=2 if detail else 1)
        if detail:
            draw.text((left - 16, y), label, anchor="rm", font=font, fill=theme.muted)
    fine = 0 < span < 1
    label_width = font.getlength(_clock(end, fine)) + 24
    ticks = max(1, min(8, int((right - left) / label_width) - 1)) if detail else 1
    if span and span < ticks:
        ticks = max(1, int(span))
    labels_at = []
    for i in range(ticks + 1):
        tick_x = left + (right - left) * i / ticks
        draw.line((tick_x, top, tick_x, bottom), grid, width=2)
        if i < ticks and (not span or right - left < 2 * label_width):
            continue
        if background:
            labels_at.append(
                (tick_x / 2, (bottom + (14 if detail else 6)) / 2, i, ticks)
            )
            continue
        label = _clock(start + span * i / ticks, fine)
        anchor = "lt" if not i else "rt" if i == ticks else "mt"
        draw.text(
            (tick_x, bottom + (14 if detail else 6)),
            label,
            anchor=anchor,
            font=font,
            fill=theme.muted,
        )
    if series.per_process and series.unit == "%" and ymax > 100:
        y = bottom - 100 / ymax * (bottom - top)
        for dash in range(left, right, 16):
            draw.line((dash, y, min(dash + 9, right), y), theme.text, width=2)
        text = "100%"
        if right - left > 2 * font.getlength(text):
            draw.text(
                (left + 5, y - 4),
                text,
                anchor="lb",
                font=font,
                fill=theme.text,
                stroke_width=3,
                stroke_fill=base,
            )
    if background:
        image.info["ticks"] = labels_at
        return image
    points = [
        None
        if value is None
        else (
            left + (stamp - start) / span * (right - left) if span else right,
            bottom - min(1, max(0, value / ymax if ymax else 0)) * (bottom - top),
        )
        for stamp, value in zip(series.times, series.values, strict=True)
    ]
    # Never draw a line or fill across missing observations or recording boundaries.
    first = 0
    breaks = set(series.cuts)
    breaks.update(i for i, point in enumerate(points) if point is None)
    for limit in (*sorted(breaks), len(points)):
        segment = cast(list[tuple[float, float]], points[first:limit])
        first = limit + int(limit < len(points) and points[limit] is None)
        if not segment:
            continue
        if len(segment) == 1:
            x, y = segment[0]
            draw.ellipse((x - 3, y - 3, x + 3, y + 3), fill=ink)
            continue
        polygon = [(segment[0][0], bottom), *segment, (segment[-1][0], bottom)]
        if detail:
            area = ImageDraw.Draw(image, "RGBA")
            area.polygon(polygon, fill=ink + "29")
        else:
            draw.polygon(polygon, fill=mix(base, ink, 0.19))
        draw.line(segment, fill=ink, width=4 if detail else 3, joint="curve")
    if points[-1] is None:
        return image
    x, y = points[-1]
    radius = 7 if detail else 4
    draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=ink)
    return image


def _step_image(item: Item, diameter: int, theme: Theme) -> Image.Image:
    n = diameter * 2
    image = Image.new("RGB", (n, n), theme.window)
    draw = ImageDraw.Draw(image)
    ink = theme.link if item.enabled else theme.muted
    draw.ellipse(
        (1, 1, n - 2, n - 2),
        fill=mix(theme.window, ink, 0.16 if item.enabled else 0.04),
        outline=mix(theme.window, ink, 0.50 if item.enabled else 0.20),
        width=2,
    )
    c = diameter
    d = round(n * 0.09) * (1 if item.id == "step-back" else -1)
    draw.line(
        [(c + d, c - abs(d) * 2), (c - d, c), (c + d, c + abs(d) * 2)],
        fill=ink,
        width=max(3, n // 12),
        joint="curve",
    )
    return image


def put_chart(surface: Surface, item: Item, box: Box) -> None:
    x, y, w, h = box
    theme = surface.t
    detail = item.id == "detail-plot"
    series = item.value
    if item.kind == "chart":
        assert isinstance(series, Series)
        if not detail:
            y -= round(11 * surface.a.zoom)
            h += round(12 * surface.a.zoom)
        size = round(
            (24 if detail else 19) * surface.a.zoom * surface.a.font_scale / 10
        )
        from .qt_chart import put_plot

        put_plot(surface, item, (x, y, w, h), max(16, size), detail)
        return
    image = _step_image(item, w, theme)
    c = surface.controls.get(item.id)
    key = item.id
    from PySide6.QtCore import QSize, Qt
    from PySide6.QtGui import QIcon, QImage, QPixmap
    from PySide6.QtWidgets import QPushButton

    # Charts are native widgets above. Only the round step buttons use icons.
    if c is None:
        c = QPushButton(surface.body)
        c.clicked.connect(lambda: surface.invoke(key))
        c.setCursor(Qt.CursorShape.PointingHandCursor)
        c.show()
    assert isinstance(c, QPushButton)
    pixmap = QPixmap.fromImage(
        QImage(image.tobytes(), w * 2, h * 2, w * 6, QImage.Format.Format_RGB888)
    )
    pixmap.setDevicePixelRatio(2)
    icon = QIcon(pixmap)
    icon.addPixmap(pixmap, QIcon.Mode.Disabled)
    c.setEnabled(item.enabled)
    c.setIconSize(QSize(w, h))
    c.setIcon(icon)
    c.setStyleSheet(
        f"QPushButton {{padding:0;border:0;background:transparent;border-radius:{w // 2}px}}"
        f"QPushButton:hover,QPushButton:focus {{border:1px solid {theme.link}}}"
    )
    c.setGeometry(x, y, w, h)
    c.setAccessibleName(surface.accessible(item))
    c.setToolTip(surface.accessible(item))
    surface.controls[key] = c
