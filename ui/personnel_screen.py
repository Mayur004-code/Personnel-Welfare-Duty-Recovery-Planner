"""Personnel records: search, add, edit, activate/deactivate, CSV import and history."""
from __future__ import annotations

import customtkinter as ctk

from authentication.permissions import Permission
from modules import calculations as calc
from modules.filters import ReportFilter
from modules.personnel import HIDDEN_NAME
from ui import theme
from ui.base_screen import Screen
from ui.components import (
    Column, DataTable, Dialog, ask_open_path, card, confirm, entry, field, fmt_datetime, fmt_yes, label,
    primary_button, secondary_button, set_entry, tab_view,
)


class PersonnelDialog(Dialog):
    def __init__(self, parent, screen, existing: dict | None = None):
        super().__init__(parent, "Edit personnel record" if existing else "Add personnel", width=420)
        self.screen = screen
        self.existing = existing
        self.can_see_names = screen.can(Permission.PERSONNEL_VIEW_NAMES)
        row = 0

        def add(title: str, placeholder: str = "") -> ctk.CTkEntry:
            nonlocal row
            block = field(self.content, title)
            block.grid(row=row, column=0, sticky="ew", pady=(0, 10))
            row += 1
            widget = entry(block, placeholder)
            widget.pack(fill="x")
            return widget

        self.code = add("Personnel ID", "For example P-1001")
        self.name = add("Name (optional)", "Leave blank if not needed") if self.can_see_names else None
        self.rank = add("Rank (optional)")
        self.unit = add("Unit (optional)", "General unit name only")
        if existing:
            set_entry(self.code, existing["personnel_code"])
            self.code.configure(state="disabled", fg_color=theme.CONTROL)
            if self.name is not None:
                set_entry(self.name, existing["display_name"])
            set_entry(self.rank, existing["rank"])
            set_entry(self.unit, existing["unit"])
        self.save_button = primary_button(self.actions, "Save", self.save, width=110)
        self.save_button.pack(side="right")
        secondary_button(self.actions, "Cancel", self.close, width=90).pack(side="right", padx=(0, 8))

    def save(self) -> None:
        name = self.name.get() if self.name is not None else HIDDEN_NAME
        service = self.screen.services.personnel
        session = self.screen.session
        if self.existing:
            action = lambda: service.update(session, self.existing["personnel_code"], name, self.rank.get(), self.unit.get())
            message = f"Saved changes to {self.existing['personnel_code']}."
        else:
            action = lambda: service.create(session, self.code.get(), "" if name == HIDDEN_NAME else name,
                                            self.rank.get(), self.unit.get())
            message = "Personnel record added."
        if self.attempt(action):
            self.close()
            self.screen.refresh()
            self.screen.banner.show("success", message)


class HistoryDialog(Dialog):
    """One person's duty and wellbeing history."""

    def __init__(self, parent, screen, code: str):
        super().__init__(parent, f"History for {code}", width=860)
        filt = ReportFilter(personnel_code=code)
        tabs = tab_view(self.content, ["Duty history", "Wellbeing history"])
        tabs.grid(row=0, column=0, sticky="nsew")
        self.duty_table = DataTable(tabs.tab("Duty history"), [
            Column("start_at", "Start", 125, fmt=fmt_datetime), Column("end_at", "End", 125, fmt=fmt_datetime),
            Column("duty_type", "Duty type", 130), Column("minutes", "Duration", 85, fmt=calc.format_minutes),
            Column("rest_before_minutes", "Rest before", 95, fmt=calc.format_minutes),
            Column("is_long", "Long duty", 80, fmt=fmt_yes), Column("is_short_rest", "Short rest", 80, fmt=fmt_yes),
        ], height=11, empty_text="No duty recorded for this person.")
        self.duty_table.pack(fill="both", expand=True)
        self.response_table = DataTable(tabs.tab("Wellbeing history"), [
            Column("submitted_at", "Submitted", 125, fmt=fmt_datetime), Column("source", "Source", 95),
            Column("sleep", "Sleep", 60, "center"), Column("fatigue", "Fatigue", 65, "center"),
            Column("stress", "Stress", 60, "center"), Column("energy", "Energy", 60, "center"),
            Column("wellbeing", "Wellbeing", 80, "center"), Column("review_status", "Review", 85),
        ], height=11, empty_text="No responses recorded for this person.")
        self.response_table.pack(fill="both", expand=True)
        if screen.can(Permission.DUTY_VIEW):
            self.duty_table.set_rows(screen.safe(lambda: screen.services.duty.list_records(screen.session, filt), default=[]))
        if screen.can(Permission.WELLBEING_VIEW):
            self.response_table.set_rows(screen.safe(lambda: screen.services.wellbeing.list(screen.session, filt), default=[]))
        primary_button(self.actions, "Close", self.close, width=100).pack(side="right")


