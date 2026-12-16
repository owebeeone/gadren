"""Qt virtual table for a Gadren panel. No controls are allocated per row."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QColor, QFontMetrics
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QLabel,
    QScrollBar,
    QTableView,
)

from .appearance import button_style, label_style, mix
from .columns import SCROLL, TEXT

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from gryth import ToolLink
    from gryth_pyrolyze.appearance import Theme
    from pyrolyze.desktop import PanelItem as Item
    from PySide6.QtCore import QPersistentModelIndex
    from PySide6.QtGui import QKeyEvent, QWheelEvent
    from PySide6.QtWidgets import QWidget

    from ._types import Box
    from ._ui_types import Surface
    from .process_list import ProcessRows

BAR_WIDTH = 10


def scrollbar_style(theme: Theme) -> str:
    # Match Gyldan Admin's scrollbars with the current Gryth palette.
    return (
        f"QScrollBar:vertical {{background:transparent;width:{BAR_WIDTH}px;margin:0;border:none;}}"
        f"QScrollBar::handle:vertical {{background:{theme.border};border-radius:4px;min-height:24px;}}"
        f"QScrollBar::handle:vertical:hover {{background:{theme.faint};}}"
        "QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;width:0;}"
        "QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {background:transparent;}"
    )


class Rows(QAbstractTableModel):
    snapshot: ProcessRows | None = None
    inks: tuple[QColor, ...] = ()

    def rowCount(
        self, parent: QModelIndex | QPersistentModelIndex | None = None
    ) -> int:
        return (
            0
            if (parent is not None and parent.isValid()) or self.snapshot is None
            else len(self.snapshot.rows)
        )

    def columnCount(
        self, parent: QModelIndex | QPersistentModelIndex | None = None
    ) -> int:
        return (
            0
            if (parent is not None and parent.isValid())
            else len(self.snapshot.fields)
            if self.snapshot
            else 4
        )

    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if not index.isValid() or self.snapshot is None:
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return self.snapshot.text(index.row(), index.column())
        if role == Qt.ItemDataRole.ForegroundRole:
            return self.inks[index.column()]
        if role == Qt.ItemDataRole.ToolTipRole:
            return self.snapshot.text(index.row(), index.column())
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return Qt.AlignmentFlag.AlignVCenter | (
                Qt.AlignmentFlag.AlignLeft
                if self.snapshot.fields[index.column()] in TEXT
                else Qt.AlignmentFlag.AlignRight
            )
        return None

    def update_rows(self, snapshot: ProcessRows | None) -> None:
        if (len(snapshot.fields) if snapshot else 4) != self.columnCount():
            self.beginResetModel()
            self.snapshot = snapshot
            self.endResetModel()
            return
        old = self.rowCount()
        new = len(snapshot.rows) if snapshot else 0
        if new > old:
            self.beginInsertRows(QModelIndex(), old, new - 1)
        elif old > new:
            self.beginRemoveRows(QModelIndex(), new, old - 1)
        self.snapshot = snapshot
        if new > old:
            self.endInsertRows()
        elif old > new:
            self.endRemoveRows()
        if min(old, new):
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(min(old, new) - 1, self.columnCount() - 1),
                [],
            )


class ProcessTable(QTableView):
    def __init__(
        self,
        parent: QWidget,
        open_link: Callable[[ToolLink], None],
        scroll_fields: Callable[[int], None],
    ) -> None:
        super().__init__(parent)
        self.open_link = open_link
        self.setAccessibleName("Processes")
        self._rows = Rows(self)
        self.setModel(self._rows)
        self.setShowGrid(False)
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.verticalHeader().hide()
        self.horizontalHeader().hide()
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.horizontalHeader().setMinimumSectionSize(1)
        self.hbar = QScrollBar(Qt.Orientation.Horizontal, parent)
        self.hbar.setAccessibleName("Process metric columns")
        self.hbar.valueChanged.connect(scroll_fields)
        self._style: tuple[object, ...] | None = None
        self._pressed: tuple[int, ToolLink] | None = None
        self.pressed.connect(self._remember)
        self.clicked.connect(self._inspect)

    @staticmethod
    def decorate(surface: Surface, item: Item, box: Box, size: int) -> None:
        control = surface.controls[item.id]
        theme = surface.t
        if item.kind in ("button", "primary", "card"):
            colors = button_style(theme, item)
            align = (
                "right"
                if item.row == "sort" and item.id[5:] not in TEXT
                else "left"
                if item.kind == "card"
                else "center"
            )
            inset = 7
            if (
                item.row == "sort"
                and item.id[5:]
                == cast("ProcessRows", surface.items["results"].value).fields[-1]
            ):
                inset += BAR_WIDTH
                surface.scroll.verticalScrollBar().setStyleSheet(scrollbar_style(theme))
            control.setStyleSheet(
                f"QPushButton {{color:{colors.ink};background:{colors.fill};"
                f"border:1px solid {colors.edge};border-radius:5px;font-size:{size}px;"
                f"font-weight:600;text-align:{align};padding:0 {inset}px 0 7px;}}"
                f"QPushButton:hover {{background:{colors.hover};border-color:{theme.link};}}"
                f"QPushButton:focus {{border:2px solid {theme.accent};}}"
                f"QPushButton:pressed {{background:{colors.pressed};}}"
                f"QPushButton:disabled {{background:{theme.panel};color:{theme.muted};border-color:{theme.border};}}"
            )
        elif item.kind == "input":
            control.setStyleSheet(
                f"QLineEdit {{background:{theme.window};color:{theme.text};placeholder-text-color:{theme.muted};"
                f"font-size:{size}px;padding:2px 8px;border:1px solid {theme.border};border-radius:5px;}}"
                f"QLineEdit:focus {{border-color:{theme.link};}}"
            )
        else:
            ink, pixels, weight = label_style(theme, item, size)
            control.setStyleSheet(
                f"QLabel {{color:{ink};font-size:{pixels}px;font-weight:{weight};"
                "background:transparent;padding:0 3px;}"
            )
            if item.id == "results":
                assert isinstance(control, QLabel)
                control.setAlignment(
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight
                )
            if item.row == "time":
                assert isinstance(control, QLabel)
                text = item.label
                metrics = QFontMetrics(control.font())
                if item.id == "stamp" and metrics.horizontalAdvance(text) > box[2] - 6:
                    text = text.split()[-1]
                control.setToolTip(item.label)
                control.setText(
                    metrics.elidedText(
                        text, Qt.TextElideMode.ElideRight, max(1, box[2] - 6)
                    )
                )

    @property
    def data(self) -> ProcessRows | None:
        return self._rows.snapshot

    def _remember(self, index: QModelIndex) -> None:
        if self.data is None:
            return
        self._pressed = (index.row(), self.data.link(index.row()))

    def _inspect(self, index: QModelIndex) -> None:
        # A live sort can move rows between press and release.
        if self._pressed and index.row() == self._pressed[0]:
            self.open_link(self._pressed[1])
        self._pressed = None

    def open_row(self, index: int) -> None:
        if self.data is not None:
            self.open_link(self.data.link(index))

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta()
        if delta.x() or event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            motion = delta.x() or delta.y()
            if motion:
                self.hbar.setValue(self.hbar.value() + (1 if motion < 0 else -1))
                event.accept()
                return
        super().wheelEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if (
            event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space)
            and self.currentIndex().isValid()
        ):
            if not event.isAutoRepeat():
                self.open_row(self.currentIndex().row())
            return
        super().keyPressEvent(event)

    def clear_rows(self) -> None:
        self.hide()
        self.hbar.hide()
        self._pressed = None
        self._rows.update_rows(None)

    def display(
        self,
        data: ProcessRows,
        columns: Sequence[Box],
        top: int,
        height: int,
        font: int,
        theme: Theme,
    ) -> None:
        bar = self.verticalScrollBar()
        previous = self.data
        reset = previous is None or previous.order != data.order
        offset = bar.value()
        bottom = offset > 0 and offset == bar.maximum()
        first = columns[0]
        last = columns[-1]
        width = last[0] + last[2] - first[0]
        count = len(data.fields) - 2
        self.hbar.blockSignals(True)
        self.hbar.setRange(0, len(SCROLL) - count)
        self.hbar.setPageStep(count)
        self.hbar.setValue(data.start)
        self.hbar.blockSignals(False)
        self.hbar.setVisible(count < len(SCROLL))
        if count < len(SCROLL):
            height -= BAR_WIDTH
            self.hbar.setGeometry(first[0], top + height, width - BAR_WIDTH, BAR_WIDTH)
        self.setGeometry(first[0], top, width, height)
        style = (columns, top, height, font, theme, data.fields)
        if (
            previous is None
            or previous.view is not data.view
            or reset
            or previous.fields != data.fields
        ):
            self._rows.update_rows(data)
        if self._style != style:
            self._style = style
            self._rows.inks = tuple(
                QColor(
                    theme.muted
                    if field == "pid"
                    else theme.text
                    if field in TEXT
                    else theme.number
                )
                for field in data.fields
            )
            stripe = mix(theme.window, theme.panel, 0.47)
            selected = mix(theme.window, theme.link, 0.20)
            bar.setStyleSheet(scrollbar_style(theme))
            self.hbar.setStyleSheet(
                scrollbar_style(theme)
                .replace("vertical", "horizontal")
                .replace("width:10px", "height:10px")
                .replace("min-height:24px", "min-width:24px")
            )
            self.setStyleSheet(
                f"QTableView {{border:none;background:{theme.window};color:{theme.text};"
                f"alternate-background-color:{stripe};font-size:{font}px;"
                f"selection-color:{theme.text};selection-background-color:{selected};}}"
                "QTableView::item {padding: 0 5px;}"
                f"QTableView::item:hover {{background:{mix(theme.window, theme.link, 0.10)};}}"
            )
            self.verticalHeader().setDefaultSectionSize(first[3])
            gap = columns[1][0] - first[0] - first[2]
            for i, box in enumerate(columns):
                self.setColumnWidth(
                    i,
                    box[2]
                    + (
                        0
                        if not i
                        else -BAR_WIDTH
                        if i == len(columns) - 1
                        else 2 * gap
                        if i == 1
                        else gap
                    ),
                )
        self.show()
        self.updateGeometries()
        if reset:
            self.clearSelection()
        bar.setValue(0 if reset else bar.maximum() if bottom else offset)
