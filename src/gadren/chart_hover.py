"""Read values from the displayed chart, without querying or moving the slider."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QLabel, QWidget

if TYPE_CHECKING:
    from gryth_pyrolyze.appearance import Theme
    from PySide6.QtCore import QPoint

    from ._types import HoverArea, Pick, Point


class Hover(QObject):
    point: QPoint | None = None
    pressed: Point | None = None
    guide: QLabel
    tip: QLabel
    area: HoverArea
    pick: Pick | None

    def eventFilter(self, target: QObject, event: QEvent) -> bool:
        if (
            isinstance(event, QMouseEvent)
            and self.pick
            and event.type() == QEvent.Type.MouseButtonPress
            and event.button() == Qt.MouseButton.LeftButton
        ):
            self.pressed = self.area.target(event.position().x(), event.position().y())
            return True
        if (
            isinstance(event, QMouseEvent)
            and self.pick
            and event.type() == QEvent.Type.MouseButtonRelease
            and event.button() == Qt.MouseButton.LeftButton
        ):
            point, self.pressed = self.pressed, None
            if isinstance(target, QWidget) and target.rect().contains(
                event.position().toPoint()
            ):
                self.pick(point)
            return True
        if isinstance(event, QMouseEvent) and event.type() == QEvent.Type.MouseMove:
            self.point = event.position().toPoint()
            self.update()
        elif event.type() in (QEvent.Type.Leave, QEvent.Type.Hide):
            self.pressed = self.point = None
            self.tip.hide()
            self.guide.hide()
        return False

    def update(self) -> None:
        if self.point is None:
            return
        parent = self.parent()
        assert isinstance(parent, QWidget)
        x, y = self.point.x(), self.point.y()
        guide = self.area.cursor(x, y) if hasattr(self.area, "cursor") else None
        if guide is None:
            self.guide.hide()
        else:
            self.guide.setGeometry(guide, 0, 1, parent.height())
            self.guide.show()
        text = self.area.hover(x, y)
        if not text:
            self.tip.hide()
            return
        self.tip.setText(text)
        self.tip.adjustSize()
        if self.tip.width() > parent.width():
            self.tip.setText(text.replace("  ·  ", "\n"))
            self.tip.adjustSize()
        left = min(x + 12, parent.width() - self.tip.width())
        top = y - self.tip.height() - 10 if y > self.tip.height() + 12 else y + 10
        self.tip.move(
            max(0, left), max(0, min(top, parent.height() - self.tip.height()))
        )
        self.tip.show()
        self.tip.raise_()

    def __init__(self, control: QWidget) -> None:
        super().__init__(control)
        self.guide = QLabel(control)
        self.guide.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.guide.hide()
        self.tip = QLabel(control)
        self.tip.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.tip.hide()
        control.setMouseTracking(True)
        control.installEventFilter(self)

    def present(
        self, area: HoverArea, theme: Theme, size: int, pick: Pick | None
    ) -> None:
        control = self.parent()
        assert isinstance(control, QWidget)
        guide_style = f"background:{theme.muted};"
        if self.guide.styleSheet() != guide_style:
            self.guide.setStyleSheet(guide_style)
        self.area = area
        self.pick = pick
        control.setCursor(
            Qt.CursorShape.CrossCursor if pick else Qt.CursorShape.PointingHandCursor
        )
        style = (
            f"QLabel {{ background: {theme.panel}; color: {theme.text}; border: 1px solid {theme.border};"
            f" border-radius: 5px; padding: 4px; font-size: {size}px; }}"
        )
        if self.tip.styleSheet() != style:
            self.tip.setStyleSheet(style)
        self.update()
