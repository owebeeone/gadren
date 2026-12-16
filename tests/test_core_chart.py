"""Core geometry and missing readings at historical boundaries."""

from __future__ import annotations

import pytest
from gryth_pyrolyze.appearance import THEMES

from gadren.chart import Series
from gadren.core_chart import core_plot, grid_layout


@pytest.mark.parametrize(("count", "wide"), [(4, 2), (12, 4), (16, 4), (24, 6)])
def test_grid_adapts_to_recorded_machine_and_pane(count: int, wide: int) -> None:
    series = Series(
        (0, 1, 2),
        (20, 15, 23),
        100,
        "%",
        targets=((0, "run", 1), (1, "run", 2), (2, "run", 3)),
        cores=((10,) * count, (), (20,) * (count - 1)),
    )
    theme = THEMES["dark"]
    for width, expected in ((960, wide), (370, 2)):
        columns, rows, height = grid_layout(series, width, 24)
        assert (columns, rows) == (expected, count // expected)
        areas = core_plot(series, width, height, theme, 24).info["plot_area"]
        assert len(areas.tiles) == count
        last = areas.tiles[-1]
        assert last.bottom <= height and last.right <= width
        assert areas.target(last.left, last.top) == series.targets[0]
        assert areas.target((last.left + last.right) / 2, last.top) is None
        assert "No recorded sample" in areas.hover(last.right, last.top)
        assert areas.target(last.right, last.top) is None
        assert areas.target(areas.total.right, areas.total.top) == series.targets[-1]


@pytest.mark.parametrize("limit", [None, 100.0])
def test_trace_never_joins_recording_gaps_to_canvas_origin(limit: float | None) -> None:
    from PySide6.QtGui import QColor, QImage, QPainter

    from gadren.chart import PlotArea
    from gadren.qt_chart import _trace

    image = QImage(120, 100, QImage.Format.Format_ARGB32)
    image.fill(0)
    series = Series((0, 1, 2, 3, 4, 5), (50, 50, 50, 50, None, None), 100, "%", (2,))
    area = PlotArea(series, 40, 110, 40, 80)
    with QPainter(image) as painter:
        _trace(
            painter,
            area,
            series.values,
            (0, 0.2, 0.6, 0.8, 0.9, 1),
            {2},
            QColor("red"),
            2,
            2,
            limit=limit,
        )
    assert image.pixelColor(47, 60).alpha()
    assert image.pixelColor(89, 60).alpha()
    assert all(not image.pixel(x, y) for x in range(120) for y in range(40))
    assert all(not image.pixel(68, y) for y in range(40, 90))
