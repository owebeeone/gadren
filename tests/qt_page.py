"""Drive mounted Gadren controls through Qt, including native chart and table leaves."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLineEdit, QPushButton, QWidget

from gadren.actions import page_widget
from gadren.qt_table import ProcessTable

if TYPE_CHECKING:
    from gryth_pyrolyze.binding import Binding


class Page:
    def __init__(self, tab: Binding) -> None:
        self.tab = tab

    @property
    def widget(self) -> QWidget:
        root = page_widget(self.tab)
        assert root is not None, self.tab.desk.errors
        return root

    def has(self, key: str) -> bool:
        root = page_widget(self.tab)
        return bool(root and root.findChild(QWidget, key))

    def control(self, key: str) -> Any:
        control = self.widget.findChild(QWidget, key)
        assert control is not None, (key, self.tab.desk.errors)
        return control

    @property
    def table(self) -> Any:
        table = self.widget.findChild(ProcessTable)
        assert table is not None, self.tab.desk.errors
        return table

    def click(self, key: str) -> None:
        button = self.control(key)
        assert isinstance(button, QPushButton) and button.isEnabled()
        button.click()

    def type_text(self, key: str, text: str) -> None:
        field = self.control(key)
        assert isinstance(field, QLineEdit)
        field.setFocus()
        field.selectAll()
        QTest.keyClicks(field, text)
        assert field.text() == text

    def sort(self, field: str) -> None:
        table = self.table
        header = table.horizontalHeader()
        section = table.data.fields.index(field)
        x = header.sectionViewportPosition(section) + header.sectionSize(section) // 2
        QTest.mouseClick(
            header.viewport(),
            Qt.MouseButton.LeftButton,
            pos=QPoint(x, header.height() // 2),
        )
