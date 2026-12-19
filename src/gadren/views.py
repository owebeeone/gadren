# fmt: off
#@pyrolyze
# fmt: on
"""Gryth tool entry points. Only changes to a tab's frame or actions rebuild its data."""
from __future__ import annotations

from typing import TYPE_CHECKING, cast

from grip_pyrolyze import use_grip
from pyrolyze.api import pyrolyze, use_memo, use_state
from pyrolyze.api import use_grip as use_store
from pyrolyze.motion import Motion
from pyrolyze_qt6.generated_library import PySide6UiLibrary as Q
from PySide6.QtCore import QMargins, Qt

from .actions import Page
from .configuration import CONFIGURATION, configuration_form
from .forms import FormRows, Table
from .graph_data import graph_data
from .graph_panel import GraphPanel
from .launcher import launcher_form
from .machines import machines_form
from .panel_state import _state
from .process_inspector import inspector_form
from .process_list import process_form
from .qt_table import scrollbar_style
from .slider import HistoryHeader

if TYPE_CHECKING:
    from collections.abc import Callable

    from gryth_pyrolyze.appearance import Appearance
    from gryth_pyrolyze.binding import Binding
    from pyrolyze.desktop import PanelItem as Item
    from pyrolyze.magic_tabs import Arrangement

    from .graph_data import Graph


def visible(layout: Arrangement, tab_id: int) -> bool:
    return any(region.selected == tab_id for region in layout.regions) or any(
        floating.tab.id == tab_id for floating in layout.floating
    )


def content(
    tab: Binding, form: Callable[[Binding], list[Item]] | None
) -> tuple[list[Item], Graph | None]:
    return (form(tab), None) if form else graph_data(tab)


@pyrolyze
def TaskPanel(
    tab: Binding, form: Callable[[Binding], list[Item]] | None, signal: str
) -> None:
    # Follow the same arrangement as WorkbenchView, including split panes.
    # Hidden tabs keep receiving samples, but need no frame subscription.
    layout: object = use_store(tab.desk.workbench._presentation_ref())
    frame = None
    if visible(cast("Arrangement", layout), tab.id):
        frame = use_grip(tab.keys.key(signal))
    current = use_grip(tab.keys.APPEARANCE)
    a = cast("Appearance", current)
    action, invalidate = use_state(0)
    owner = use_memo(lambda: Page(tab, invalidate), deps=(tab, invalidate))
    items, graph = use_memo(lambda: content(tab, form), deps=(tab, form, frame, action))
    header = {item.id: item for item in items if item.row in ("time", "timeline")}
    body = [item for item in items if item.id not in header]
    results = next((item.value for item in body if item.id == "results"), None)
    pad = round(14 * a.zoom)
    gap = round(8 * a.zoom)
    with Q.CQWidget(  # noqa: SIM117 - one block per component
        on_mount=owner.attach,
        on_unmount=owner.detach,
        styleSheet=f"background:{a.palette.window};",
    ):  # type: ignore[attr-defined]
        with Q.CQVBoxLayout(motion=Motion.OFF, spacing=0, contentsMargins=QMargins()):  # type: ignore[attr-defined]
            if header:
                HistoryHeader(owner, header)
            with Q.CQVBoxLayout(
                motion=Motion.OFF,
                spacing=gap,
                contentsMargins=QMargins(pad, pad, pad, pad),
            ):  # type: ignore[attr-defined]
                if graph:
                    FormRows(owner, body, a)
                    GraphPanel(owner, graph, a, _state(tab).window)
                elif results:
                    FormRows(owner, body, a)
                    Table(owner, results, a)
                else:
                    ScrollForm(owner, body, a, gap)


@pyrolyze
def ScrollForm(owner: Page, body: list[Item], a: Appearance, gap: int) -> None:
    with Q.CQScrollArea(  # noqa: SIM117 - one block per component
        widgetResizable=True,
        horizontalScrollBarPolicy=Qt.ScrollBarPolicy.ScrollBarAlwaysOff,
        styleSheet="QScrollArea {border:0;}" + scrollbar_style(a.palette),
    ):  # type: ignore[attr-defined]
        with Q.CQWidget():  # type: ignore[attr-defined]
            with Q.CQVBoxLayout(
                motion=Motion.OFF,
                spacing=gap,
                alignment=Qt.AlignmentFlag.AlignTop,
                contentsMargins=QMargins(),
            ):  # type: ignore[attr-defined]
                FormRows(owner, body, a)


@pyrolyze
def ProcessList(tab: Binding) -> None:
    TaskPanel(tab, process_form, "gadren.frame")


@pyrolyze
def ProcessInspector(tab: Binding) -> None:
    TaskPanel(tab, inspector_form, "gadren.frame")


@pyrolyze
def Configuration(tab: Binding) -> None:
    TaskPanel(tab, configuration_form, CONFIGURATION)


@pyrolyze
def Launcher(tab: Binding) -> None:
    TaskPanel(tab, launcher_form, "gadren.directory")


@pyrolyze
def Machines(tab: Binding) -> None:
    TaskPanel(tab, machines_form, "gadren.directory")


@pyrolyze
def SystemGraph(tab: Binding) -> None:
    TaskPanel(tab, None, "gadren.frame")


@pyrolyze
def Assistance(tab: Binding) -> None:
    from .assistance import FRAME, form

    TaskPanel(tab, form, FRAME)
