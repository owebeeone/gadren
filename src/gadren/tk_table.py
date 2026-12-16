"""A scrollable canvas with just the visible Tk text items."""

import sys
import tkinter as tk
from tkinter import ttk
from tkinter.font import Font

from .appearance import button_style, label_style, mix
from .columns import SCROLL, TEXT


def style_scrollbar(bar, theme):
    """Use a stretchable, rounded thumb and retain ttk's native drag bindings."""
    style = ttk.Style(bar)
    palette = "".join(c[1:] for c in (theme.window, theme.border, theme.faint))
    sideways = str(bar.cget("orient")) == "horizontal"
    direction = "Horizontal" if sideways else "Vertical"
    name = f"Gadren{palette}.{direction}.TScrollbar"
    thumb = name + ".thumb"
    if thumb not in style.element_names():
        images = []
        for color in (theme.border, theme.faint):
            image = tk.PhotoImage(
                master=bar, width=24 if sideways else 10, height=10 if sideways else 24
            )
            for y, inset in enumerate((3, 1, 1) + (0,) * 18 + (1, 1, 3)):
                image.put(
                    color,
                    to=(y, inset, y + 1, 10 - inset)
                    if sideways
                    else (inset, y, 10 - inset, y + 1),
                )
            images.append(image)
        # Styles belong to the interpreter, including after a panel closes.
        setattr(bar._root(), name, images)
        style.element_create(
            thumb,
            "image",
            images[0],
            ("active", images[1]),
            ("pressed", images[1]),
            border=4,
            sticky="nswe",
        )
        trough = name + ".trough"
        track = tk.PhotoImage(
            master=bar, width=1 if sideways else 10, height=10 if sideways else 1
        )
        track.put(theme.window, to=(0, 0, track.width(), track.height()))
        images.append(track)
        style.element_create(trough, "image", track, sticky="nswe")
        style.layout(
            name,
            [(trough, {"sticky": "nswe", "children": [(thumb, {"sticky": "nswe"})]})],
        )
    bar.configure(style=name)


