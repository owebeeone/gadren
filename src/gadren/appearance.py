"""Theme roles shared by the Gadren desktop adapters."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from gryth_pyrolyze.appearance import Theme
    from pyrolyze.desktop import PanelItem as Item


def mix(base: str, tint: str, amount: float) -> str:
    return "#" + "".join(
        f"{round(a + (b - a) * amount):02x}"
        for a, b in zip(bytes.fromhex(base[1:]), bytes.fromhex(tint[1:]), strict=True)
    )


@dataclass(frozen=True)
class Button:
    fill: str
    ink: str
    edge: str
    hover: str
    pressed: str
    selected: bool


@lru_cache
def button(theme: Theme, selected: bool, danger: bool) -> Button:
    hue = theme.error if danger else theme.link
    # Use a dark selection on light surfaces and the reverse on dark ones.
    strong = mix(hue, theme.text, 0.25)
    if selected:
        return Button(
            strong,
            theme.window,
            strong,
            mix(strong, theme.text, 0.25),
            mix(strong, theme.text, 0.5),
            True,
        )
    return Button(
        mix(theme.window, hue, 0.15),
        mix(theme.text, hue, 0.44),
        mix(theme.window, hue, 0.36),
        mix(theme.window, hue, 0.23),
        mix(theme.window, hue, 0.31),
        False,
    )


def button_style(theme: Theme, item: Item) -> Button:
    return button(
        theme,
        bool(item.value) or item.kind == "primary",
        item.id == "force",
    )


def label_style(theme: Theme, item: Item, size: int) -> tuple[str, int, int]:
    if item.row == "keys":
        return theme.muted, max(10, round(0.84 * size)), 600
    if item.row == "stats":
        return theme.text, round(1.39 * size), 600
    if item.id == "status":
        return (
            (
                theme.ok
                if item.label == "● Live"
                else theme.link
                if item.label == "● History"
                else theme.muted
            ),
            size,
            600,
        )
    if item.id in ("stamp", "results"):
        return theme.muted, max(10, size - 1), 400
    if item.kind == "heading":
        return theme.text if item.id == "source" else theme.link, size, 600
    return theme.muted if item.kind == "hint" else theme.text, size, 400
