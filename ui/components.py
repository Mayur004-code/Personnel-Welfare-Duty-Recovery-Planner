"""Reusable widgets, so every screen has the same look and behaviour."""
from __future__ import annotations

import calendar
import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from tkinter import filedialog, messagebox, ttk
from typing import Any

import customtkinter as ctk
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

from core.errors import AppError
from modules.filters import ReportFilter, build_filter
from ui import theme


# ------------------------------------------------------------------- simple factories
def primary_button(parent, text: str, command, **kwargs) -> ctk.CTkButton:
    return ctk.CTkButton(parent, text=text, command=command, fg_color=theme.ACCENT, hover_color=theme.ACCENT_HOVER,
                         text_color="#ffffff", font=theme.F_LABEL, corner_radius=theme.CORNER,
                         height=theme.CONTROL_HEIGHT, **kwargs)


def secondary_button(parent, text: str, command, **kwargs) -> ctk.CTkButton:
    return ctk.CTkButton(parent, text=text, command=command, fg_color=theme.CONTROL, hover_color=theme.CONTROL_HOVER,
                         text_color=theme.INK, text_color_disabled=theme.INK_MUTED, font=theme.F_LABEL,
                         corner_radius=theme.CORNER, height=theme.CONTROL_HEIGHT, **kwargs)


def danger_button(parent, text: str, command, **kwargs) -> ctk.CTkButton:
    return ctk.CTkButton(parent, text=text, command=command, fg_color=theme.DANGER, hover_color=theme.DANGER_HOVER,
                         text_color="#ffffff", font=theme.F_LABEL, corner_radius=theme.CORNER,
                         height=theme.CONTROL_HEIGHT, **kwargs)


def entry(parent, placeholder: str = "", show: str = "", width: int = 200, **kwargs) -> ctk.CTkEntry:
    return ctk.CTkEntry(parent, placeholder_text=placeholder, show=show or None, width=width,
                        height=theme.CONTROL_HEIGHT, font=theme.F_BODY, fg_color=theme.FIELD,
                        border_color=theme.FIELD_BORDER, border_width=2, text_color=theme.INK,
                        placeholder_text_color=theme.INK_MUTED, corner_radius=theme.CORNER, **kwargs)


def option_menu(parent, values: list[str], command=None, width: int = 160, **kwargs) -> ctk.CTkOptionMenu:
    return ctk.CTkOptionMenu(parent, values=values, command=command, width=width, height=theme.CONTROL_HEIGHT,
                             font=theme.F_BODY, dropdown_font=theme.F_BODY, fg_color=theme.CONTROL,
                             button_color=theme.CONTROL_HOVER, button_hover_color=theme.FIELD_BORDER,
                             text_color=theme.INK, dropdown_fg_color=theme.CARD, dropdown_text_color=theme.INK,
                             dropdown_hover_color=theme.ACCENT_SOFT, corner_radius=theme.CORNER,
                             dynamic_resizing=False, **kwargs)


def text_box(parent, height: int = 70, width: int = 200) -> ctk.CTkTextbox:
    return ctk.CTkTextbox(parent, height=height, width=width, font=theme.F_BODY, fg_color=theme.FIELD,
                          border_color=theme.FIELD_BORDER, border_width=2, text_color=theme.INK,
                          corner_radius=theme.CORNER)


def label(parent, text: str, font=None, color: str = theme.INK, **kwargs) -> ctk.CTkLabel:
    return ctk.CTkLabel(parent, text=text, font=font or theme.F_BODY, text_color=color, **kwargs)


class WrappingLabel(ctk.CTkFrame):
    """Multi-line text that re-wraps to the available width, so it is never cut off.

    The width comes from this outer frame, whose size is set by the layout. Measuring
    the label itself would loop forever, because wrapping changes the label's own width.
    """

    def __init__(self, parent, text: str = "", font=None, color: str = theme.INK_SECONDARY):
        super().__init__(parent, fg_color="transparent", height=1)
        self._text_label = ctk.CTkLabel(self, text=text, font=font or theme.F_SMALL, text_color=color,
                                        anchor="w", justify="left", height=1)
        self._text_label.pack(fill="x")
        self._wrap_width = 0
        self.bind("<Configure>", self._rewrap)

    def _rewrap(self, event) -> None:
        width = max(120, int(event.width / theme.window_scale(self)) - 6)
        if width != self._wrap_width:
            self._wrap_width = width
            self._text_label.configure(wraplength=width)

    def set_text(self, text: str) -> None:
        self._text_label.configure(text=text)

    def get_text(self) -> str:
        return self._text_label.cget("text")


