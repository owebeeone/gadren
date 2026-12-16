"""Process confirmation dialogs. Only an explicit action button approves."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PySide6.QtWidgets import QWidget

    from .model import Row


def confirm_exit(parent: QWidget, row: Row, force: bool) -> bool:
    # A process name is untrusted text. Keep it on one line and out of markup.
    name = "".join(c if c.isprintable() else "�" for c in row.name) or "Unnamed process"
    action = "Force terminate" if force else "Request exit"
    question = (
        f"Force terminate “{name}” (PID {row.pid})?"
        if force
        else f"Ask “{name}” (PID {row.pid}) to exit?"
    )
    detail = (
        "The process will stop immediately. Unsaved work may be lost."
        if force
        else "The process can finish its work or decline the request."
    )
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMessageBox

    box = QMessageBox(parent)
    try:
        box.setWindowTitle(action)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(question)
        box.setInformativeText(detail)
        box.setIcon(QMessageBox.Icon.Warning if force else QMessageBox.Icon.Question)
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        role = (
            QMessageBox.ButtonRole.DestructiveRole
            if force
            else QMessageBox.ButtonRole.AcceptRole
        )
        approve = box.addButton(action, role)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        return box.clickedButton() is approve
    finally:
        box.deleteLater()
