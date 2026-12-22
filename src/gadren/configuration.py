"""Catalog details for this desktop and a separate Gyldan Admin launch."""

from __future__ import annotations

import shutil
import sys
from dataclasses import InitVar, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from grip_core import AtomValueTap
from grip_core import create_atom_value_tap as atom
from gryth import Keys
from pyrolyze.desktop import PanelItem as Item
from PySide6.QtCore import QProcess

if TYPE_CHECKING:
    from gryth_pyrolyze.binding import Binding

CONFIGURATION = "gadren.configuration"


def admin_program() -> str | None:
    # A desktop launched outside an activated environment can still use its
    # sibling entry points. Admin can also be installed in its own environment.
    scripts = str(Path(sys.executable).parent)
    for name in ("gyldan-admin-gryth", "gyldan-admin"):
        if program := shutil.which(name, path=scripts) or shutil.which(name):
            return program
    return None


@dataclass
class ConfigurationPanel:
    catalog: Path
    database: str
    keys: InitVar[Keys]
    notice_tap: AtomValueTap = field(init=False)

    def __post_init__(self, keys: Keys) -> None:
        self.notice_tap = atom(keys.key(CONFIGURATION + ".notice"), initial="")

    @property
    def notice(self) -> str:
        return str(self.notice_tap.get())

    @notice.setter
    def notice(self, value: str) -> None:
        self.notice_tap.set(value)

    def open_admin(self) -> None:
        program = admin_program()
        if not program:
            self.notice = "Install Gyldan Admin or add its launcher to PATH."
            return
        started, _ = QProcess.startDetached(program, [str(self.catalog)])
        self.notice = (
            "" if started else "Could not start Gyldan Admin. Check its installation."
        )


def configuration_form(tab: Binding) -> list[Item]:
    panel: ConfigurationPanel = tab.read(tab.keys.key(CONFIGURATION))
    items = [
        Item("catalog-title", "heading", "Catalog location"),
        Item("catalog-path", "selectable", str(panel.catalog)),
        Item("database-title", "heading", "Database"),
        Item("database-name", "selectable", panel.database),
        Item("open-admin", "primary", "Open in Gyldan Admin", panel.open_admin),
    ]
    if panel.notice:
        items.append(Item("admin-notice", "hint", panel.notice))
    return items