def wrapping_label(parent, text: str = "", font=None, color: str = theme.INK_SECONDARY) -> WrappingLabel:
    return WrappingLabel(parent, text, font, color)


def set_entry(widget: ctk.CTkEntry, value: object) -> None:
    widget.delete(0, "end")
    text = "" if value is None else str(value)
    if text:
        widget.insert(0, text)


def field(parent, title: str) -> ctk.CTkFrame:
    """A labelled block. Add the input widget to the returned frame with pack()."""
    frame = ctk.CTkFrame(parent, fg_color="transparent")
    label(frame, title, theme.F_LABEL, theme.INK_SECONDARY, anchor="w", height=20).pack(fill="x", pady=(0, 3))
    return frame


def add_hint(frame: ctk.CTkFrame, text: str, wraplength: int = 420) -> ctk.CTkLabel:
    hint = label(frame, text, theme.F_SMALL, theme.INK_MUTED, anchor="w", justify="left", wraplength=wraplength)
    hint.pack(fill="x", pady=(2, 0))
    return hint


def card(parent, **kwargs) -> ctk.CTkFrame:
    return ctk.CTkFrame(parent, fg_color=theme.CARD, border_color=theme.BORDER, border_width=1,
                        corner_radius=10, **kwargs)


def tab_view(parent, names: list[str]) -> ctk.CTkTabview:
    tabs = ctk.CTkTabview(parent, fg_color=theme.CARD, border_color=theme.BORDER, border_width=1, corner_radius=10,
                          segmented_button_fg_color=theme.CONTROL, segmented_button_selected_color=theme.SELECTED,
                          segmented_button_selected_hover_color=theme.SELECTED,
                          segmented_button_unselected_color=theme.CONTROL,
                          segmented_button_unselected_hover_color=theme.CONTROL_HOVER,
                          text_color=theme.INK, anchor="w")
    tabs._segmented_button.configure(font=theme.F_LABEL)
    for name in names:
        tabs.add(name)
    return tabs


def rating_selector(parent, command=None) -> ctk.CTkSegmentedButton:
    """Five buttons for a 1-5 rating. Starts unselected so nothing is answered by accident."""
    selector = ctk.CTkSegmentedButton(
        parent, values=["1", "2", "3", "4", "5"], font=theme.F_H3, height=theme.CONTROL_HEIGHT, width=230,
        fg_color=theme.CONTROL, selected_color=theme.SELECTED, selected_hover_color=theme.SELECTED,
        unselected_color=theme.CONTROL, unselected_hover_color=theme.CONTROL_HOVER, text_color=theme.INK,
        corner_radius=theme.CORNER, command=command,
    )
    selector.set("")
    return selector


def fmt_datetime(value: str | None) -> str:
    return value[:16].replace("T", " ") if value else "-"


def fmt_yes(value: object) -> str:
    return "⚠ Yes" if value else "No"


# ------------------------------------------------------------------- message dialogs
def confirm(title: str, message: str) -> bool:
    return messagebox.askyesno(title, message, icon="warning")


def show_info(title: str, message: str) -> None:
    messagebox.showinfo(title, message)


def show_error(title: str, message: str) -> None:
    messagebox.showerror(title, message)


def ask_save_path(**kwargs) -> str:
    return filedialog.asksaveasfilename(**kwargs) or ""


def ask_open_path(**kwargs) -> str:
    return filedialog.askopenfilename(**kwargs) or ""


# -------------------------------------------------------------------------- banners
class Banner(ctk.CTkFrame):
    """Inline success, warning, error or info message. Hidden until shown."""

    def __init__(self, parent, **kwargs):
        super().__init__(parent, corner_radius=theme.CORNER, **kwargs)
        self._icon = ctk.CTkLabel(self, text="", font=(theme.FONT_FAMILY, 14, "bold"), width=22)
        self._icon.pack(side="left", padx=(10, 2), pady=6)
        self._text = ctk.CTkLabel(self, text="", font=theme.F_BODY, anchor="w", justify="left")
        self._text.pack(side="left", fill="x", expand=True, padx=(2, 10), pady=6)
        self.bind("<Configure>", self._rewrap)
        self._pack_options: dict | None = None
        self.kind = ""
        self.message = ""

    def _rewrap(self, event) -> None:
        scale = theme.window_scale(self)
        self._text.configure(wraplength=max(200, int(event.width / scale) - 60))

    def place_with(self, **pack_options) -> Banner:
        """Remember where this banner belongs; it appears there when shown."""
        self._pack_options = pack_options
        return self

    def show(self, kind: str, message: str) -> None:
        background, foreground, icon = theme.STATUS[kind]
        self.kind, self.message = kind, message
        self.configure(fg_color=background)
        self._icon.configure(text=icon, text_color=foreground, fg_color=background)
        self._text.configure(text=message, text_color=foreground, fg_color=background)
        if self._pack_options is not None:
            self.pack(**self._pack_options)

    def hide(self) -> None:
        self.kind, self.message = "", ""
        self.pack_forget()


