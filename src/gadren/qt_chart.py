"""Keep the system chart grid in Qt and paint only the variable data over it."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QPushButton, QWidget

from .chart import Series, _clock, plot
from .chart_hover import Hover
from .core_chart import CoreAreas, core_plot
from .metric_chart import MetricAreas, colour, draw_metrics

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from typing import Any

    from gryth_pyrolyze.appearance import Theme
    from pyrolyze.desktop import PanelItem as Item
    from PySide6.QtGui import QPaintEvent

    from ._types import Box
    from ._ui_types import Surface
    from .chart import PlotArea


def _trace(
    painter: QPainter,
    area: PlotArea,
    values: Iterable[float | None],
    fractions: Sequence[float],
    cuts: set[int],
    ink: QColor,
    width: float,
    radius: float,
    *,
    limit: float | None = None,
) -> None:
    left, bottom = area.left, area.bottom
    dx = area.right - left
    dy = (bottom - area.top) / (limit or area.series.maximum or 1)
    tint = QColor(ink)
    tint.setAlpha(42)
    pen = QPen(ink)
    # Qt's single-pixel raster path is fast with smoothing. At double
    # density use full-width strokes without a second smoothing pass.
    low_density = painter.device().devicePixelRatioF() < 2
    pen.setWidthF(1 if low_density else width)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, low_density)
    painter.setPen(pen)
    path = QPainterPath()

    def flush() -> None:
        if path.elementCount() > 1:
            painter.drawPath(path)
            if limit is None:
                path.lineTo(path.currentPosition().x(), bottom)
                path.lineTo(path.elementAt(0).x, bottom)
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
                painter.fillPath(path, tint)
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, low_density)
        elif path.elementCount():
            painter.drawPoint(path.currentPosition())
        path.clear()

    for i, value in enumerate(values):
        if i in cuts or value is None:
            flush()
        if value is not None:
            x, y = left + fractions[i] * dx, bottom - value * dy
            if path.elementCount():
                path.lineTo(x, y)
            else:
                path.moveTo(x, y)
    last = path.currentPosition() if path.elementCount() else None
    flush()
    if last is not None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ink)
        painter.drawEllipse(last, radius, radius)
        painter.setBrush(Qt.BrushStyle.NoBrush)


class _Plot:
    hover_filter: Hover
    layout_key: tuple[Any, ...] | None = None

    def present(
        self, series: Series, w: int, h: int, theme: Theme, size: int, detail: bool
    ) -> None:
        start, end = series.times[0], series.times[-1]
        span = end - start
        count = max(map(len, series.cores), default=0)
        # The grid changes only when its geometry, labels or styling changes.
        axes = tuple((k, line.unit, line.maximum) for k, line in series.lines)
        key = (
            w,
            h,
            theme,
            size,
            detail,
            count,
            series.maximum,
            series.unit,
            series.progress if axes else series.progress is not None,
            0 < span < 1,
            min(8, int(span)),
            axes,
        )
        if key != self.layout_key:
            if axes:
                image = draw_metrics(series, w, h, theme, size, background=True)
            elif count:
                image = core_plot(series, w, h, theme, size, background=True)
            else:
                image = plot(series, w, h, theme, size, detail, background=True)
            grid = QImage(
                image.tobytes(), w * 2, h * 2, w * 6, QImage.Format.Format_RGB888
            )
            self.grid = QPixmap.fromImage(grid)
            self.grid.setDevicePixelRatio(2)
            self.ticks = image.info["ticks"]
            self.limits = image.info.get("limits")
            self.label_size = image.info.get("label_size", size)
            self.tile_font = image.info.get("tile_font")
            self.area = image.info["plot_area"]
            self.layout_key = key
        elif axes:
            lines = dict(series.lines)
            panes = tuple(
                (replace(a, series=series), tuple((k, lines[k]) for k, _ in group))
                for a, group in self.area.areas
            )
            self.area = MetricAreas(panes, series.lines)
        elif count:
            self.area = CoreAreas(
                replace(self.area.total, series=series),
                tuple(replace(a, series=series) for a in self.area.tiles),
            )
        else:
            self.area = replace(self.area, series=series)
        self.series = series
        assert isinstance(self, QWidget)
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        if self.layout_key is None:
            return
        assert isinstance(self, QWidget)
        with QPainter(self) as painter:
            painter.drawPixmap(0, 0, self.grid)
            self._paint_values(painter)

    def _paint_values(self, painter: QPainter) -> None:
        assert self.layout_key is not None
        _, _, theme, size, detail, count, *_ = self.layout_key
        series = self.series
        area = self.area.total if count else self.area
        ink = QColor(theme.link if series.unit == "%" else theme.ok)
        if series.progress is not None and not series.lines:
            done, total = series.progress
            if total:
                painter.fillRect(
                    round(area.left),
                    1,
                    round((area.right - area.left) * done / total),
                    5,
                    ink,
                )
            else:
                for x in range(round(area.left), round(area.right), 16):
                    painter.fillRect(x, 1, min(8, round(area.right) - x), 5, ink)
        start, end = series.times[0], series.times[-1]
        span = end - start
        font = painter.font()
        font.setPixelSize(round(self.label_size / 2))
        painter.setFont(font)
        painter.setPen(QColor(theme.muted))
        for x, y, i, n in self.ticks:
            label = _clock(start + span * i / n, 0 < span < 1)
            offset = painter.fontMetrics().horizontalAdvance(label) * (
                0 if not i else 1 if i == n else 0.5
            )
            painter.drawText(
                QPointF(max(0, x - offset), y + self.label_size * 0.43), label
            )
        fractions = tuple(
            (stamp - start) / span if span else 1 for stamp in series.times
        )
        cuts = set(series.cuts)
        if series.lines:
            assert self.limits is not None
            for region, lines in area.areas:
                for key, line in lines:
                    _trace(
                        painter,
                        region,
                        line.values,
                        fractions,
                        set(line.cuts),
                        QColor(colour(theme, key)),
                        2,
                        2,
                        limit=self.limits[line.unit],
                    )
            return
        _trace(
            painter,
            area,
            series.values,
            fractions,
            cuts,
            ink,
            2 if detail else 1.5,
            3.5 if detail else 2,
        )
        if not count:
            return
        assert self.tile_font is not None
        font.setPixelSize(round(self.tile_font / 2))
        painter.setFont(font)
        latest = series.cores[-1]
        for core, tile in enumerate(self.area.tiles):
            label = series.label(latest[core]) if core < len(latest) else "—"
            painter.setPen(ink)
            painter.drawText(
                QPointF(
                    tile.right - painter.fontMetrics().horizontalAdvance(label),
                    tile.top - size / 2 + font.pixelSize() * 0.35,
                ),
                label,
            )
            values = (row[core] if core < len(row) else None for row in series.cores)
            _trace(painter, tile, values, fractions, cuts, ink, 1.5, 2)


class PlotWidget(_Plot, QWidget):
    pass


class PlotButton(_Plot, QPushButton):
    pass


def put_plot(surface: Surface, item: Item, box: Box, size: int, detail: bool) -> None:
    key = item.id
    control = surface.controls.get(key)
    assert isinstance(item.value, Series)
    interactive = detail or item.value.per_process
    if control is None:
        if interactive:
            control = PlotWidget(surface.body)
        else:
            control = PlotButton(surface.body)
            control.clicked.connect(lambda: surface.invoke(key))
        control.hover_filter = Hover(control)
        surface.controls[key] = control
        control.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        control.show()
    assert isinstance(control, (PlotWidget, PlotButton))
    control.setGeometry(*box)
    control.setAccessibleName(surface.accessible(item))
    control.setEnabled(item.enabled)
    control.present(item.value, *box[2:], surface.t, size, detail)
    tip = max(15, round(17 * surface.a.zoom * surface.a.font_scale / 10))
    pick = (
        (lambda point: surface.invoke(key, point))
        if interactive and item.action
        else None
    )
    control.hover_filter.present(control.area, surface.t, tip, pick)
