"""Retain unchanged cells while PyRolyze refreshes the action table."""

from dataclasses import replace

from gryth_pyrolyze.shell import Mount
from pyrolyze.desktop import PanelSurface

from .chart import put_chart
from .columns import sizes, window
from .dialogs import confirm_exit
from .slider import put_slider


class TaskMount(Mount):
    table_type = None
    compact = False
    offset = 0
    pane_width = 0

    def __init__(self, tab, invalidate):
        super().__init__(tab.desk.host, "page", tab)
        self.invalidate = invalidate

    def items(self):
        items = super().items()
        result = next((item.value for item in items if item.id == "results"), None)
        if result:
            a = self.shell.appearance
            self.offset, fields = (
                window(self.pane_width, a.zoom, a.font_scale, self.offset)
                if self.table_type
                else (0, ("pid", "name", "cpu", "rss"))
            )
            result = replace(result, fields=fields, start=self.offset)
            items = [
                replace(item, value=result) if item.id == "results" else item
                for item in items
                if item.row != "sort" or item.id[5:] in fields
            ]
            if not self.table_type:
                items.extend(result.fallback(self.tab))
        return items

    def accessible(self, item):
        if item.id == "menu":
            return "Graph time window · " + item.label
        if item.id == "step-back":
            return "One sample earlier"
        if item.id == "step-forward":
            return "One sample later"
        return super().accessible(item)

    def invoke(self, item, *args):
        try:
            return self._dispatch(item, *args)
        finally:
            if not self.tab.retired:
                self.invalidate(lambda revision: revision + 1)

    def _dispatch(self, item, *args):
        if item.id in ("menu", "metrics"):
            surface = next(
                (v for v in self.shell.views.values() if v.mount is self), None
            )
            if surface and not self.tab.retired:
                self.shell.modal = True
                try:
                    if item.id == "metrics":
                        from .metric_menu import choose_metrics

                        choose_metrics(surface, item)
                        return
                    current, windows = item.value
                    surface.menu(
                        [
                            replace(
                                item,
                                id=f"window-{duration}",
                                label=label,
                                enabled=duration != current,
                                action=lambda duration=duration: item.action(duration),
                            )
                            for duration, label in windows.items()
                        ]
                    )
                finally:
                    self.shell.modal = False
                    self.shell.desk.changed()
            return
        if item.id in {"grace", "force"}:
            return super().invoke(item, self._confirm)
        return super().invoke(item, *args)

    def _confirm(self, row, force):
        desk = self.shell.desk
        surface = next((v for v in self.shell.views.values() if v.mount is self), None)
        if not surface or not desk.live(self.tab.id):
            return False
        accepted = confirm_exit(desk.backend, surface.window(), row, force)
        return accepted and not self.tab.retired and desk.live(self.tab.id)

    def attach(self, widget):
        provider = self.shell.module.Surface
        if not isinstance(provider, type) or not issubclass(provider, PanelSurface):
            return super().attach(widget)

        if self.shell.desk.backend == "qt6":
            from .qt_table import ProcessTable

            self.table_type = ProcessTable
        elif self.shell.desk.backend == "tk":
            from .tk_table import ProcessTable

            self.table_type = ProcessTable

        class Retained(provider):
            table = None

            def refresh(self):
                appearance = self.shell.appearance
                self.mount.pane_width = self.width()
                self.mount.compact = (
                    self.width() < 52 * appearance.zoom * appearance.font_scale
                )
                super().refresh()

            # PanelSurface.refresh builds a new self.items before layout.
            # Controls dispatch through that current map, even on a cache hit.
            def begin(self, width):
                self._columns = []
                self._plot_bottom = 0
                self._extra = 0
                # Keep a full PID and a sortable RSS heading visible beside the
                # scrollbar. Let large text grow further as the user widens a pane.
                self._gap = max(3, round(8 * self.a.zoom))
                self._available = width - 2 * round(14 * self.a.zoom) - 3 * self._gap
                self._column_size = max(9, round((self._available - 18) / 26))
                layout = (
                    width,
                    self.viewport_height(),
                    self.a,
                    self.floating,
                    self.shell.desk.workbench.snapshot.revision,
                    self.shell.image_version,
                )
                if layout != getattr(self, "_geometry", None):
                    super().begin(width)
                    self._geometry = layout
                    self._cells = {}
                else:
                    for key in self._cells.keys() - self.items.keys():
                        del self._cells[key]

            def invoke(self, key, *args):
                # Reapply the model's selection after a checkable control fires.
                self._cells.pop(key, None)
                return super().invoke(key, *args)

            def put(self, item, box, size):
                if item.row == "process-charts":
                    self._extra = round(62 * self.a.zoom)
                    x, y, w, h = box
                    box = (x, y, w, h + self._extra)
                elif self._extra:
                    x, y, w, h = box
                    box = (x, y + self._extra, w, h)
                if item.row == "timeline":
                    x, y, w, h = box
                    if item.id == "step-back":
                        # Bound the arrow buttons even on a very wide screen.
                        self._arrow = min(h, max(18, round(22 * self.a.zoom)))
                        self._left = x
                        self._button_gap = max(3, round(8 * self.a.zoom))
                        box = (x, y + (h - self._arrow) // 2, self._arrow, self._arrow)
                    elif item.id == "timeline":
                        pad = round(14 * self.a.zoom)
                        width = max(1, self.width() - 2 * pad - 3 * self._button_gap)
                        self._note = min(round(150 * self.a.zoom), max(80, width // 4))
                        self._bar = max(1, width - self._note - 2 * self._arrow)
                        box = (
                            self._left + self._arrow + self._button_gap,
                            y,
                            self._bar,
                            h,
                        )
                    elif item.id == "step-forward":
                        x = self._left + self._arrow + self._bar + 2 * self._button_gap
                        box = (x, y + (h - self._arrow) // 2, self._arrow, self._arrow)
                    else:
                        box = (
                            self.width() - round(14 * self.a.zoom) - self._note,
                            y,
                            self._note,
                            h,
                        )
                        size = min(size, max(9, self._note // 9))
                if item.row == "metric" and "metrics" in self.items:
                    x, y, w, h = box
                    gap = self._gap
                    right = self.width() - round(14 * self.a.zoom)
                    count = 2 if "menu" in self.items else 1
                    width = min(
                        round(124 * self.a.zoom * self.a.font_scale / 10),
                        max(
                            1,
                            (right - round(14 * self.a.zoom) - count * gap)
                            // (count + 1),
                        ),
                    )
                    if item.id == "metric":
                        box = (x, y, max(1, right - x - count * (width + gap)), h)
                    else:
                        offset = count - 1 if item.id == "metrics" else 0
                        box = (right - width - offset * (width + gap), y, width, h)
                    size = min(
                        size, max(9, box[2] // (10 if item.id == "metric" else 8))
                    )
                elif item.id == "menu":
                    x, y, w, h = box
                    width = min(w, round(130 * self.a.zoom * self.a.font_scale / 10))
                    box = (x + w - width, y, width, h)
                    size = min(size, max(9, width // 8))
                if item.id == "detail-plot":
                    x, y, w, h = box
                    h = max(
                        round(185 * self.a.zoom),
                        self.viewport_height() - self.header_height - y - 16,
                    )
                    if item.value.lines:
                        from .metric_chart import groups

                        count = len(groups(item.value))
                        if count > 2:
                            h = max(
                                h,
                                round(
                                    162 * self.a.zoom * count * self.a.font_scale / 10
                                ),
                            )
                    if item.value.cores:
                        from .core_chart import grid_layout

                        _, _, minimum = grid_layout(
                            item.value,
                            w,
                            max(16, round(24 * self.a.zoom * self.a.font_scale / 10)),
                        )
                        h = max(h, minimum)
                    self._plot_bottom = y + h + 8
                    box = (x, y, w, h)
                if item.kind == "chart" or item.id in ("step-back", "step-forward"):
                    key = (box, item.value, item.enabled)
                    if item.id not in self.controls or self._cells.get(item.id) != key:
                        put_chart(self, item, box)
                        self._cells[item.id] = key
                    return
                if item.kind == "slider":
                    put_slider(self, item, box)
                    return
                if item.row in {"keys", "stats", "sort", "find"}:
                    size = min(size, self._column_size)
                if item.row in {"time", "action"} or item.id in {
                    "usage",
                    "memory",
                    "gpu",
                    "kind",
                    "owner",
                    "disk",
                    "traffic",
                    "packets",
                }:
                    size = min(
                        size,
                        max(9, self._column_size + (3 if self.mount.compact else 0)),
                    )
                if item.row in {"keys", "stats"}:
                    x, y, w, h = box
                    box = (
                        x,
                        y
                        + (round(0.23 * h) if item.row == "keys" else -round(0.24 * h)),
                        w,
                        h,
                    )
                if item.id.startswith("sort-"):
                    # Reserve digits and heading padding at the effective font
                    # size. Only Process takes surplus space on a wide screen.
                    x, y, w, h = box
                    if not self._columns:
                        self._widths = sizes(
                            self.items["results"].value.fields,
                            self._available,
                            size,
                            self._gap,
                        )
                    if self._widths[1] >= 4 * size:
                        if self._columns:
                            left, _, previous, _ = self._columns[-1]
                            x = left + previous + self._gap
                        box = (x, y, self._widths[len(self._columns)], h)
                    self._columns.append(box)
                    self._font = size
                elif item.row and item.row.isdigit() and len(self._columns) == 4:
                    col = ("pid", "proc", "cpu", "rss").index(item.id.split("-")[0])
                    x, _, w, _ = self._columns[col]
                    box = (x, box[1], w, box[3])
                    size = self._font
                value = None if item.id == "results" else item.value
                visible = (box, size, item.kind, item.label, value, item.enabled)
                if (
                    item.id not in self.controls
                    or item.image is not None
                    or self._cells.get(item.id) != visible
                ):
                    # Both providers use the portable card style for left-aligned
                    # actions. Apply it after layout to keep compact table rows.
                    if item.id.startswith(("proc-", "sort-")):
                        item = replace(item, kind="card")
                    super().put(item, box, size)
                    if self.mount.table_type:
                        self.mount.table_type.decorate(self, item, box, size)
                    self._cells[item.id] = visible

            def end(self, height):
                height = max(height + self._extra, self._plot_bottom)
                result = self.items.get("results")
                if not self.mount.table_type or not result or not result.value.rows:
                    if self.table:
                        self.table.clear_rows()
                    super().end(height)
                    return
                if self.table is None:
                    self.table = self.mount.table_type(
                        self.body, self.open_link, self.scroll_fields
                    )
                _, y, _, h = self._columns[0]
                top = y + h + round(6 * self.a.zoom)
                bottom = max(
                    top + 3 * h, self.viewport_height() - self.header_height - 8
                )
                super().end(bottom)
                self.table.display(
                    result.value, self._columns, top, bottom - top, self._font, self.t
                )

            def scroll_fields(self, start):
                if self.mount.offset != start:
                    self.mount.offset = start
                    self.last = None
                    self.refresh()

            def raise_list(self):
                window = self.window()
                if self.shell.desk.backend == "qt6":
                    window.raise_()
                    window.activateWindow()
                elif self.shell.desk.backend == "tk":
                    window.lift()
                else:
                    window.makeKeyAndOrderFront_(None)

            def open_link(self, link):
                tab = self.mount.tab
                if not tab.retired and tab.desk.live(tab.id):
                    tab.desk.safe("action", "inspect", tab.desk.open, link)

        self.shell.views[id(widget)] = Retained(widget, self)
        self.shell.desk.changed()
