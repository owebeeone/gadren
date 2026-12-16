"""Qt virtual table for a Gadren panel. No controls are allocated per row."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QScrollBar,
    QTableView,
)

from .appearance import mix
from .columns import COLUMNS, SCROLL, TEXT, sizes, window

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from gryth import ToolLink
    from gryth_pyrolyze.appearance import Appearance, Theme
    from PySide6.QtCore import QPersistentModelIndex
    from PySide6.QtGui import QKeyEvent, QResizeEvent, QWheelEvent
    from PySide6.QtWidgets import QWidget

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

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if (
            orientation != Qt.Orientation.Horizontal
            or not self.snapshot
            or section >= self.columnCount()
        ):
            return None
        key = self.snapshot.fields[section]
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return Qt.AlignmentFlag.AlignVCenter | (
                Qt.AlignmentFlag.AlignLeft
                if key in TEXT
                else Qt.AlignmentFlag.AlignRight
            )
        if role == Qt.ItemDataRole.DisplayRole:
            _, sort, reverse = self.snapshot.order
            return COLUMNS[key] + ((" ↓" if reverse else " ↑") if key == sort else "")
        return None

    def update_rows(self, snapshot: ProcessRows | None) -> None:
        if (len(snapshot.fields) if snapshot else 4) != self.columnCount():
            self.beginResetModel()
            self.snapshot = snapshot
            self.endResetModel()
            return
        headers = (
            not snapshot
            or not self.snapshot
            or snapshot.fields != self.snapshot.fields
            or snapshot.order[1:] != self.snapshot.order[1:]
        )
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
        if headers:
            self.headerDataChanged.emit(
                Qt.Orientation.Horizontal, 0, self.columnCount() - 1
            )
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
        sort_by: Callable[[str], None],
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
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.horizontalHeader().setMinimumSectionSize(1)
        self.hbar = QScrollBar(Qt.Orientation.Horizontal, parent)
        self.hbar.setAccessibleName("Process metric columns")
        self.hbar.valueChanged.connect(self.scroll_fields)
        self._style: tuple[object, ...] | None = None
        self._pressed: tuple[int, ToolLink] | None = None
        self.pressed.connect(self._remember)
        self.clicked.connect(self._inspect)

        header = self.horizontalHeader()
        header.setSectionsClickable(True)
        header.setHighlightSections(False)
        header.sectionClicked.connect(self._sort)
        self.setObjectName("results")
        self.sort_by = sort_by
        self.source: ProcessRows | None = None
        self.appearance: Appearance | None = None
        self.offset = 0

    def _sort(self, index: int) -> None:
        if self.data:
            self.sort_by(self.data.fields[index])

    def scroll_fields(self, start: int) -> None:
        self.offset = start
        self.layout_columns()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.layout_columns()

    def present(self, rows: ProcessRows, a: Appearance) -> None:
        self.source = rows
        self.appearance = a
        self.layout_columns()

    def layout_columns(self) -> None:
        a = self.appearance
        if not self.source or not a or self.width() < 64:
            return
        zoom = a.zoom
        gap = max(3, round(8 * zoom))
        width = self.width() + 2 * round(14 * zoom)
        self.offset, fields = window(width, zoom, a.font_scale, self.offset)
        rows = replace(self.source, fields=fields, start=self.offset)
        available = self.width() - 3 * gap
        font = min(
            max(9, round(1.32 * zoom * a.font_scale)),
            max(9, round((available - 18) / 26)),
        )
        widths = sizes(fields, available, font, gap)
        widths = [w + (gap if i else 0) for i, w in enumerate(widths)]
        widths[-1] -= BAR_WIDTH
        self.display(rows, widths, font, a.palette)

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

    def display(
        self,
        data: ProcessRows,
        columns: Sequence[int],
        font: int,
        theme: Theme,
    ) -> None:
        bar = self.verticalScrollBar()
        previous = self.data
        reset = previous is None or previous.order != data.order
        offset = bar.value()
        bottom = offset > 0 and offset == bar.maximum()
        count = len(data.fields) - 2
        self.hbar.blockSignals(True)
        self.hbar.setRange(0, len(SCROLL) - count)
        self.hbar.setPageStep(count)
        self.hbar.setValue(data.start)
        self.hbar.blockSignals(False)
        self.hbar.setVisible(count < len(SCROLL))
        style = (columns, font, theme, data.fields)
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
                f"QHeaderView::section {{background:{mix(theme.window, theme.link, 0.15)};color:{theme.link};"
                f"font-size:{font}px;font-weight:600;padding:0 5px;border:1px solid {theme.window};}}"
                f"QHeaderView::section:hover {{background:{selected};}}"
                "QTableView::item {padding: 0 5px;}"
                f"QTableView::item:hover {{background:{mix(theme.window, theme.link, 0.10)};}}"
            )
            self.verticalHeader().setDefaultSectionSize(round(font * 2.3))
            self.horizontalHeader().setFixedHeight(round(font * 2.45))
            for i, width in enumerate(columns):
                self.setColumnWidth(i, max(1, width))
        self.updateGeometries()
        if reset:
            self.clearSelection()
        bar.setValue(0 if reset else bar.maximum() if bottom else offset)