class PersonnelScreen(Screen):
    title = "Personnel"
    subtitle = "People are identified by Personnel ID. Only minimal details are kept."

    def build(self) -> None:
        toolbar = ctk.CTkFrame(self.body, fg_color="transparent")
        toolbar.pack(fill="x", pady=(0, 10))
        self.search = entry(toolbar, "Search ID, rank or unit", width=260)
        self.search.pack(side="left")
        self.search.bind("<KeyRelease>", lambda _e: self.refresh())
        self.include_inactive = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(toolbar, text="Show inactive", variable=self.include_inactive, font=theme.F_BODY,
                        text_color=theme.INK, command=self.refresh, checkbox_width=18, checkbox_height=18,
                        corner_radius=4).pack(side="left", padx=12)

        self.can_manage = self.can(Permission.PERSONNEL_MANAGE)
        if self.can_manage:
            self.add_button = primary_button(toolbar, "Add person", self.open_add, width=110)
            self.add_button.pack(side="right")
            self.import_button = secondary_button(toolbar, "Import CSV", self.import_csv, width=100)
            self.import_button.pack(side="right", padx=(0, 8))

        holder = card(self.body)
        holder.pack(fill="both", expand=True)
        columns = [Column("personnel_code", "Personnel ID", 130)]
        if self.can(Permission.PERSONNEL_VIEW_NAMES):
            columns.append(Column("display_name", "Name", 200))
        columns += [
            Column("rank", "Rank", 190), Column("unit", "Unit", 190),
            Column("is_active", "Status", 100, fmt=lambda active: "Active" if active else "Inactive", stretch=True),
        ]
        self.table = DataTable(holder, columns, height=5, on_select=self._selection_changed,
                               on_activate=self.open_history, empty_text="No personnel records match.")
        self.table.pack(fill="both", expand=True, padx=8, pady=8)

        actions = ctk.CTkFrame(self.body, fg_color="transparent")
        actions.pack(fill="x", pady=(10, 0))
        self.history_button = secondary_button(actions, "View history", self.open_history, width=120)
        self.history_button.pack(side="left")
        if self.can_manage:
            self.edit_button = secondary_button(actions, "Edit", self.open_edit, width=90)
            self.edit_button.pack(side="left", padx=(8, 0))
            self.toggle_button = secondary_button(actions, "Deactivate", self.toggle_active, width=110)
            self.toggle_button.pack(side="left", padx=(8, 0))
        self.count_label = label(actions, "", theme.F_SMALL, theme.INK_MUTED)
        self.count_label.pack(side="right")
        self._selection_changed()

    def on_show(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        rows = self.safe(lambda: self.services.personnel.list(
            self.session, self.search.get(), self.include_inactive.get()), default=[])
        for row in rows:
            row["_tag"] = None if row["is_active"] else "muted"
        self.table.set_rows(rows)
        self.count_label.configure(text=f"{len(rows)} record(s)")

    def _selection_changed(self) -> None:
        row = self.table.selected()
        state = "normal" if row else "disabled"
        self.history_button.configure(state=state)
        if self.can_manage:
            self.edit_button.configure(state=state)
            self.toggle_button.configure(state=state, text="Activate" if row and not row["is_active"] else "Deactivate")

    def open_add(self) -> None:
        PersonnelDialog(self, self)

    def open_edit(self) -> None:
        if row := self.table.selected():
            PersonnelDialog(self, self, row)

    def open_history(self) -> None:
        if row := self.table.selected():
            HistoryDialog(self, self, row["personnel_code"])

    def toggle_active(self) -> None:
        row = self.table.selected()
        if not row:
            return
        activate = not row["is_active"]
        code = row["personnel_code"]
        verb = "Activate" if activate else "Deactivate"
        if not confirm(f"{verb} record", f"{verb} {code}? History is kept either way."):
            return
        self.safe(lambda: self.services.personnel.set_active(self.session, code, activate), f"{code} updated.")
        self.refresh()

    def import_csv(self) -> None:
        path = ask_open_path(title="Import personnel CSV", filetypes=[("CSV files", "*.csv")])
        if not path:
            return
        result = self.safe(lambda: self.services.personnel.import_csv(self.session, path))
        if result is None:
            return
        self.refresh()
        message = f"{result.added} added, {result.skipped} already existed, {len(result.errors)} not valid."
        if result.errors:
            shown = "; ".join(result.errors[:3])
            self.banner.show("warning", f"{message} {shown}")
        else:
            self.banner.show("success", message)
