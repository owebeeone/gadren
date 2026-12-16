"""Read values from the displayed chart, without querying or moving the slider."""


def qt_hover(control, area, theme, size, pick):
    from PySide6.QtCore import QEvent, QObject, Qt
    from PySide6.QtWidgets import QLabel

    if not hasattr(control, "hover_filter"):

        class Hover(QObject):
            point = None
            pressed = None

            def eventFilter(self, target, event):
                if (
                    self.pick
                    and event.type() == QEvent.MouseButtonPress
                    and event.button() == Qt.LeftButton
                ):
                    self.pressed = self.area.target(
                        event.position().x(), event.position().y()
                    )
                    return True
                if (
                    self.pick
                    and event.type() == QEvent.MouseButtonRelease
                    and event.button() == Qt.LeftButton
                ):
                    point, self.pressed = self.pressed, None
                    if target.rect().contains(event.position().toPoint()):
                        self.pick(point)
                    return True
                if event.type() == QEvent.MouseMove:
                    self.point = event.position().toPoint()
                    self.update()
                elif event.type() in (QEvent.Leave, QEvent.Hide):
                    self.pressed = self.point = None
                    self.tip.hide()
                    self.guide.hide()
                return False

            def update(self):
                if self.point is None:
                    return
                x, y = self.point.x(), self.point.y()
                guide = self.area.cursor(x, y) if hasattr(self.area, "cursor") else None
                if guide is None:
                    self.guide.hide()
                else:
                    self.guide.setGeometry(guide, 0, 1, self.parent().height())
                    self.guide.show()
                text = self.area.hover(x, y)
                if not text:
                    self.tip.hide()
                    return
                self.tip.setText(text)
                self.tip.adjustSize()
                if self.tip.width() > self.parent().width():
                    self.tip.setText(text.replace("  ·  ", "\n"))
                    self.tip.adjustSize()
                parent = self.parent()
                left = min(x + 12, parent.width() - self.tip.width())
                top = (
                    y - self.tip.height() - 10 if y > self.tip.height() + 12 else y + 10
                )
                self.tip.move(
                    max(0, left), max(0, min(top, parent.height() - self.tip.height()))
                )
                self.tip.show()
                self.tip.raise_()

        hover = Hover(control)
        hover.guide = QLabel(control)
        hover.guide.setAttribute(Qt.WA_TransparentForMouseEvents)
        hover.guide.hide()
        hover.tip = QLabel(control)
        hover.tip.setAttribute(Qt.WA_TransparentForMouseEvents)
        hover.tip.hide()
        control.setMouseTracking(True)
        control.hover_filter = hover
        control.installEventFilter(hover)
    hover = control.hover_filter
    guide_style = f"background:{theme.muted};"
    if hover.guide.styleSheet() != guide_style:
        hover.guide.setStyleSheet(guide_style)
    hover.area = area
    hover.pick = pick
    control.setCursor(Qt.CrossCursor if pick else Qt.PointingHandCursor)
    style = (
        f"QLabel {{ background: {theme.panel}; color: {theme.text}; border: 1px solid {theme.border};"
        f" border-radius: 5px; padding: 4px; font-size: {size}px; }}"
    )
    if hover.tip.styleSheet() != style:
        hover.tip.setStyleSheet(style)
    hover.update()


