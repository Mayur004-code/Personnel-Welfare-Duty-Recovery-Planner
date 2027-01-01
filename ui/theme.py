"""Colours, fonts and table styling, defined once so every screen matches."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

import customtkinter as ctk
from customtkinter.windows.widgets.scaling import ScalingTracker

from core import config

PAGE = "#f3f5f8"
CARD = "#ffffff"
BORDER = "#dfe4ec"
INK = "#14233a"
INK_SECONDARY = "#46536a"
INK_MUTED = "#6a7588"
ACCENT = "#1f5fbf"
ACCENT_HOVER = "#174c9b"
ACCENT_SOFT = "#e8f0fb"
FIELD = "#ffffff"
FIELD_BORDER = "#c6cedb"
CONTROL = "#eaeef4"
CONTROL_HOVER = "#dde3ec"
SELECTED = "#b4cff5"

SIDEBAR = "#14233a"
SIDEBAR_HOVER = "#1f3350"
SIDEBAR_ACTIVE = "#27436b"
SIDEBAR_TEXT = "#d6deea"
SIDEBAR_MUTED = "#92a1b7"

DANGER = "#b42323"
DANGER_HOVER = "#8f1b1b"

# kind: (background, text, icon glyph). Messages always carry an icon as well as colour.
STATUS = {
    "success": ("#e6f5ea", "#14622d", "✓"),
    "warning": ("#fdf3d9", "#7a5200", "⚠"),
    "error": ("#fce9e9", "#971c1c", "✕"),
    "info": ("#e8f0fb", "#174c9b", "ℹ"),
}

FONT_FAMILY = "Segoe UI"
ICON_FAMILY = "Segoe MDL2 Assets"
F_TITLE = (FONT_FAMILY, 22, "bold")
F_H2 = (FONT_FAMILY, 15, "bold")
F_H3 = (FONT_FAMILY, 13, "bold")
F_BODY = (FONT_FAMILY, 13)
F_SMALL = (FONT_FAMILY, 12)
F_LABEL = (FONT_FAMILY, 12, "bold")
F_STAT = (FONT_FAMILY, 25, "bold")
F_ICON = (ICON_FAMILY, 14)

CORNER = 8
CONTROL_HEIGHT = 34


def window_scale(widget) -> float:
    return ScalingTracker.get_window_scaling(widget.winfo_toplevel())


def apply_window_icon(window) -> None:
    icon = config.source_root() / "assets" / "army_welfare.ico"
    if icon.exists():
        try:
            window.iconbitmap(str(icon))
        except tk.TclError:
            pass  # A missing icon must never stop the application.


def apply_global_theme() -> None:
    ctk.set_appearance_mode("light")
    ctk.set_default_color_theme("blue")


def style_tables(root) -> None:
    """Style ttk.Treeview, which CustomTkinter has no replacement for, to match the UI."""
    scale = window_scale(root)
    style = ttk.Style(root)
    style.theme_use("clam")
    body = (FONT_FAMILY, -int(13 * scale))
    head = (FONT_FAMILY, -int(12 * scale), "bold")
    style.configure("App.Treeview", background=CARD, fieldbackground=CARD, foreground=INK, font=body,
                    rowheight=int(32 * scale), borderwidth=0, relief="flat")
    style.map("App.Treeview", background=[("selected", ACCENT_SOFT)], foreground=[("selected", INK)])
    style.configure("App.Treeview.Heading", background=PAGE, foreground=INK_SECONDARY, font=head,
                    relief="flat", borderwidth=0, padding=(4, int(7 * scale)))
    style.map("App.Treeview.Heading", background=[("active", CONTROL)])
    style.layout("App.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
