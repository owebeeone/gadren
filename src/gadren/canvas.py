# fmt: off
#@pyrolyze
# fmt: on
"""A persistent Qt paint surface shared by previews and full graphs."""
from __future__ import annotations

from typing import TYPE_CHECKING

from pyrolyze.api import pyrolyze, use_effect, use_memo
from pyrolyze_qt6.generated_library import PySide6UiLibrary as Q
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QSizePolicy, QVBoxLayout, QWidget

from .chart_hover import Hover
from .core_chart import grid_layout
from .metric_chart import groups
from .qt_chart import PlotButton, PlotWidget

if TYPE_CHECKING:
    from gryth_pyrolyze.appearance import Appearance
    from pyrolyze.desktop import PanelItem as Item

    from .actions import Page
    from .chart import Series


class _Canvas:
    """Bridge the Qt resize lifecycle and Pyrolyze data updates."""

    widget: PlotWidget | PlotButton | None = None
    content: tuple[Series, Appearance, str] | None = None

    def __init__(self, owner: Page, preview: Item | None) -> None:
        self.owner = owner
        self.preview = preview

    def attach(self, host: QWidget) -> None:
        widget: PlotWidget | PlotButton
        if self.preview and self.preview.row == "charts":
            widget = PlotButton(host)
        else:
            widget = PlotWidget(host)
        widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        widget.redraw = self.draw
        self.widget = widget
        widget.setObjectName(self.preview.id if self.preview else "detail-plot")
        if isinstance(widget, PlotButton):
            widget.clicked.connect(self.open_preview)
        widget.hover_filter = Hover(widget)
        widget.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(widget)
        self.draw()

    def open_preview(self) -> None:
        if self.preview:
            self.owner.invoke(self.preview)

    def detach(self, host: QWidget) -> None:
        if self.widget and self.widget.parentWidget() is host:
            self.widget.redraw = None
            self.widget = None

    def update(
        self, series: Series, appearance: Appearance, label: str, preview: Item | None
    ) -> None:
        self.preview = preview
        self.content = (series, appearance, label)
        self.draw()

    def draw(self) -> None:
        widget = self.widget
        if widget is None or self.content is None:
            return
        series, a, label = self.content
        detail = self.preview is None
        scale = a.zoom * a.font_scale / 10
        size = max(16, round((24 if detail else 19) * scale))
        width, height = widget.width(), widget.height()
        if detail:
            minimum = round(185 * a.zoom)
            if series.cores:
                minimum = max(minimum, grid_layout(series, width, size)[2])
            if series.lines and (count := len(groups(series))) > 2:
                minimum = max(minimum, round(162 * scale * count))
            if widget.minimumHeight() != minimum:
                widget.setMinimumHeight(minimum)
            height = max(widget.height(), minimum)
            host = widget.parentWidget()
            if host is not None and host.minimumHeight() != minimum:
                host.setMinimumHeight(minimum)
        if width < 48 or height < 30:
            return
        widget.setAccessibleName(label)
        widget.present(series, width, height, a.palette, size, detail)
        widget.hover_filter.present(
            widget.area,
            a.palette,
            max(15, round(17 * scale)),
            self.owner.pick if detail or series.per_process else None,
        )


@pyrolyze
def GraphCanvas(
    owner: Page,
    series: Series,
    appearance: Appearance,
    label: str,
    preview: Item | None = None,
) -> None:
    # Native mount identity only: series/appearance are reactive inputs below.
    canvas = use_memo(lambda: _Canvas(owner, preview), deps=(owner,))
    use_effect(
        lambda: canvas.update(series, appearance, label, preview),
        deps=(canvas, series, appearance, label, preview),
    )
    height = round(
        (185 if preview is None else 115 if series.per_process else 78)
        * appearance.zoom
    )
    Q.CQWidget(
        on_mount=canvas.attach,
        on_unmount=canvas.detach,
        sizePolicy=QSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        ),
        minimumHeight=height,
        maximumHeight=height if preview else 16777215,
    )