def tk_hover(control, area, theme, size, pick):
    import tkinter as tk

    if not hasattr(control, "hover_tip"):
        guide = tk.Frame(control, width=1, borderwidth=0)
        control.hover_guide = guide
        tip = tk.Label(control, padx=6, pady=3, highlightthickness=1)
        control.hover_tip = tip

        def move(event):
            area = control.plot_area
            guide_x = area.cursor(event.x, event.y) if hasattr(area, "cursor") else None
            if guide_x is None:
                guide.place_forget()
            else:
                # Keep the child out from under the pointer for clicks.
                guide.place(
                    x=guide_x + (1 if guide_x >= event.x else -1), y=0, relheight=1
                )
            text = area.hover(event.x, event.y)
            if not text:
                tip.place_forget()
                return
            tip.configure(text=text)
            x = min(event.x + 10, control.winfo_width() - tip.winfo_reqwidth())
            y = (
                event.y + 10
                if event.y < tip.winfo_reqheight() + 10
                else event.y - tip.winfo_reqheight() - 10
            )
            tip.place(
                x=max(0, x),
                y=max(0, min(y, control.winfo_height() - tip.winfo_reqheight())),
            )

        if pick:

            def press(event):
                control.pressed = control.plot_area.target(event.x, event.y)

            def release(event):
                point = getattr(control, "pressed", None)
                control.pressed = None
                if (
                    0 <= event.x < control.winfo_width()
                    and 0 <= event.y < control.winfo_height()
                ):
                    pick(point)

            control.bind("<ButtonPress-1>", press)
            control.bind("<ButtonRelease-1>", release)
        control.bind("<Motion>", move)

        def clear(_):
            tip.place_forget()
            guide.place_forget()

        control.bind("<Leave>", clear)
        control.bind("<Unmap>", clear)
    control.plot_area = area
    control.hover_guide.configure(bg=theme.muted)
    control.hover_tip.configure(
        bg=theme.panel,
        fg=theme.text,
        highlightbackground=theme.border,
        font=("TkDefaultFont", -size),
    )
    if control.hover_tip.winfo_ismapped():
        control.event_generate(
            "<Motion>",
            x=control.winfo_pointerx() - control.winfo_rootx(),
            y=control.winfo_pointery() - control.winfo_rooty(),
        )


def appkit_chart():
    import AppKit as A

    global GadrenChartImage
    if "GadrenChartImage" not in globals():

        class GadrenChartImage(A.NSImageView):
            def mouseDown_(self, event):
                p = self.convertPoint_fromView_(event.locationInWindow(), None)
                self.pressed = self.area.target(p.x, self.bounds().size.height - p.y)

            def mouseUp_(self, event):
                p = self.convertPoint_fromView_(event.locationInWindow(), None)
                if self.pick and A.NSPointInRect(p, self.bounds()):
                    self.pick(getattr(self, "pressed", None))
                self.pressed = None

    return GadrenChartImage.alloc().init()


def appkit_hover(control, area, targets, key, pick, size):
    import AppKit as A

    global GadrenChartHover
    if "GadrenChartHover" not in globals():

        class GadrenChartHover(A.NSObject):
            def mouseMoved_(self, event):
                view = self.tip.superview()
                if view is None:
                    return
                p = view.convertPoint_fromView_(event.locationInWindow(), None)
                bounds = view.bounds().size
                y = p.y if view.isFlipped() else bounds.height - p.y
                text = self.area.hover(p.x, y)
                self.tip.setHidden_(not text)
                if not text:
                    return
                self.tip.setStringValue_(text)
                self.tip.sizeToFit()
                size = self.tip.frame().size
                left = max(0, min(p.x + 10, bounds.width - size.width))
                top = (
                    p.y + 10
                    if p.y + size.height + 10 < bounds.height
                    else p.y - size.height - 10
                )
                self.tip.setFrameOrigin_((left, max(0, top)))

            def mouseExited_(self, event):
                self.tip.setHidden_(True)

        class GadrenHoverLabel(A.NSTextField):
            def hitTest_(self, point):
                return None

        GadrenChartHover.label_class = GadrenHoverLabel

    owner = targets.get((key, "hover"))
    if owner is None or owner.tip.superview() != control:
        owner = GadrenChartHover.alloc().init()
        targets[key, "hover"] = owner
        owner.tip = GadrenChartHover.label_class.labelWithString_("")
        owner.tip.setDrawsBackground_(True)
        owner.tip.setBackgroundColor_(A.NSColor.windowBackgroundColor())
        owner.tip.setHidden_(True)
        control.addSubview_(owner.tip)
        flags = (
            A.NSTrackingMouseMoved
            | A.NSTrackingMouseEnteredAndExited
            | A.NSTrackingActiveInActiveApp
            | A.NSTrackingInVisibleRect
        )
        control.addTrackingArea_(
            A.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
                A.NSZeroRect, flags, owner, None
            )
        )
    owner.tip.setFont_(A.NSFont.systemFontOfSize_(size))
    owner.area = area
    if pick:
        control.area, control.pick = area, pick
