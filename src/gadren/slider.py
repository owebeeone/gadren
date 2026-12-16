"""Native history sliders. Negative positions count observations behind live."""


def put_slider(surface, item, box):
    count, back = item.value
    c = surface.controls.get(item.id)
    backend = surface.shell.desk.backend
    theme = surface.t
    x, y, w, h = box
    if backend == "qt6":
        from PySide6.QtCore import QSignalBlocker, Qt
        from PySide6.QtWidgets import QSlider

        if c is None:
            c = QSlider(Qt.Horizontal, surface.body)
            c.setAccessibleName(item.label)
            c.valueChanged.connect(lambda value: surface.invoke(item.id, -value))
            c.show()
        with QSignalBlocker(c):
            if not c.isSliderDown():
                c.setRange(-count, 0)
                c.setValue(-back)
            c.setEnabled(item.enabled)
            c.setGeometry(*box)
            radius = max(6, round(7 * surface.a.zoom))
            style = (
                f"QSlider::groove:horizontal {{height:4px;background:{theme.border};border-radius:2px;}}"
                f"QSlider::sub-page:horizontal {{background:{theme.link};border-radius:2px;}}"
                f"QSlider::handle:horizontal {{width:{radius * 2}px;margin:{2 - radius}px 0;"
                f"background:{theme.link};border-radius:{radius}px;}}"
                f"QSlider::handle:horizontal:hover {{background:{theme.accent};}}"
            )
            if c.styleSheet() != style:
                c.setStyleSheet(style)
    elif backend == "tk":
        import tkinter as tk

        if c is None:
            c = tk.Scale(
                surface.body,
                orient="horizontal",
                showvalue=False,
                highlightthickness=0,
                borderwidth=0,
                resolution=1,
            )
            c.frame = surface.body.create_rectangle(0, 0, 0, 0, width=0)
            c.slot = surface.body.create_window(x, y, anchor="nw", window=c)
            c.dragging = False

            def release(_):
                c.dragging = False
                surface.invoke(item.id, -c.get())

            c.bind("<ButtonPress-1>", lambda _: setattr(c, "dragging", True))
            c.bind("<ButtonRelease-1>", release)
            c.bind("<KeyRelease>", lambda _: surface.invoke(item.id, -c.get()))
        if c.dragging:
            return
        c.configure(
            from_=-count,
            to=0,
            background=theme.window,
            troughcolor=theme.border,
            activebackground=theme.link,
            state="normal" if item.enabled else "disabled",
        )
        c.set(-back)
        surface.body.coords(c.slot, x, y)
        surface.body.itemconfigure(c.slot, width=w, height=h)
    else:
        import AppKit as A

        if c is None:
            target = _action(surface, item.id)
            surface.targets[item.id] = target
            c = A.NSSlider.sliderWithValue_minValue_maxValue_target_action_(
                0, -count, 0, target, "slide:"
            )
            c.setContinuous_(True)
            c.setAccessibilityLabel_(item.label)
            surface.body.addSubview_(c)
        c.setMinValue_(-count)
        c.setIntegerValue_(-back)
        c.setEnabled_(item.enabled)
        c.setFrame_(((x, y), (w, h)))
    surface.controls[item.id] = c


def _action(surface, key):
    import AppKit as A

    global GadrenTimelineAction
    if "GadrenTimelineAction" not in globals():

        class GadrenTimelineAction(A.NSObject):
            def slide_(self, sender):
                self.surface.invoke(self.key, -round(sender.doubleValue()))

    action = GadrenTimelineAction.alloc().init()
    action.surface, action.key = surface, key
    return action
