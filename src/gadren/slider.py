"""Qt history slider. Negative positions count observations behind live."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QSlider

if TYPE_CHECKING:
    from pyrolyze.desktop import PanelItem as Item

    from ._types import Box
    from ._ui_types import Surface


def put_slider(surface: Surface, item: Item, box: Box) -> None:
    key = item.id
    count, back = cast(tuple[int, int], item.value)
    slider = surface.controls.get(key)
    theme = surface.t

    if slider is None:
        slider = QSlider(Qt.Orientation.Horizontal, surface.body)
        slider.setAccessibleName(item.label)
        slider.valueChanged.connect(lambda value: surface.invoke(key, -value))
        surface.controls[key] = slider
        slider.show()
    assert isinstance(slider, QSlider)
    with QSignalBlocker(slider):
        if not slider.isSliderDown():
            slider.setRange(-count, 0)
            slider.setValue(-back)
        slider.setEnabled(item.enabled)
        slider.setGeometry(*box)
        radius = max(6, round(7 * surface.a.zoom))
        style = (
            f"QSlider::groove:horizontal {{height:4px;background:{theme.border};border-radius:2px;}}"
            f"QSlider::sub-page:horizontal {{background:{theme.link};border-radius:2px;}}"
            f"QSlider::handle:horizontal {{width:{radius * 2}px;margin:{2 - radius}px 0;"
            f"background:{theme.link};border-radius:{radius}px;}}"
            f"QSlider::handle:horizontal:hover {{background:{theme.accent};}}"
        )
        if slider.styleSheet() != style:
            slider.setStyleSheet(style)
