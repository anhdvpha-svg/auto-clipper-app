"""Run the clip editor (✎ Sửa) on its own, as a window process started by the Electron app.

  AutoClipperBackend --editor <project dir> <clip index>

The editor keeps its live preview (drag captions/title, per-shot framing). When it closes, the Electron window
reloads the project, so a re-rendered clip shows up there."""
import os

import customtkinter as ctk

from . import config
from .main import App


class _Host(ctk.CTk):
    """Hidden root that lends the editor the main window's fonts, colours and helpers."""
    _font_family = App._font_family
    font = App.font
    card = App.card
    h = App.h
    muted = App.muted
    seg = App.seg
    button = App.button

    def __init__(self):
        super().__init__()
        ctk.set_appearance_mode("dark")
        self.F = self._font_family()
        from .main import ACCENT, ACCENT_HOVER, BG, BORDER, CARD, CARD2, MUTED, TEXT, open_path
        self.theme = {"BG": BG, "CARD": CARD, "CARD2": CARD2, "BORDER": BORDER, "TEXT": TEXT, "MUTED": MUTED,
                      "ACCENT": ACCENT, "ACCENT_HOVER": ACCENT_HOVER}
        self.open_path = open_path
        self.cfg = config.load()
        self.withdraw()

    def notify(self, title, body="", ok=True):
        from . import notify
        if not notify.app_has_focus(self):
            notify.system_toast(title, body)


def run_editor(out_dir, index):
    from .editor import ClipEditor, ProjectError
    root = _Host()
    try:
        ico = config.resource_path("assets", "icon.ico")
        if os.name == "nt" and os.path.exists(ico):
            root.iconbitmap(ico)
    except Exception:
        pass
    try:
        ed = ClipEditor(root, out_dir, int(index), lambda *a: None)
    except ProjectError as e:
        _message(root, str(e))
        return 2
    try:
        if os.name == "nt" and os.path.exists(config.resource_path("assets", "icon.ico")):
            ed.after(250, lambda: ed.iconbitmap(config.resource_path("assets", "icon.ico")))
    except Exception:
        pass
    ed.wm_transient("")  # its owner is the hidden root: don't let Windows hide the editor along with it
    ed.protocol("WM_DELETE_WINDOW", root.destroy)
    ed.bind("<Destroy>", lambda e: root.destroy() if e.widget is ed else None)
    ed.lift()
    ed.focus_force()
    root.mainloop()
    return 0


def _message(root, text):
    from tkinter import messagebox
    messagebox.showerror("Auto Clipper", text, parent=root)