class ProcessTable:
    @staticmethod
    def decorate(surface, item, box, size):
        control = surface.controls[item.id]
        theme = surface.t
        if item.kind in ("button", "primary", "card"):
            colors = button_style(theme, item)
            anchor = (
                "e"
                if item.row == "sort" and item.id[5:] not in TEXT
                else "w"
                if item.kind == "card"
                else "center"
            )
            style = surface.style
            name = f"Gadren{item.id}{size}{anchor}{colors.fill[1:]}.{control.cget('style')}"
            if not style.configure(name):
                style.configure(
                    name,
                    background=colors.fill,
                    foreground=colors.ink,
                    font=("Helvetica", -size, "bold"),
                    anchor=anchor,
                    padding=(
                        5,
                        0,
                        20
                        if item.row == "sort"
                        and item.id[5:] == surface.items["results"].value.fields[-1]
                        else 5,
                        0,
                    ),
                    focuscolor=theme.link,
                )
                style.map(
                    name,
                    background=[
                        ("disabled", theme.panel),
                        ("pressed", colors.pressed),
                        ("active", colors.hover),
                    ],
                    foreground=[("disabled", theme.muted), ("!disabled", colors.ink)],
                )
            control.configure(style=name, text=item.label)
            surface.body.itemconfigure(
                control.frame, fill=colors.edge if item.enabled else theme.border
            )
        elif item.kind != "input":
            ink, pixels, weight = label_style(theme, item, size)
            if item.id == "stamp" and box[2] < 10 * pixels:
                control.configure(text=item.label.split()[-1])
            control.configure(
                fg=ink,
                font=("Helvetica", -pixels, "bold" if weight >= 600 else "normal"),
            )
            if item.id == "results":
                control.configure(anchor="e")

    def __init__(self, parent, open_link, scroll_fields):
        self.open_link = open_link
        self.data = None
        self.frame = tk.Frame(parent)
        self.slot = parent.create_window(0, 0, window=self.frame, anchor="nw")
        self.body = parent
        self.canvas = tk.Canvas(self.frame, highlightthickness=0, takefocus=True)
        self.bar = ttk.Scrollbar(self.frame, command=self.canvas.yview)
        self.scroll_fields = scroll_fields
        self.hbar = ttk.Scrollbar(
            self.frame, orient="horizontal", command=self._horizontal
        )
        self.canvas.bind(
            "<Shift-MouseWheel>",
            lambda event: self._horizontal(
                "scroll", -1 if event.delta > 0 else 1, "units"
            ),
        )
        self.bar.pack(side="right", fill="y")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.configure(yscrollcommand=self._scroll)
        self.canvas.bind("<Configure>", self._paint)
        self.canvas.bind("<MouseWheel>", self._wheel)
        self.canvas.bind("<Button-4>", lambda _: self.canvas.yview_scroll(-3, "units"))
        self.canvas.bind("<Button-5>", lambda _: self.canvas.yview_scroll(3, "units"))
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.canvas.bind("<Home>", lambda _: self.canvas.yview_moveto(0))
        self.canvas.bind("<End>", lambda _: self.canvas.yview_moveto(1))
        self.canvas.bind("<Prior>", lambda _: self.canvas.yview_scroll(-1, "pages"))
        self.canvas.bind("<Next>", lambda _: self.canvas.yview_scroll(1, "pages"))
        self._pressed = None
        self._style = None

    def _horizontal(self, command, value, units=None):
        if self.data:
            count = len(self.columns) - 2
            offset = (
                round(float(value) * len(SCROLL))
                if command == "moveto"
                else self.data.start + int(value) * (count if units == "pages" else 1)
            )
            self.scroll_fields(max(0, min(len(SCROLL) - count, offset)))
        return "break"

    def _scroll(self, first, last):
        self.bar.set(first, last)
        self._paint()

    def _wheel(self, event):
        delta = event.delta
        if delta:
            units = (
                delta
                if sys.platform == "darwin"
                else (1 if delta > 0 else -1) * max(1, abs(delta) // 120) * 3
            )
            self.canvas.yview_scroll(-units, "units")
        return "break"

    def _press(self, event):
        self.canvas.focus_set()
        index = int(self.canvas.canvasy(event.y) // self.step)
        self._pressed = (
            (index, self.data.link(index)) if 0 <= index < len(self.data.rows) else None
        )

    def _release(self, event):
        if self._pressed and self._pressed[0] == int(
            self.canvas.canvasy(event.y) // self.step
        ):
            self.open_link(self._pressed[1])
        self._pressed = None

    def open_row(self, index):
        self.open_link(self.data.link(index))

    def clear_rows(self):
        self.data = self._pressed = None
        self.canvas.delete("cells")
        self.body.itemconfigure(self.slot, state="hidden")

    def display(self, data, columns, top, height, font, theme):
        canvas = self.canvas
        total = len(data.rows)
        reset = self.data is None or self.data.order != data.order
        offset = canvas.canvasy(0)
        bottom = offset > 0 and canvas.yview()[1] >= 1
        first = columns[0]
        width = columns[-1][0] + columns[-1][2] - first[0]
        style = (columns, top, height, font, theme, total, data.fields)
        if self._style != style:
            self._style = style
            style_scrollbar(self.bar, theme)
            style_scrollbar(self.hbar, theme)
            if len(columns) - 2 < len(SCROLL):
                self.hbar.pack(side="bottom", fill="x", before=canvas)
                self.hbar.set(
                    data.start / len(SCROLL),
                    (data.start + len(columns) - 2) / len(SCROLL),
                )
            else:
                self.hbar.pack_forget()
            self.step = first[3]
            self.columns = columns
            self.theme = theme
            self.stripe = mix(theme.window, theme.panel, 0.47)
            self.inks = tuple(
                theme.muted
                if key == "pid"
                else theme.text
                if key in TEXT
                else theme.number
                for key in data.fields
            )
            self.font = Font(root=canvas, font="TkDefaultFont")
            self.font.configure(size=-font)
            self.body.coords(self.slot, first[0], top)
            self.body.itemconfigure(self.slot, width=width, height=height)
            canvas.configure(
                bg=theme.window,
                yscrollincrement=self.step,
                scrollregion=(0, 0, 1, total * self.step),
            )
        self.body.itemconfigure(self.slot, state="normal")
        self.data = data
        canvas.yview_moveto(
            0 if reset else 1 if bottom else offset / (total * self.step)
        )
        self._paint()

    def _paint(self, event=None):
        if self.data is None:
            return
        c = self.canvas
        width = c.winfo_width()
        start = max(0, int(c.canvasy(0) // self.step))
        stop = min(len(self.data.rows), start + c.winfo_height() // self.step + 2)
        c.delete("cells")
        for index in range(start, stop):
            y = index * self.step
            if index % 2:
                c.create_rectangle(
                    0,
                    y,
                    width,
                    y + self.step,
                    fill=self.stripe,
                    outline="",
                    tags="cells",
                )
            for column, (x, _, w, _) in enumerate(self.columns):
                x -= self.columns[0][0]
                right = self.data.fields[column] not in TEXT
                text = self.data.text(index, column).replace("\n", " ")
                if not right and self.font.measure(text) > w - 12:
                    while text and self.font.measure(text + "…") > w - 12:
                        text = text[:-1]
                    text += "…"
                c.create_text(
                    min(width, x + w) - 6 if right else x + 6,
                    y + self.step // 2,
                    anchor="e" if right else "w",
                    text=text,
                    fill=self.inks[column],
                    font=self.font,
                    tags="cells",
                )
