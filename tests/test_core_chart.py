"""Core geometry and missing readings at historical boundaries."""

from types import SimpleNamespace

import pytest

from gadren.chart import Series
from gadren.core_chart import core_plot, grid_layout


@pytest.mark.parametrize(("count", "wide"), [(4, 2), (12, 4), (16, 4), (24, 6)])
def test_grid_adapts_to_recorded_machine_and_pane(count, wide):
    series = Series(
        (0, 1, 2),
        (20, 15, 23),
        100,
        "%",
        targets=("a", "b", "c"),
        cores=((10,) * count, (), (20,) * (count - 1)),
    )
    theme = SimpleNamespace(
        window="#151515",
        canvas="#202020",
        border="#444444",
        text="#eeeeee",
        muted="#aaaaaa",
        link="#77aaff",
    )
    for width, expected in ((960, wide), (370, 2)):
        columns, rows, height = grid_layout(series, width, 24)
        assert (columns, rows) == (expected, count // expected)
        areas = core_plot(series, width, height, theme, 24).info["plot_area"]
        assert len(areas.tiles) == count
        last = areas.tiles[-1]
        assert last.bottom <= height and last.right <= width
        assert areas.target(last.left, last.top) == "a"
        assert areas.target((last.left + last.right) / 2, last.top) is None
        assert "No recorded sample" in areas.hover(last.right, last.top)
        assert areas.target(last.right, last.top) is None
        assert areas.target(areas.total.right, areas.total.top) == "c"
