"""Qt widget attributes on Gadren's retained desktop panels."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from gryth_pyrolyze.appearance import Appearance, Theme
    from pyrolyze.desktop import PanelItem
    from PySide6.QtWidgets import QScrollArea, QWidget


class Surface(Protocol):
    body: QWidget
    scroll: QScrollArea
    controls: dict[str, QWidget]
    items: dict[str, PanelItem]
    t: Theme
    a: Appearance

    def invoke(self, key: str, *args: object) -> None: ...
    def accessible(self, item: PanelItem) -> str: ...