# -------------------------------------------------------------------------- stat tile
class StatTile(ctk.CTkFrame):
    def __init__(self, parent, title: str):
        super().__init__(parent, fg_color=theme.CARD, border_color=theme.BORDER, border_width=1, corner_radius=10)
        label(self, title, theme.F_SMALL, theme.INK_SECONDARY, anchor="w").pack(fill="x", padx=14, pady=(10, 0))
        self.value = label(self, "-", theme.F_STAT, theme.INK, anchor="w")
        self.value.pack(fill="x", padx=14)
        self.note = label(self, " ", theme.F_SMALL, theme.INK_MUTED, anchor="w")
        self.note.pack(fill="x", padx=14, pady=(0, 10))

    def set(self, value: object, note: str = " ") -> None:
        self.value.configure(text=str(value))
        self.note.configure(text=note or " ")


# ------------------------------------------------------------------------- data table
@dataclass(frozen=True)
class Column:
    key: str
    title: str
    width: int = 120
    anchor: str = "w"
    fmt: Callable[[Any], str] | None = None
    stretch: bool = False


class DataTable(ctk.CTkFrame):
    """Scrollable, sortable table with an empty state."""

    def __init__(self, parent, columns: list[Column], height: int = 10, selectmode: str = "browse",
                 on_select: Callable | None = None, on_activate: Callable | None = None,
                 empty_text: str = "No records to show."):
        super().__init__(parent, fg_color=theme.CARD, corner_radius=0)
        self.columns = columns
        self.empty_text = empty_text
        self.on_select = on_select
        self.on_activate = on_activate
        self.rows: dict[str, dict] = {}
        self._sort_state: tuple[str, bool] | None = None
        scale = theme.window_scale(parent)

        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(self, columns=[c.key for c in columns], show="headings", style="App.Treeview",
                                 height=height, selectmode=selectmode)
        for column in columns:
            self.tree.heading(column.key, text=column.title, anchor=column.anchor,
                              command=lambda key=column.key: self._sort_by(key))
            self.tree.column(column.key, width=int(column.width * scale), minwidth=int(50 * scale),
                             anchor=column.anchor, stretch=column.stretch)
        self.tree.tag_configure("flag", background="#fdf6e3")
        self.tree.tag_configure("muted", foreground=theme.INK_MUTED)
        self.tree.tag_configure("odd", background="#fafbfc")
        self.tree.grid(row=0, column=0, sticky="nsew")
        vertical = ctk.CTkScrollbar(self, command=self.tree.yview, fg_color="transparent",
                                    button_color=theme.FIELD_BORDER, button_hover_color=theme.INK_MUTED)
        vertical.grid(row=0, column=1, sticky="ns")
        self._horizontal = ctk.CTkScrollbar(self, command=self.tree.xview, orientation="horizontal", fg_color="transparent",
                                            button_color=theme.FIELD_BORDER, button_hover_color=theme.INK_MUTED)
        self._horizontal.grid(row=1, column=0, sticky="ew")
        self.tree.configure(yscrollcommand=vertical.set, xscrollcommand=self._set_horizontal)
        self._empty = label(self, empty_text, theme.F_BODY, theme.INK_MUTED, fg_color=theme.CARD)
        self.tree.bind("<<TreeviewSelect>>", self._selected)
        self.tree.bind("<Double-1>", self._activated)
        self.tree.bind("<Return>", self._activated)

    def _set_horizontal(self, first: str, last: str) -> None:
        """Show the horizontal scrollbar only when the columns do not fit."""
        if float(first) <= 0 and float(last) >= 1:
            self._horizontal.grid_remove()
        else:
            self._horizontal.grid()
        self._horizontal.set(first, last)

    def _cell(self, column: Column, row: dict) -> str:
        value = row.get(column.key)
        if column.fmt is not None:
            return column.fmt(value)
        return "" if value is None else str(value)

    def set_rows(self, rows: list[dict], empty_text: str | None = None) -> None:
        self.tree.delete(*self.tree.get_children())
        self.rows = {}
        for index, row in enumerate(rows):
            tags = [row["_tag"]] if row.get("_tag") else (["odd"] if index % 2 else [])
            iid = self.tree.insert("", "end", values=[self._cell(c, row) for c in self.columns], tags=tags)
            self.rows[iid] = row
        if rows:
            self._empty.place_forget()
        else:
            self._empty.configure(text=empty_text or self.empty_text)
            self._empty.place(relx=0.5, rely=0.55, anchor="center")
        if self.on_select:
            self.on_select()

    def selected(self) -> dict | None:
        chosen = self.tree.selection()
        return self.rows.get(chosen[0]) if chosen else None

    def selected_all(self) -> list[dict]:
        return [self.rows[iid] for iid in self.tree.selection() if iid in self.rows]

    def select_first(self) -> None:
        children = self.tree.get_children()
        if children:
            self.tree.selection_set(children[0])

    def select_index(self, index: int) -> None:
        children = self.tree.get_children()
        if index < len(children):
            self.tree.selection_set(children[index])

    def _selected(self, _event=None) -> None:
        if self.on_select:
            self.on_select()

    def _activated(self, event=None) -> None:
        if event is not None and event.type == tk.EventType.ButtonPress:
            if self.tree.identify_region(event.x, event.y) != "cell":
                return
        if self.on_activate and self.selected():
            self.on_activate()

    def _sort_by(self, key: str) -> None:
        descending = self._sort_state == (key, False)
        self._sort_state = (key, descending)

        def sort_key(iid: str):
            value = self.rows[iid].get(key)
            return (value is None or value == "", str(value).lower() if isinstance(value, str) else value)

        ordered = sorted(self.tree.get_children(), key=lambda iid: _safe_key(sort_key(iid)), reverse=descending)
        for position, iid in enumerate(ordered):
            self.tree.move(iid, "", position)
        for column in self.columns:
            arrow = (" ▼" if descending else " ▲") if column.key == key else ""
            self.tree.heading(column.key, text=column.title + arrow)


