"""Retain unchanged cells while PyRolyze refreshes the action table."""

from dataclasses import replace

from gryth_pyrolyze.shell import Mount
from pyrolyze.desktop import PanelSurface

from .dialogs import confirm_exit


class TaskMount(Mount):
    table_type = None
    compact = False

    def items(self):
        items = super().items()
        if self.compact:
            items = [
                replace(item, row="navigation")
                if item.id in {"earlier", "history", "latest"}
                else item
                for item in items
            ]
        if not self.table_type:
            result = next((item.value for item in items if item.id == "results"), None)
            if result:
                items.extend(result.fallback(self.tab))
        return items

    def invoke(self, item, *args):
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
                self.mount.compact = (
                    self.width() < 52 * appearance.zoom * appearance.font_scale
                )
                super().refresh()

            # PanelSurface.refresh builds a new self.items before layout.
            # Controls dispatch through that current map, even on a cache hit.
            def begin(self, width):
                self._columns = []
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
                if item.row in {"keys", "stats", "sort", "find"}:
                    size = min(size, self._column_size)
                if item.row in {"time", "action"} or item.id in {"usage", "memory"}:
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
                        pid = round(4.6 * size) + 12
                        cpu = round(5.1 * size) + 16
                        rss = round(5.8 * size) + 32
                        name = self._available - pid - cpu - rss
                        self._widths = (pid, max(1, name), cpu, rss)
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
                result = self.items.get("results")
                if not self.mount.table_type or not result or not result.value.rows:
                    if self.table:
                        self.table.clear_rows()
                    super().end(height)
                    return
                if self.table is None:
                    self.table = self.mount.table_type(self.body, self.open_link)
                _, y, _, h = self._columns[0]
                top = y + h + round(6 * self.a.zoom)
                bottom = max(
                    top + 3 * h, self.viewport_height() - self.header_height - 8
                )
                super().end(bottom)
                self.table.display(
                    result.value, self._columns, top, bottom - top, self._font, self.t
                )

            def open_link(self, link):
                tab = self.mount.tab
                if not tab.retired and tab.desk.live(tab.id):
                    tab.desk.safe("action", "inspect", tab.desk.open, link)

        self.shell.views[id(widget)] = Retained(widget, self)
        self.shell.desk.changed()
