"""Native metric selection anchored to the panel's Metrics control."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from pyrolyze.desktop import PanelItem as Item
    from PySide6.QtGui import QAction, QKeyEvent, QMouseEvent

    from ._ui_types import Surface


def choose_metrics(surface: Surface, item: Item) -> None:
    button = surface.controls[item.id]
    selected, options = cast(
        tuple[tuple[str, ...], tuple[tuple[str, str], ...]], item.value
    )
    toggle = item.action
    assert toggle is not None
    theme = surface.t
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
    actions: dict[str, QAction] = {}

    def changed(key: str) -> None:
        toggle(key)
        update()

    def update() -> None:
        count = sum(a.isChecked() for a in actions.values())
        for a in actions.values():
            a.setEnabled(not a.isChecked() or count > 1)

    for key, label in options:
        a = menu.addAction(label)
        actions[key] = a
        a.setCheckable(True)
        a.setChecked(key in selected)
        a.triggered.connect(lambda checked, key=key: changed(key))
    update()
    try:
        menu.exec(button.mapToGlobal(button.rect().bottomLeft()))
    finally:
        menu.deleteLater()
