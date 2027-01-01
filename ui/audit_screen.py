"""Read-only audit log with search and filters."""
from __future__ import annotations

import customtkinter as ctk

from ui import theme
from ui.base_screen import Screen
from ui.components import (
    ALL, Column, DataTable, DateField, card, entry, field, fmt_datetime, label, option_menu, primary_button,
    secondary_button, set_entry, wrapping_label,
)


class AuditScreen(Screen):
    title = "Audit Log"
    subtitle = "Logins, data entry, corrections, imports, exports and administrative changes. Entries cannot be edited."

    def build(self) -> None:
        bar = card(self.body)
        bar.pack(fill="x", pady=(0, 10))
        row = ctk.CTkFrame(bar, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=10)

        def block(title: str) -> ctk.CTkFrame:
            frame = field(row, title)
            frame.pack(side="left", padx=(0, 10), anchor="s")
            return frame

        self.search = entry(block("Search"), "User, record or detail", width=210)
        self.search.pack()
        self.search.bind("<Return>", lambda _e: self.refresh())
        self.action = option_menu(block("Action"), [ALL], width=240)
        self.action.pack()
        self.outcome = option_menu(block("Result"), [ALL, "SUCCESS", "FAILURE", "DENIED"], width=110)
        self.outcome.pack()
        self.start = DateField(block("From"), width=150)
        self.start.pack()
        self.end = DateField(block("To"), width=150)
        self.end.pack()
        secondary_button(row, "Reset", self.reset, width=68).pack(side="right", anchor="s", padx=(6, 0))
        self.apply_button = primary_button(row, "Apply", self.refresh, width=76)
        self.apply_button.pack(side="right", anchor="s")

        holder = card(self.body)
        holder.pack(fill="both", expand=True)
        self.table = DataTable(holder, [
            Column("occurred_at", "When", 130, fmt=fmt_datetime), Column("actor_username", "User", 105),
            Column("action", "Action", 215), Column("entity_ref", "Record", 130), Column("outcome", "Result", 80),
            Column("details", "Details", 480, stretch=True),
        ], height=5, on_select=self._selection_changed, empty_text="No audit entries match this selection.")
        self.table.pack(fill="both", expand=True, padx=8, pady=(8, 2))
        self.detail = wrapping_label(holder)
        self.detail.pack(fill="x", padx=14, pady=(0, 2))
        self.count_label = label(holder, "", theme.F_SMALL, theme.INK_MUTED, anchor="e")
        self.count_label.pack(fill="x", padx=14, pady=(0, 8))

    def on_show(self) -> None:
        actions = self.safe(lambda: self.services.audit.actions(self.session), default=[])
        self.action.configure(values=[ALL, *actions])
        self.refresh()

    def reset(self) -> None:
        set_entry(self.search, "")
        self.action.set(ALL)
        self.outcome.set(ALL)
        self.start.set("")
        self.end.set("")
        self.refresh()

    def refresh(self) -> None:
        self.banner.hide()
        action = "" if self.action.get() == ALL else self.action.get()
        outcome = "" if self.outcome.get() == ALL else self.outcome.get()
        rows = self.safe(lambda: self.services.audit.search(
            self.session, self.search.get(), action, outcome, self.start.get(), self.end.get()), default=[])
        for row in rows:
            row["_tag"] = "flag" if row["outcome"] != "SUCCESS" else None
        self.table.set_rows(rows)
        self.count_label.configure(text=f"{len(rows)} entries shown (newest first, up to 1000)")

    def _selection_changed(self) -> None:
        row = self.table.selected()
        self.detail.set_text(row["details"] if row else "")
