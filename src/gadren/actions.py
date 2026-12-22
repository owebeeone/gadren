"""Route tab actions through Gryth; state atoms notify their subscribers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from weakref import WeakValueDictionary

from grip_core import create_atom_value_tap as atom
from gryth_pyrolyze.binding import register
from PySide6.QtWidgets import QWidget

from .dialogs import confirm_exit
from .graph_controls import _open_sample
from .panel_state import _state

if TYPE_CHECKING:
    from collections.abc import Callable

    from gryth import ToolLink
    from gryth_pyrolyze.binding import Binding
    from pyrolyze.desktop import PanelItem as Item

    from ._types import Point
    from .model import Row


# Each Gryth binding has its own token, including when the same plugin is open twice.
_pages: WeakValueDictionary[str, QWidget] = WeakValueDictionary()


def page_widget(tab: Binding) -> QWidget | None:
    return _pages.get(tab.token)


@dataclass(eq=False)
class Page:
    tab: Binding

    def attach(self, widget: QWidget) -> None:
        _pages[self.tab.token] = widget

    def detach(self, widget: QWidget) -> None:
        if page_widget(self.tab) is widget:
            del _pages[self.tab.token]

    def run(self, key: str, action: Callable[..., object], *args: object) -> None:
        tab = self.tab
        if tab.retired:
            return
        desk = tab.desk
        if desk.live(tab.id):
            desk.workbench.select(tab.id)
        try:
            desk.safe("action", key, action, *args)
        finally:
            desk.changed()

    def invoke(self, item: Item, *args: object) -> None:
        if not item.enabled or item.action is None:
            return
        if item.id in ("grace", "force"):
            self.run(item.id, item.action, self.confirm)
        else:
            self.run(item.id, item.action, *args)

    def confirm(self, row: Row, force: bool) -> bool:
        root = page_widget(self.tab)
        if not root or self.tab.retired or not self.tab.desk.live(self.tab.id):
            return False
        return confirm_exit(root.window(), row, force)

    def pick(self, point: Point | None) -> None:
        if point is not None and not self.tab.retired:
            self.run("detail-plot", self.open_point, point)

    def open_point(self, point: Point) -> None:
        target = _open_sample(self.tab, _state(self.tab).source, point)
        if target and (widget := page_widget(target)):
            widget.window().raise_()
            widget.window().activateWindow()

    def inspect(self, link: ToolLink) -> None:
        if not self.tab.retired and self.tab.desk.live(self.tab.id):
            self.run("inspect", self.tab.desk.open, link)

    def sort(self, key: str) -> None:
        if not self.tab.retired:
            self.run("sort-" + key, _state(self.tab).choose, key)


def prepare_page(tab: Binding) -> None:
    """Install the controller once in the existing logical tab's home."""
    key = tab.keys.key("gadren.page")
    if tab.read(key) is None:
        register(tab.stack, tab.home, atom(key, initial=Page(tab)))
