"""Native metric selection anchored to the panel's Metrics control."""

from dataclasses import replace


def choose_metrics(surface, item):
    button = surface.controls[item.id]
    selected, options = item.value
    theme = surface.t
    backend = surface.shell.desk.backend
    if backend == "qt6":
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QMenu

        class Checks(QMenu):
            # Keep the popup open while selecting multiple lines.
            def mouseReleaseEvent(self, event):
                action = self.actionAt(event.position().toPoint())
                if action and event.button() == Qt.LeftButton:
                    if action.isEnabled():
                        action.trigger()
                    return
                super().mouseReleaseEvent(event)

            def keyPressEvent(self, event):
                action = self.activeAction()
                if action and event.key() == Qt.Key_Space:
                    if action.isEnabled():
                        action.trigger()
                    return
                super().keyPressEvent(event)

        menu = Checks(button)
        menu.setStyleSheet(
            f"QMenu {{background:{theme.window};color:{theme.text};padding:5px;border:1px solid {theme.border};}}"
            "QMenu::item {padding:6px 26px;}"
            f"QMenu::item:selected {{background:{theme.selection or theme.panel};color:{theme.link};}}"
            f"QMenu::item:disabled {{color:{theme.muted};}}"
        )
        actions = {}

        def changed(key):
            item.action(key)
            update()

        def update():
            count = sum(a.isChecked() for a in actions.values())
            for a in actions.values():
                a.setEnabled(not a.isChecked() or count > 1)

        for key, label in options:
            a = menu.addAction(label)
            actions[key] = a
            a.setCheckable(True)
            a.setChecked(key in selected)
            a.triggered.connect(lambda checked, key=key: changed(key))
        update()
        try:
            menu.exec(button.mapToGlobal(button.rect().bottomLeft()))
        finally:
            menu.deleteLater()
    elif backend == "tk":
        import tkinter as tk

        menu = tk.Menu(
            button,
            tearoff=False,
            bg=theme.window,
            fg=theme.text,
            selectcolor=theme.link,
        )
        flags = {}
        for key, label in options:
            flags[key] = tk.BooleanVar(master=menu, value=key in selected)
            menu.add_checkbutton(
                label=label,
                variable=flags[key],
                state="disabled" if selected == (key,) else "normal",
                command=lambda key=key: item.action(key),
            )
        menu.bind("<Unmap>", lambda _: menu.after_idle(menu.destroy))
        menu.tk_popup(
            button.winfo_rootx(), button.winfo_rooty() + button.winfo_height()
        )
        if menu.winfo_exists():
            button.wait_window(menu)
    else:
        # AppKit's provider anchors its standard pop-up to the menu control.
        previous = surface.controls.get("menu")
        surface.controls["menu"] = button
        try:
            surface.menu(
                [
                    replace(
                        item,
                        id="select-" + key,
                        label=("✓  " if key in selected else "    ") + label,
                        enabled=selected != (key,),
                        action=lambda key=key: item.action(key),
                    )
                    for key, label in options
                ]
            )
        finally:
            if previous is None:
                surface.controls.pop("menu", None)
            else:
                surface.controls["menu"] = previous