def _safe_key(pair: tuple) -> tuple:
    """Blanks sort last; mixed value types compare as text instead of raising."""
    missing, value = pair
    if isinstance(value, bool):
        return (missing, 0, int(value), "")
    if isinstance(value, (int, float)):
        return (missing, 0, value, "")
    return (missing, 1, 0, "" if value is None else str(value))


# ------------------------------------------------------------------------- date field
class DateField(ctk.CTkFrame):
    """Date entry (YYYY-MM-DD) with a calendar pop-up."""

    def __init__(self, parent, initial: object = "", width: int = 130, on_change: Callable | None = None):
        super().__init__(parent, fg_color="transparent")
        self.on_change = on_change
        self.entry = entry(self, "YYYY-MM-DD", width=width - 38)
        self.entry.pack(side="left", fill="x", expand=True)
        self.button = ctk.CTkButton(self, text="", font=theme.F_ICON, width=34, height=theme.CONTROL_HEIGHT,
                                    fg_color=theme.CONTROL, hover_color=theme.CONTROL_HOVER, text_color=theme.INK,
                                    corner_radius=theme.CORNER, command=self.open_calendar)
        self.button.pack(side="left", padx=(4, 0))
        if on_change:
            self.entry.bind("<KeyRelease>", lambda _e: on_change())
        self.set(initial)

    def get(self) -> str:
        return self.entry.get().strip()

    def set(self, value: object) -> None:
        set_entry(self.entry, value.isoformat() if isinstance(value, date) else value)
        if self.on_change:
            self.on_change()

    def open_calendar(self) -> None:
        try:
            current = date.fromisoformat(self.get())
        except ValueError:
            current = date.today()
        CalendarPopup(self, current, self.set)


