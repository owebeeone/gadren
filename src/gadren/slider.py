# fmt: off
#@pyrolyze
# fmt: on
"""The shared history header. Negative slider values count samples behind live."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from grip_pyrolyze import use_grip
from pyrolyze.api import pyrolyze, use_effect, use_memo
from pyrolyze.motion import Motion
from pyrolyze_qt6.generated_library import PySide6UiLibrary as Q
from PySide6.QtCore import QMargins, Qt
from PySide6.QtWidgets import QSizePolicy

from .appearance import label_style, mix
from .availability import Track
from .panel_state import _state
from .qt_track import ObservationTrack

if TYPE_CHECKING:
    from gryth_pyrolyze.appearance import Appearance, Theme
    from pyrolyze.desktop import PanelItem as Item

    from .actions import Page


def _slider_style(theme: Theme, zoom: float) -> str:
    radius = max(6, round(7 * zoom))
    return (
        f"QSlider::groove:horizontal {{height:4px;background:{theme.border};border-radius:2px;}}"
        f"QSlider::sub-page:horizontal {{background:{theme.link};border-radius:2px;}}"
        f"QSlider::handle:horizontal {{width:{radius * 2}px;margin:{2 - radius}px 0;"
        f"background:{theme.link};border-radius:{radius}px;}}"
        f"QSlider::handle:horizontal:hover {{background:{theme.accent};}}"
    )


def _step_style(theme: Theme, diameter: int) -> str:
    return (
        f"QPushButton {{color:{theme.link};background:{mix(theme.window, theme.link, 0.16)};"
        f"border:1px solid {mix(theme.window, theme.link, 0.50)};border-radius:{diameter // 2}px;"
        f"padding:0;font-size:{round(diameter * 0.84)}px;font-weight:600;}}"
        f"QPushButton:hover,QPushButton:focus {{border-color:{theme.link};}}"
        f"QPushButton:disabled {{color:{theme.muted};border-color:{theme.border};"
        f"background:{mix(theme.window, theme.muted, 0.04)};}}"
    )


@pyrolyze
def StepButton(owner: Page, item: Item, label: str, diameter: int, style: str) -> None:
    Q.CQPushButton(
        item.label,
        objectName=item.id,
        enabled=item.enabled,
        minimumWidth=diameter,
        maximumWidth=diameter,
        minimumHeight=diameter,
        maximumHeight=diameter,
        accessibleName=label,
        toolTip=label,
        styleSheet=style,
        on_clicked=lambda *_: owner.invoke(item),
    )


@pyrolyze
def HistoryRow(
    owner: Page,
    earlier: Item,
    slider: Item,
    later: Item,
    distance: Item,
    appearance: Appearance,
) -> None:
    # A live tick must not move the scale or change the reference sample
    # under the pointer halfway through a drag.
    dragging = use_grip(owner.tab.keys.key("gadren.state.drag"))
    drag = cast("tuple[Item, int] | None", dragging)
    active = drag[0] if drag else slider
    values = cast(tuple[int, int] | tuple[int, int, Track], active.value)
    count, back = values[:2]
    track = values[2] if len(values) == 3 else None
    position = drag[1] if drag else -back
    theme = appearance.palette
    # QObject paint/attach identity, independent of the GRIP-owned drag state.
    painter = use_memo(lambda: ObservationTrack(), deps=())
    use_effect(
        lambda: painter.present(track, theme, position),
        deps=(painter, active, theme, position),
    )
    z = appearance.zoom
    diameter = 2 * max(9, round(11 * z))
    font = max(9, round(1.3 * z * appearance.font_scale))
    step_style = _step_style(theme, diameter)
    # Pyrolyze compiles these layout blocks. The generated stubs return None.
    with Q.CQHBoxLayout(  # type: ignore[attr-defined]
        motion=Motion.OFF,
        spacing=max(3, round(8 * z)),
        contentsMargins=QMargins(0, 0, 0, 0),
    ):
        StepButton(owner, earlier, "One sample earlier", diameter, step_style)
        Q.CQSlider(
            Qt.Orientation.Horizontal,
            objectName=slider.id,
            accessibleName=slider.label,
            toolTip="Solid · observed   Dashed · unavailable   Amber mark · confirmed exit"
            if track
            else slider.label,
            on_mount=painter.attach,
            on_unmount=painter.detach,
            minimumHeight=diameter,
            minimum=-count,
            maximum=0,
            value=position,
            enabled=active.enabled,
            styleSheet=_slider_style(theme, z),
            on_sliderPressed=lambda: setattr(
                _state(owner.tab), "drag", (slider, -back)
            ),
            on_sliderMoved=lambda value: setattr(
                _state(owner.tab), "drag", (active, value)
            ),
            on_sliderReleased=lambda: setattr(_state(owner.tab), "drag", None),
            on_valueChanged=lambda value: owner.invoke(active, -value),
        )
        StepButton(owner, later, "One sample later", diameter, step_style)
        Q.CQLabel(
            distance.label,
            objectName="distance",
            # Keep the track the same length as the label changes during a drag.
            minimumWidth=round(7.5 * font),
            maximumWidth=round(7.5 * font),
            textFormat=Qt.TextFormat.PlainText,
            toolTip=distance.label,
            styleSheet=f"color:{theme.text};font-size:{font}px;",
        )


@pyrolyze
def HistoryLabel(item: Item, theme: Theme, font: int) -> None:
    ink, size, weight = label_style(theme, item, font)
    Q.CQLabel(
        item.label,
        objectName=item.id,
        toolTip=item.label,
        textFormat=Qt.TextFormat.PlainText,
        minimumWidth=1,
        styleSheet=f"color:{ink};font-size:{size}px;font-weight:{weight};",
    )


@pyrolyze
def HistoryHeader(owner: Page, items: dict[str, Item]) -> None:
    current = use_grip(owner.tab.keys.APPEARANCE)
    appearance = cast("Appearance", current)
    theme = appearance.palette
    z = appearance.zoom
    pad = round(14 * z)
    gap = max(3, round(8 * z))
    font = max(9, round(1.3 * z * appearance.font_scale))
    with Q.CQWidget(  # type: ignore[attr-defined]  # noqa: SIM117 - one block per Pyrolyze component
        objectName="history-header",
        sizePolicy=QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed),
        styleSheet=f"background:{theme.window};",
    ):
        with Q.CQVBoxLayout(  # type: ignore[attr-defined]
            motion=Motion.OFF, spacing=gap, contentsMargins=QMargins(pad, pad, pad, 0)
        ):
            with Q.CQHBoxLayout(  # type: ignore[attr-defined]
                motion=Motion.OFF, spacing=gap, contentsMargins=QMargins(0, 0, 0, 0)
            ):
                HistoryLabel(items["source"], theme, font)
                HistoryLabel(items["status"], theme, font)
                if "stamp" in items:
                    HistoryLabel(items["stamp"], theme, font)
            if "timeline" in items:
                HistoryRow(
                    owner,
                    items["step-back"],
                    items["timeline"],
                    items["step-forward"],
                    items["loading"] if "loading" in items else items["distance"],
                    appearance,
                )
