# fmt: off
#@pyrolyze
# fmt: on

from __future__ import annotations

from typing import TYPE_CHECKING

from grip_pyrolyze import use_grip
from pyrolyze.api import ComponentRef, pyrolyze, use_effect, use_memo, use_state
from pyrolyze.motion import Motion
from pyrolyze_qt6.generated_library import PySide6UiLibrary as Q
from PySide6.QtCore import QMargins

from .graph_panel import graph_form
from .machines import machines_form
from .process_inspector import inspector_form
from .process_list import process_form
from .slider import HistoryHeader
from .surface import TaskMount

if TYPE_CHECKING:
    from collections.abc import Callable

    from gryth_pyrolyze.binding import Binding
    from pyrolyze.desktop import PanelItem as Item


@pyrolyze
def TaskPanel(tab: Binding, form: Callable[[Binding], list[Item]], signal: str) -> None:
    frame = use_grip(tab.keys.key(signal))
    # Local controls and incoming samples can change independently.
    action, invalidate = use_state(0)
    binding = use_memo(lambda: TaskMount(tab, invalidate), deps=(tab, invalidate))
    rows = use_memo(lambda: form(tab), deps=(tab, form, frame, action))
    header = {item.id: item for item in rows if item.row in ("time", "timeline")}
    body = [item for item in rows if item.id not in header]
    use_effect(
        lambda: binding.set_items(body),
        deps=(binding, form, frame, action),
    )
    panel: ComponentRef[[object]] = tab.desk.host.module.panel
    with Q.CQWidget():  # type: ignore[attr-defined]  # noqa: SIM117 - one block per Pyrolyze component
        with Q.CQVBoxLayout(  # type: ignore[attr-defined]
            motion=Motion.OFF, spacing=0, contentsMargins=QMargins(0, 0, 0, 0)
        ):
            if header:
                HistoryHeader(binding, header)
            panel(binding)


@pyrolyze
def ProcessList(tab: Binding) -> None:
    TaskPanel(tab, process_form, "gadren.frame")


@pyrolyze
def ProcessInspector(tab: Binding) -> None:
    TaskPanel(tab, inspector_form, "gadren.frame")


@pyrolyze
def Machines(tab: Binding) -> None:
    TaskPanel(tab, machines_form, "gadren.machines")


@pyrolyze
def SystemGraph(tab: Binding) -> None:
    TaskPanel(tab, graph_form, "gadren.frame")