class CalendarPopup(tk.Toplevel):
    def __init__(self, owner: DateField, current: date, on_pick: Callable[[date], None]):
        super().__init__(owner, background=theme.BORDER, padx=1, pady=1)
        self.overrideredirect(True)
        self.on_pick = on_pick
        self.shown = current.replace(day=1)
        self.today = date.today()
        self.previous_grab = owner.grab_current()
        self.scale = theme.window_scale(owner)
        self.inner = tk.Frame(self, background=theme.CARD)
        self.inner.pack(fill="both", expand=True)
        self._draw()
        self.update_idletasks()
        self.geometry(f"+{owner.winfo_rootx()}+{owner.winfo_rooty() + owner.winfo_height() + 2}")
        self.bind("<Escape>", lambda _e: self.close())
        self.bind("<Button-1>", self._maybe_close)
        self.grab_set()
        self.focus_force()

    def _font(self, weight: str = "normal") -> tuple:
        return (theme.FONT_FAMILY, -int(12 * self.scale), weight)

    def _maybe_close(self, event) -> None:
        inside = (self.winfo_rootx() <= event.x_root <= self.winfo_rootx() + self.winfo_width()
                  and self.winfo_rooty() <= event.y_root <= self.winfo_rooty() + self.winfo_height())
        if not inside:
            self.close()

    def close(self) -> None:
        self.grab_release()
        previous = self.previous_grab
        self.destroy()
        if previous is not None and previous.winfo_exists():
            previous.grab_set()

    def _move(self, months: int) -> None:
        index = self.shown.year * 12 + self.shown.month - 1 + months
        self.shown = date(index // 12, index % 12 + 1, 1)
        self._draw()

    def _pick(self, day: date) -> None:
        self.close()
        self.on_pick(day)

    def _draw(self) -> None:
        for child in self.inner.winfo_children():
            child.destroy()

        def nav(text, command, column):
            tk.Button(self.inner, text=text, command=command, relief="flat", background=theme.CARD,
                      foreground=theme.INK, activebackground=theme.CONTROL, font=self._font("bold"),
                      borderwidth=0, cursor="hand2").grid(row=0, column=column, sticky="nsew", padx=1, pady=2)

        nav("◀", lambda: self._move(-1), 0)
        tk.Label(self.inner, text=self.shown.strftime("%B %Y"), background=theme.CARD, foreground=theme.INK,
                 font=self._font("bold")).grid(row=0, column=1, columnspan=5, sticky="nsew")
        nav("▶", lambda: self._move(1), 6)
        for column, name in enumerate(("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")):
            tk.Label(self.inner, text=name, background=theme.CARD, foreground=theme.INK_MUTED,
                     font=self._font(), width=4).grid(row=1, column=column, pady=(2, 2))
        for row, week in enumerate(calendar.Calendar().monthdatescalendar(self.shown.year, self.shown.month), start=2):
            for column, day in enumerate(week):
                in_month = day.month == self.shown.month
                is_today = day == self.today
                tk.Button(
                    self.inner, text=str(day.day), command=lambda chosen=day: self._pick(chosen), relief="flat",
                    borderwidth=0, cursor="hand2", font=self._font("bold" if is_today else "normal"),
                    background=theme.ACCENT_SOFT if is_today else theme.CARD,
                    foreground=theme.INK if in_month else theme.INK_MUTED, activebackground=theme.CONTROL,
                ).grid(row=row, column=column, sticky="nsew", padx=1, pady=1)


# ------------------------------------------------------------------- personnel search
class PersonnelPicker(ctk.CTkFrame):
    """Find a person by Personnel ID, with live suggestions and a confirmation line."""

    def __init__(self, parent, app, width: int = 220, on_change: Callable | None = None, active_only: bool = True):
        super().__init__(parent, fg_color="transparent")
        self.app = app
        self.on_change = on_change
        self.active_only = active_only
        self.combo = ctk.CTkComboBox(
            self, width=width, height=theme.CONTROL_HEIGHT, values=[], font=theme.F_BODY,
            dropdown_font=theme.F_BODY, fg_color=theme.FIELD, border_color=theme.FIELD_BORDER, border_width=2,
            button_color=theme.CONTROL_HOVER, button_hover_color=theme.FIELD_BORDER, text_color=theme.INK,
            dropdown_fg_color=theme.CARD, dropdown_text_color=theme.INK, dropdown_hover_color=theme.ACCENT_SOFT,
            corner_radius=theme.CORNER, command=lambda _value: self._lookup(),
        )
        self.combo.pack(fill="x")
        self.combo.set("")
        self.combo.bind("<KeyRelease>", lambda _e: self._lookup())
        self.status = label(self, "Type a Personnel ID, for example P-1001", theme.F_SMALL, theme.INK_MUTED,
                            anchor="w", height=20)
        self.status.pack(fill="x", pady=(2, 0))
        self.found: dict | None = None
        self._refresh_values("")

    def _refresh_values(self, text: str) -> None:
        try:
            self.combo.configure(values=self.app.services.personnel.find_codes(
                self.app.session, text, active_only=self.active_only))
        except AppError:
            self.combo.configure(values=[])

    def _lookup(self) -> None:
        text = self.get()
        self._refresh_values(text)
        self.found = None
        if not text:
            self.status.configure(text="Type a Personnel ID, for example P-1001", text_color=theme.INK_MUTED)
        else:
            try:
                person = self.app.services.personnel.get(self.app.session, text)
                if self.active_only and not person["is_active"]:
                    self.status.configure(text="⚠ This person is inactive", text_color=theme.STATUS["warning"][1])
                else:
                    self.found = person
                    details = " · ".join(part for part in (person["rank"], person["unit"]) if part)
                    self.status.configure(text=f"✓ {details or 'Record found'}", text_color=theme.STATUS["success"][1])
            except AppError:
                self.status.configure(text="No matching record yet", text_color=theme.INK_MUTED)
        if self.on_change:
            self.on_change()

    def get(self) -> str:
        return self.combo.get().strip().upper()

    def set(self, code: str) -> None:
        self.combo.set(code)
        self._lookup()

    def clear(self) -> None:
        self.set("")

    def lock(self) -> None:
        self.combo.configure(state="disabled")


# ------------------------------------------------------------------------- filter bar
ALL = "All"
PERIOD_ALL = "All dates"
PERIOD_RANGE = "Date range"
PERIOD_WEEK = "Week"
PERIOD_MONTH = "Month"


def recent_weeks(count: int = 52, today: date | None = None) -> dict[str, tuple[date, date]]:
    """Label to date range, newest first, for the week selector."""
    monday = (today or date.today())
    monday -= timedelta(days=monday.weekday())
    weeks = {}
    for _ in range(count):
        year, week, _day = monday.isocalendar()
        weeks[f"{year}-W{week:02d} ({monday.strftime('%d %b')})"] = (monday, monday + timedelta(days=6))
        monday -= timedelta(days=7)
    return weeks


def recent_months(count: int = 24, today: date | None = None) -> dict[str, tuple[date, date]]:
    current = (today or date.today()).replace(day=1)
    months = {}
    for _ in range(count):
        last_day = calendar.monthrange(current.year, current.month)[1]
        months[current.strftime("%B %Y")] = (current, current.replace(day=last_day))
        current = (current - timedelta(days=1)).replace(day=1)
    return months


class FilterBar(ctk.CTkFrame):
    """One row of filters above everything it controls."""

    def __init__(self, parent, app, on_apply: Callable[[], None], duty_types: bool = False, source: bool = False,
                 personnel: bool = True, default_period: str = PERIOD_ALL):
        super().__init__(parent, fg_color=theme.CARD, border_color=theme.BORDER, border_width=1, corner_radius=10)
        self.app = app
        self.on_apply = on_apply
        self.default_period = default_period
        self.weeks = recent_weeks()
        self.months = recent_months()
        self.row_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.row_frame.pack(fill="x", padx=12, pady=10)

        self.personnel_entry = None
        if personnel:
            block = self._block("Personnel ID")
            self.personnel_entry = entry(block, "All", width=110)
            self.personnel_entry.pack()
            self.personnel_entry.bind("<Return>", lambda _e: self.on_apply())

        block = self._block("Period")
        self.period = option_menu(block, [PERIOD_ALL, PERIOD_RANGE, PERIOD_WEEK, PERIOD_MONTH],
                                  command=lambda _v: self._show_period_inputs(), width=115)
        self.period.pack()

        self.from_block = self._block("From")
        self.from_date = DateField(self.from_block, width=150)
        self.from_date.pack()
        self.to_block = self._block("To")
        self.to_date = DateField(self.to_block, width=150)
        self.to_date.pack()
        self.week_block = self._block("Week")
        self.week = option_menu(self.week_block, list(self.weeks), width=185)
        self.week.pack()
        self.month_block = self._block("Month")
        self.month = option_menu(self.month_block, list(self.months), width=165)
        self.month.pack()

        self.duty_menu = None
        if duty_types:
            block = self._block("Duty type")
            types = app.services.settings.get("duty_types")
            self.duty_menu = option_menu(block, [ALL, *types], width=150)
            self.duty_menu.pack()
        self.source_menu = None
        if source:
            block = self._block("Source")
            self.source_menu = option_menu(block, [ALL, "Google Form", "Paper"], width=125)
            self.source_menu.pack()

        self.buttons = ctk.CTkFrame(self.row_frame, fg_color="transparent")
        self.buttons.pack(side="right", anchor="s")
        self.apply_button = primary_button(self.buttons, "Apply", self.on_apply, width=76)
        self.apply_button.pack(side="left", padx=(8, 0))
        self.reset_button = secondary_button(self.buttons, "Reset", self.reset, width=68)
        self.reset_button.pack(side="left", padx=(6, 0))

        self.period.set(default_period)
        self._show_period_inputs()

    def _block(self, title: str) -> ctk.CTkFrame:
        block = field(self.row_frame, title)
        block.pack(side="left", padx=(0, 10), anchor="s")
        return block

    def _show_period_inputs(self) -> None:
        for block in (self.from_block, self.to_block, self.week_block, self.month_block):
            block.pack_forget()
        anchor_after = self.period.master
        mode = self.period.get()
        if mode == PERIOD_RANGE:
            self.from_block.pack(side="left", padx=(0, 10), anchor="s", after=anchor_after)
            self.to_block.pack(side="left", padx=(0, 10), anchor="s", after=self.from_block)
        elif mode == PERIOD_WEEK:
            self.week_block.pack(side="left", padx=(0, 10), anchor="s", after=anchor_after)
        elif mode == PERIOD_MONTH:
            self.month_block.pack(side="left", padx=(0, 10), anchor="s", after=anchor_after)

    def reset(self) -> None:
        if self.personnel_entry is not None:
            set_entry(self.personnel_entry, "")
        self.period.set(self.default_period)
        self.from_date.set("")
        self.to_date.set("")
        if self.duty_menu is not None:
            self.duty_menu.set(ALL)
        if self.source_menu is not None:
            self.source_menu.set(ALL)
        self._show_period_inputs()
        self.on_apply()

    def _period_dates(self) -> tuple[object, object]:
        mode = self.period.get()
        if mode == PERIOD_RANGE:
            return self.from_date.get(), self.to_date.get()
        if mode == PERIOD_WEEK:
            return self.weeks[self.week.get()]
        if mode == PERIOD_MONTH:
            return self.months[self.month.get()]
        return None, None

    def get_filter(self) -> ReportFilter:
        """Read the controls. Raises ValidationError if a value is not valid."""
        start, end = self._period_dates()
        return build_filter(
            personnel_code=self.personnel_entry.get() if self.personnel_entry is not None else "",
            start=start,
            end=end,
            duty_type="" if self.duty_menu is None or self.duty_menu.get() == ALL else self.duty_menu.get(),
            source="" if self.source_menu is None or self.source_menu.get() == ALL else self.source_menu.get(),
        )


# ------------------------------------------------------------------------ chart panel
class ChartPanel(ctk.CTkFrame):
    """A card holding one Matplotlib figure, with a tooltip and an empty state."""

    def __init__(self, parent, title: str, height: int = 270, empty_text: str = "No data for this selection."):
        super().__init__(parent, fg_color=theme.CARD, border_color=theme.BORDER, border_width=1, corner_radius=10)
        self.chart_height = height
        self.empty_text = empty_text
        self.title_label = label(self, title, theme.F_H3, anchor="w")
        self.title_label.pack(fill="x", padx=14, pady=(10, 2))
        self.area = ctk.CTkFrame(self, fg_color=theme.CARD, height=height)
        self.area.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.area.pack_propagate(False)
        self.canvas = None
        self.figure = None
        self._empty = None

    def show(self, figure) -> None:
        self._clear()
        self.figure = figure
        if figure is None:
            self._empty = label(self.area, self.empty_text, theme.F_BODY, theme.INK_MUTED)
            self._empty.pack(expand=True)
            return
        figure.set_dpi(100 * theme.window_scale(self))
        self.canvas = FigureCanvasTkAgg(figure, master=self.area)
        self.canvas.get_tk_widget().configure(background=theme.CARD, highlightthickness=0)
        self.canvas.get_tk_widget().pack(fill="both", expand=True)
        self.canvas.draw_idle()
        self._attach_hover(figure)

    def _clear(self) -> None:
        if self.canvas is not None:
            self.canvas.get_tk_widget().destroy()
            self.canvas = None
        if self._empty is not None:
            self._empty.destroy()
            self._empty = None
        self.figure = None

    def _attach_hover(self, figure) -> None:
        points = getattr(figure, "hover_points", [])
        if not points:
            return
        ax = figure.axes[0]
        note = ax.annotate("", xy=(0, 0), xytext=(10, 10), textcoords="offset points", fontsize=8.5,
                           color="#ffffff", zorder=10, annotation_clip=False,
                           bbox={"boxstyle": "round,pad=0.45", "fc": theme.INK, "ec": "none"})
        note.set_visible(False)
        canvas = self.canvas
        reach = 24 * theme.window_scale(self)

        def on_move(event) -> None:
            nearest, distance = None, reach
            if event.inaxes is ax:
                for point in points:
                    px, py = ax.transData.transform((point.x, point.y))
                    gap = ((px - event.x) ** 2 + (py - event.y) ** 2) ** 0.5
                    if gap < distance:
                        nearest, distance = point, gap
            if nearest is None:
                if note.get_visible():
                    note.set_visible(False)
                    canvas.draw_idle()
                return
            note.xy = (nearest.x, nearest.y)
            note.set_text(nearest.text)
            # Keep the tooltip inside the plot near the right and top edges.
            bounds = ax.get_window_extent()
            near_right = event.x > bounds.x0 + bounds.width * 0.65
            near_top = event.y > bounds.y0 + bounds.height * 0.6
            note.set_position((-10 if near_right else 10, -10 if near_top else 10))
            note.set_ha("right" if near_right else "left")
            note.set_va("top" if near_top else "bottom")
            note.set_visible(True)
            canvas.draw_idle()

        canvas.mpl_connect("motion_notify_event", on_move)


# ------------------------------------------------------------------------ modal dialog
class Dialog(ctk.CTkToplevel):
    """Modal form window: header, inline message area, content and action buttons."""

    def __init__(self, parent, title: str, width: int = 480, *, modal: bool = True,
                 resizable: bool = False, auto_activate: bool = True):
        self._dialog_destroyed = False
        self._activation_timer = self._icon_timer = None
        self._modal = modal
        super().__init__(parent)
        self.title(title)
        self.configure(fg_color=theme.CARD)
        self.resizable(resizable, resizable)
        self.owner = parent.winfo_toplevel()
        self.transient(self.owner)
        label(self, title, theme.F_H2, anchor="w").pack(fill="x", padx=22, pady=(16, 6))
        self.content = ctk.CTkFrame(self, fg_color="transparent", width=width)
        self.content.pack(fill="both", expand=True, padx=22, pady=(2, 4))
        self.banner = Banner(self).place_with(fill="x", padx=22, pady=(0, 8), before=self.content)
        self.content.grid_columnconfigure(0, minsize=int(width))
        self.actions = ctk.CTkFrame(self, fg_color="transparent")
        self.actions.pack(fill="x", padx=22, pady=(10, 18))
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda _e: self.close())
        if auto_activate:
            self._activation_timer = self.after(60, self._activate)
        # CustomTkinter sets its own icon on new windows after 200 ms, so ours goes on afterwards.
        self._icon_timer = self.after(260, lambda: self.winfo_exists() and theme.apply_window_icon(self))

    def _activate(self) -> None:
        self._activation_timer = None
        if not self.winfo_exists():
            return
        self.center()
        self.lift()
        try:
            if self._modal:
                self.grab_set()
            self.focus_force()
        except tk.TclError:
            self._activation_timer = self.after(60, self._activate)

    def center(self) -> None:
        self.update_idletasks()
        owner = self.owner
        x = owner.winfo_rootx() + max(0, (owner.winfo_width() - self.winfo_reqwidth()) // 2)
        y = owner.winfo_rooty() + max(0, (owner.winfo_height() - self.winfo_reqheight()) // 3)
        self.geometry(f"+{x}+{y}")

    def close(self) -> None:
        self.destroy()

    def destroy(self) -> None:
        """Cancel owned callbacks and release only a grab belonging to this dialog."""
        if self._dialog_destroyed:
            return
        self._dialog_destroyed = True
        for timer in (self._activation_timer, self._icon_timer):
            if timer is not None:
                try:
                    self.after_cancel(timer)
                except tk.TclError:
                    pass
        try:
            current = self.grab_current()
            if current is not None and current.winfo_toplevel() is self:
                current.grab_release()
        except (tk.TclError, KeyError):
            pass
        super().destroy()

    def show_error(self, error: Exception | str) -> None:
        self.banner.show("error", str(error))

    def attempt(self, action: Callable[[], Any]) -> bool:
        """Run an action and show readable errors in this dialog."""
        try:
            action()
            return True
        except AppError as error:
            self.show_error(error)
            return False
