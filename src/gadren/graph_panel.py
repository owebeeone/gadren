# fmt: off
#@pyrolyze
# fmt: on
"""Declarative system, core and process graphs."""
from __future__ import annotations

from typing import TYPE_CHECKING

from grip_pyrolyze import use_grip
from pyrolyze.api import keyed, pyrolyze
from pyrolyze.motion import Motion
from pyrolyze_qt6.generated_library import PySide6UiLibrary as Q
from PySide6.QtCore import QMargins, Qt
from PySide6.QtWidgets import QPushButton

from .actions import page_widget
from .appearance import mix
from .canvas import GraphCanvas
from .metric_menu import choose_metrics
from .panel_state import WINDOWS, _state
from .qt_table import scrollbar_style

if TYPE_CHECKING:
    from gryth_pyrolyze.appearance import Appearance

    from .actions import Page
    from .graph_data import Graph


def _popup(owner: Page, a: Appearance) -> None:
    root = page_widget(owner.tab)
    if root and (button := root.findChild(QPushButton, "metrics")):
        choose_metrics(button, a.palette)


def _window(owner: Page, index: int) -> None:
    owner.run("menu", setattr, _state(owner.tab), "window", tuple(WINDOWS)[index])


@pyrolyze
def MetricOption(owner: Page, key: str, label: str, selected: tuple[str, ...]) -> None:
    checked = key in selected
    Q.CQAction(
        label,
        objectName=key,
        checkable=True,
        checked=checked,
        enabled=not checked or len(selected) > 1,
        on_triggered=lambda: owner.run("metrics", _state(owner.tab).toggle, key),
    )


@pyrolyze
def MetricSelector(
    owner: Page,
    options: tuple[tuple[str, str], ...],
    selected: tuple[str, ...],
    a: Appearance,
    style: str,
) -> None:
    with Q.CQPushButton(  # type: ignore[attr-defined]
        "Metrics  ▾",
        objectName="metrics",
        accessibleName="Graph metrics",
        styleSheet=style,
        on_clicked=lambda *_: _popup(owner, a),
    ):
        for option in keyed(options, key=lambda pair: pair[0]):  # type: ignore[attr-defined]
            MetricOption(owner, option[0], option[1], selected)


@pyrolyze
def TimeRangeSelector(owner: Page, style: str) -> None:
    seconds = use_grip(owner.tab.keys.key("gadren.state.window"))
    Q.CQComboBox(
        items=tuple(WINDOWS.values()),
        currentIndex=tuple(WINDOWS).index(seconds),
        objectName="menu",
        accessibleName="Graph time window",
        styleSheet=style,
        on_activated=lambda index: _window(owner, index),
    )


def selector_style(a: Appearance) -> str:
    t = a.palette
    font = max(9, round(1.3 * a.zoom * a.font_scale))
    return (
        f"QPushButton,QComboBox {{color:{t.link};background:{mix(t.window, t.link, 0.15)};"
        f"border:1px solid {t.border};border-radius:5px;padding:6px 10px;font-size:{font}px;font-weight:600;}}"
        f"QPushButton:hover,QComboBox:hover {{border-color:{t.link};}}"
        f"QComboBox QAbstractItemView {{color:{t.text};background:{t.panel};}}"
    )


@pyrolyze
def GraphToolbar(owner: Page, graph: Graph, a: Appearance) -> None:
    selected = use_grip(owner.tab.keys.key("gadren.state.metrics"))
    t = a.palette
    font = max(9, round(1.3 * a.zoom * a.font_scale))
    style = selector_style(a)
    with Q.CQHBoxLayout(
        motion=Motion.OFF, spacing=round(8 * a.zoom), contentsMargins=QMargins()
    ):  # type: ignore[attr-defined]
        Q.CQLabel(
            graph.title,
            objectName="metric",
            minimumWidth=1,
            textFormat=Qt.TextFormat.PlainText,
            toolTip=graph.title,
            styleSheet=f"color:{t.link};font-size:{font}px;font-weight:600;",
        )
        if graph.reading:
            Q.CQLabel(
                graph.reading,
                objectName="reading",
                styleSheet=f"color:{t.number};font-size:{font}px;",
            )
        if graph.options:
            MetricSelector(owner, graph.options, selected, a, style)
        TimeRangeSelector(owner, style)


@pyrolyze
def GraphStatus(status: str, a: Appearance) -> None:
    Q.CQLabel(
        status,
        objectName="period",
        minimumWidth=1,
        toolTip=status,
        textFormat=Qt.TextFormat.PlainText,
        styleSheet=f"color:{a.palette.muted};font-size:{max(9, round(1.2 * a.zoom * a.font_scale))}px;",
    )


@pyrolyze
def GraphPanel(owner: Page, graph: Graph, a: Appearance) -> None:
    GraphToolbar(owner, graph, a)
    GraphStatus(graph.status, a)
    with Q.CQScrollArea(  # type: ignore[attr-defined]
        widgetResizable=True,
        styleSheet="QScrollArea {border:0;}" + scrollbar_style(a.palette),
        horizontalScrollBarPolicy=Qt.ScrollBarPolicy.ScrollBarAlwaysOff,
    ):
        GraphCanvas(owner, graph.series, a, graph.title + " · " + graph.series.period)
