# fmt: off
#@pyrolyze
# fmt: on
"""Shared declarative controls for the inspector, machine editor and list."""
from __future__ import annotations

from itertools import groupby
from typing import TYPE_CHECKING, cast

from pyrolyze.api import keyed, pyrolyze, use_effect, use_memo
from pyrolyze.motion import Motion
from pyrolyze_qt6.generated_library import PySide6UiLibrary as Q
from PySide6.QtCore import QMargins, Qt
from PySide6.QtWidgets import QSizePolicy, QVBoxLayout, QWidget

from .appearance import button_style, label_style
from .canvas import GraphCanvas
from .graph_panel import TimeRangeSelector, selector_style
from .qt_table import ProcessTable

if TYPE_CHECKING:
    from gryth_pyrolyze.appearance import Appearance
    from pyrolyze.desktop import PanelItem as Item

    from .actions import Page
    from .process_list import ProcessRows


class TableBinding:
    table: ProcessTable | None = None
    data: tuple[ProcessRows, Appearance] | None = None

    def __init__(self, owner: Page) -> None:
        self.owner = owner

    def attach(self, widget: QWidget) -> None:
        self.table = ProcessTable(widget, self.owner.inspect, self.owner.sort)
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.table)
        layout.addWidget(self.table.hbar)
        if self.data:
            self.table.present(*self.data)

    def detach(self, widget: QWidget) -> None:
        if self.table and self.table.parentWidget() is widget:
            self.table = None

    def update(self, rows: ProcessRows, a: Appearance) -> None:
        self.data = rows, a
        if self.table:
            self.table.present(rows, a)


@pyrolyze
def Table(owner: Page, rows: ProcessRows, a: Appearance) -> None:
    # Preserve the physical table/scroll host; rows are supplied reactively.
    binding = use_memo(lambda: TableBinding(owner), deps=(owner,))
    use_effect(lambda: binding.update(rows, a), deps=(binding, rows, a))
    Q.CQWidget(
        objectName="process-table",
        minimumHeight=round(120 * a.zoom),
        sizePolicy=QSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        ),
        on_mount=binding.attach,
        on_unmount=binding.detach,
    )


@pyrolyze
def ActionButton(owner: Page, item: Item, a: Appearance, font: int) -> None:
    t = a.palette
    c = button_style(t, item)
    style = (
        f"QPushButton {{color:{c.ink};background:{c.fill};border:1px solid {c.edge};"
        f"border-radius:5px;font-size:{font}px;font-weight:600;padding:5px;}}"
        f"QPushButton:hover {{background:{c.hover};border-color:{t.link};}}"
        f"QPushButton:focus {{border:2px solid {t.accent};}}"
        f"QPushButton:pressed {{background:{c.pressed};}}"
        f"QPushButton:disabled {{background:{t.panel};color:{t.muted};border-color:{t.border};}}"
    )
    Q.CQPushButton(
        item.label,
        objectName=item.id,
        accessibleName=item.label,
        toolTip=item.label,
        enabled=item.enabled,
        minimumWidth=1,
        styleSheet=style,
        on_clicked=lambda *_: owner.invoke(item),
    )


@pyrolyze
def FormControl(owner: Page, item: Item, a: Appearance) -> None:
    font = max(9, round(1.3 * a.zoom * a.font_scale))
    t = a.palette
    if item.kind == "input":
        Q.CQLineEdit(
            "",
            text=str(item.value),
            placeholderText=item.label,
            objectName=item.id,
            enabled=item.enabled,
            accessibleName=item.label,
            minimumWidth=1,
            styleSheet=(
                f"QLineEdit {{background:{t.window};color:{t.text};placeholder-text-color:{t.muted};"
                f"font-size:{font}px;padding:5px 8px;border:1px solid {t.border};border-radius:5px;}}"
                f"QLineEdit:focus {{border-color:{t.link};}}"
            ),
            on_textEdited=lambda value: owner.invoke(item, value),
        )
    elif item.kind in ("button", "primary"):
        ActionButton(owner, item, a, font)
    elif item.kind == "machine-picker":
        labels, current = cast(tuple[tuple[str, ...], int], item.value)
        Q.CQComboBox(
            items=labels,
            currentIndex=current,
            objectName=item.id,
            accessibleName=item.label,
            styleSheet=selector_style(a),
            minimumWidth=1,
            on_activated=lambda index: owner.invoke(item, index),
        )
    elif item.kind == "time-range":
        TimeRangeSelector(owner, selector_style(a))
    elif item.kind == "chart":
        GraphCanvas(owner, item.value, a, item.label, item)
    else:
        ink, size, weight = label_style(t, item, font)
        align = (
            Qt.AlignmentFlag.AlignRight
            if item.id == "results"
            else Qt.AlignmentFlag.AlignLeft
        )
        Q.CQLabel(
            item.label,
            objectName=item.id,
            minimumWidth=1,
            alignment=align | Qt.AlignmentFlag.AlignVCenter,
            textFormat=Qt.TextFormat.PlainText,
            textInteractionFlags=(
                Qt.TextInteractionFlag.TextSelectableByMouse
                | Qt.TextInteractionFlag.TextSelectableByKeyboard
                if item.kind == "selectable"
                else Qt.TextInteractionFlag.LinksAccessibleByMouse
            ),
            wordWrap=not item.row,
            accessibleName=item.label,
            styleSheet=f"color:{ink};font-size:{size}px;font-weight:{weight};",
        )


def group_rows(items: list[Item]) -> list[tuple[str, list[Item]]]:
    return [
        (key, list(row)) for key, row in groupby(items, key=lambda it: it.row or it.id)
    ]


@pyrolyze
def FormRows(owner: Page, items: list[Item], a: Appearance) -> None:
    rows = group_rows(items)
    for row in keyed(rows, key=lambda pair: pair[0]):  # type: ignore[attr-defined]
        with Q.CQHBoxLayout(
            motion=Motion.OFF, contentsMargins=QMargins(), spacing=round(8 * a.zoom)
        ):  # type: ignore[attr-defined]
            for item in keyed(row[1], key=lambda it: it.id):  # type: ignore[attr-defined]
                FormControl(owner, item, a)
