"""Process confirmation dialogs. Only an explicit action button approves."""


def confirm_exit(backend, parent, row, force):
    # A process name is untrusted text. Keep it on one line and out of markup.
    name = "".join(c if c.isprintable() else "�" for c in row.name) or "Unnamed process"
    action = "Force terminate" if force else "Request exit"
    question = (
        f"Force terminate “{name}” (PID {row.pid})?"
        if force
        else f"Ask “{name}” (PID {row.pid}) to exit?"
    )
    detail = (
        "The process will stop immediately. Unsaved work may be lost."
        if force
        else "The process can finish its work or decline the request."
    )
    if backend == "qt6":
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QMessageBox

        box = QMessageBox(parent)
        try:
            box.setWindowTitle(action)
            box.setTextFormat(Qt.PlainText)
            box.setText(question)
            box.setInformativeText(detail)
            box.setIcon(QMessageBox.Warning if force else QMessageBox.Question)
            cancel = box.addButton(QMessageBox.Cancel)
            role = QMessageBox.DestructiveRole if force else QMessageBox.AcceptRole
            approve = box.addButton(action, role)
            box.setDefaultButton(cancel)
            box.setEscapeButton(cancel)
            box.exec()
            return box.clickedButton() is approve
        finally:
            box.deleteLater()
    if backend == "tk":
        from tkinter import simpledialog, ttk

        class Confirm(simpledialog.Dialog):
            def body(self, frame):
                ttk.Label(frame, text=question, wraplength=390).pack(anchor="w", pady=6)
                ttk.Label(frame, text=detail, wraplength=390).pack(anchor="w")

            def buttonbox(self):
                buttons = ttk.Frame(self)
                buttons.pack(padx=12, pady=12, anchor="e")
                cancel = ttk.Button(
                    buttons, text="Cancel", command=self.cancel, default="active"
                )
                cancel.pack(side="left", padx=6)
                ttk.Button(buttons, text=action, command=self.ok).pack(side="left")
                self.initial_focus = cancel
                self.bind("<Return>", self.cancel)
                self.bind("<Escape>", self.cancel)

            def apply(self):
                self.result = True

        return Confirm(parent, action).result is True
    if backend == "appkit":
        import AppKit

        alert = AppKit.NSAlert.alloc().init()
        alert.setMessageText_(question)
        alert.setInformativeText_(detail)
        alert.addButtonWithTitle_("Cancel")
        approve = alert.addButtonWithTitle_(action)
        if force and hasattr(approve, "setHasDestructiveAction_"):
            approve.setHasDestructiveAction_(True)
        return alert.runModal() == AppKit.NSAlertSecondButtonReturn
    raise ValueError("No confirmation dialog available")
