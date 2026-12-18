"""Paint a lifetime on the existing Pyrolyze slider, retaining native dragging."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, QPointF, QSignalBlocker, Qt
from PySide6.QtGui import QColor, QKeyEvent, QPainter, QPen
from PySide6.QtWidgets import QSlider, QStyle, QStyleOptionSlider

if TYPE_CHECKING:
    from gryth_pyrolyze.appearance import Theme

    from .availability import Track


class ObservationTrack(QObject):
    slider: QSlider | None = None
    track: Track | None = None
    theme: Theme

    def attach(self, widget: QSlider) -> None:
        self.slider = widget
        widget.installEventFilter(self)

    def detach(self, widget: QSlider) -> None:
        if self.slider is widget:
            widget.removeEventFilter(self)
            self.slider = None

    def present(self, track: Track | None, theme: Theme, position: int) -> None:
        self.track, self.theme = track, theme
        slider = self.slider
        if slider is not None and track is not None:
            # A drag into a gap may resolve to the same value as before.
            # There is then no changed declarative value to reset the thumb.
            if not slider.isSliderDown() and slider.value() != position:
                with QSignalBlocker(slider):
                    slider.setValue(position)
            slider.update()

    def eventFilter(self, target: QObject, event: QEvent) -> bool:
        if not isinstance(target, QSlider) or self.track is None:
            return False
        if event.type() == QEvent.Type.Paint:
            self.paint(target, self.track)
            return True
        if isinstance(event, QKeyEvent) and event.type() == QEvent.Type.KeyPress:
            direction = {
                Qt.Key.Key_Left: -1,
                Qt.Key.Key_Down: -1,
                Qt.Key.Key_Right: 1,
                Qt.Key.Key_Up: 1,
            }.get(Qt.Key(event.key()))
            if direction:
                index = self.track.nearest(
                    target.value() - target.minimum() + direction, direction
                )
                if index is not None:
                    target.setValue(target.minimum() + index)
                return True
        return False

    def paint(self, slider: QSlider, track: Track) -> None:
        option = QStyleOptionSlider()
        slider.initStyleOption(option)
        handle = slider.style().subControlRect(
            QStyle.ComplexControl.CC_Slider,
            option,
            QStyle.SubControl.SC_SliderHandle,
            slider,
        )
        radius = handle.width() / 2
        length = slider.width() - handle.width()
        count = slider.maximum() - slider.minimum()
        y = slider.height() / 2

        def point(i: int) -> QPointF:
            x = radius + QStyle.sliderPositionFromValue(
                0, count, i, length, option.upsideDown
            )
            return QPointF(x, y)

        theme = self.theme
        with QPainter(slider) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.fillRect(slider.rect(), QColor(theme.window))
            if count:
                painter.setPen(
                    QPen(
                        QColor(theme.muted),
                        max(1.5, radius * 0.26),
                        Qt.PenStyle.DashLine,
                    )
                )
                painter.drawLine(point(0), point(count))
            pen = QPen(QColor(theme.link), max(3.0, radius * 0.58))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            for start, end in track.runs:
                painter.drawLine(point(start), point(end))
                if start == end:
                    painter.drawPoint(point(start))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(
                QColor(theme.accent if slider.underMouse() else theme.link)
            )
            center = point(slider.sliderPosition() - slider.minimum())
            if slider.hasFocus():
                painter.setPen(QPen(QColor(theme.text), 1.5))
            painter.drawEllipse(center, radius - 1, radius - 1)
            # Show the exit tick even beside the thumb on a crowded track.
            painter.setPen(QPen(QColor(theme.warn), max(2.0, radius * 0.32)))
            for index in track.exits:
                x = point(index).x()
                painter.drawLine(QPointF(x, y - radius), QPointF(x, y + radius))
