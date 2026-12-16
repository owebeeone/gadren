"""Native metric selection anchored to the panel's Metrics control."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from gryth_pyrolyze.appearance import Theme
    from PySide6.QtGui import QKeyEvent, QMouseEvent
    from PySide6.QtWidgets import QWidget


def choose_metrics(button: QWidget, theme: Theme) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMenu

    class Checks(QMenu):
        # Keep the popup open while selecting multiple lines.
        def mouseReleaseEvent(self, event: QMouseEvent) -> None:
            action = self.actionAt(event.position().toPoint())
            if action and event.button() == Qt.MouseButton.LeftButton:
                if action.isEnabled():
                    action.trigger()
                return
            super().mouseReleaseEvent(event)

        def keyPressEvent(self, event: QKeyEvent) -> None:
            action = self.activeAction()
            if action and event.key() == Qt.Key.Key_Space:
                if action.isEnabled():
                    action.trigger()
                return
            super().keyPressEvent(event)

    menu = Checks(button)
    menu.setStyleSheet(
        f"QMenu {{background:{theme.window};color:{theme.text};padding:5px;border:1px solid {theme.border};}}"
        "QMenu::item {padding:6px 26px;}"
        f"QMenu::item:selected {{background:{theme.selection or theme.panel};color:{theme.link};}}"
        f"QMenu::item:disabled {{color:{theme.muted};}}"
    )
    menu.addActions(button.actions())
    menu.aboutToHide.connect(menu.deleteLater)
    menu.popup(button.mapToGlobal(button.rect().bottomLeft()))
