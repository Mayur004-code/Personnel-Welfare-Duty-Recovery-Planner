"""Duty schedules (planned) and duty records (actual), which share one entry form."""
from __future__ import annotations

from datetime import date

import customtkinter as ctk

from authentication.permissions import Permission
from core import validation
from core.errors import ValidationError
from modules import calculations as calc
from modules.duty_management import SCHEDULE_STATUSES
from ui import theme
from ui.base_screen import Screen
from ui.components import (
    ALL, Column, DataTable, DateField, Dialog, FilterBar, PersonnelPicker, add_hint, card, confirm, entry, field,
    fmt_datetime, fmt_yes, label, option_menu, primary_button, secondary_button, set_entry, tab_view, text_box,
)

NO_AREA = "Not specified"
NO_SCHEDULE = "Not linked to a schedule"


class DutyDialog(Dialog):
    """Add or edit one planned schedule or one actual record."""

    def __init__(self, parent, screen, mode: str, existing: dict | None = None):
        noun = "duty schedule" if mode == "schedule" else "actual duty record"
        super().__init__(parent, f"{'Edit' if existing else 'Add'} {noun}", width=520)
        self.screen = screen
        self.mode = mode
        self.existing = existing
        self.schedules: dict[str, dict] = {}
        settings = screen.services.settings
        grid = self.content

        block = field(grid, "Personnel ID")
        block.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        self.person = PersonnelPicker(block, screen.app, on_change=self._person_changed)
        self.person.pack(fill="x")

        self.schedule_menu = None
        next_row = 1
        if mode == "record" and not existing:
            block = field(grid, "Planned schedule (optional)")
            block.grid(row=next_row, column=0, sticky="ew", pady=(0, 10))
            self.schedule_menu = option_menu(block, [NO_SCHEDULE], command=self._schedule_chosen, width=520)
            self.schedule_menu.pack(fill="x")
            next_row += 1

        times = ctk.CTkFrame(grid, fg_color="transparent")
        times.grid(row=next_row, column=0, sticky="ew", pady=(0, 4))
        times.grid_columnconfigure((0, 1, 2, 3), weight=1, uniform="times")
        next_row += 1
        self.start_date = self._date_block(times, "Start date", 0)
        self.start_time = self._time_block(times, "Start time", 1)
        self.end_date = self._date_block(times, "End date", 2)
        self.end_time = self._time_block(times, "End time", 3)
        self.preview = label(grid, "", theme.F_SMALL, theme.INK_MUTED, anchor="w")
        self.preview.grid(row=next_row, column=0, sticky="ew", pady=(0, 8))
        next_row += 1

        row = ctk.CTkFrame(grid, fg_color="transparent")
        row.grid(row=next_row, column=0, sticky="ew", pady=(0, 10))
        row.grid_columnconfigure((0, 1), weight=1, uniform="pair")
        next_row += 1
        block = field(row, "Duty type")
        block.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        types = settings.get("duty_types")
        self.duty_type = option_menu(block, types)
        self.duty_type.pack(fill="x")
        block = field(row, "General duty area")
        block.grid(row=0, column=1, sticky="ew")
        areas = settings.get("approved_duty_areas")
        self.area = option_menu(block, [NO_AREA, *areas])
        self.area.pack(fill="x")
        if not areas:
            self.area.configure(state="disabled")
            add_hint(block, "No approved areas are configured.", 240)

        self.status = None
        if mode == "schedule" and existing:
            block = field(grid, "Status")
            block.grid(row=next_row, column=0, sticky="ew", pady=(0, 10))
            next_row += 1
            self.status = option_menu(block, list(SCHEDULE_STATUSES))
            self.status.pack(fill="x")
            self.status.set(existing["status"])

        block = field(grid, "Remarks (optional)")
        block.grid(row=next_row, column=0, sticky="ew")
        self.remarks = text_box(block, height=56)
        self.remarks.pack(fill="x")
        add_hint(block, "Do not record routes, coordinates, mission or deployment details.", 500)

        if existing:
            self.person.set(existing["personnel_code"])
            self.person.lock()
            self._load_times(existing)
            self.duty_type.set(existing["duty_type"])
            self.area.set(existing["duty_area"] or NO_AREA)
            self.remarks.insert("1.0", existing["remarks"])
        else:
            today = date.today()
            self.start_date.set(today)
            self.end_date.set(today)

        self.save_button = primary_button(self.actions, "Save", self.save, width=110)
        self.save_button.pack(side="right")
        secondary_button(self.actions, "Cancel", self.close, width=90).pack(side="right", padx=(0, 8))
        self._update_preview()

    def _date_block(self, parent, title: str, column: int) -> DateField:
        block = field(parent, title)
        block.grid(row=0, column=column, sticky="ew", padx=(0, 6))
        widget = DateField(block, width=142, on_change=self._update_preview_safe)
        widget.pack(fill="x")
        return widget

    def _time_block(self, parent, title: str, column: int) -> ctk.CTkEntry:
        block = field(parent, title)
        block.grid(row=0, column=column, sticky="ew", padx=(0, 0 if column == 3 else 6))
        widget = entry(block, "HH:MM", width=90)
        widget.pack(fill="x")
        widget.bind("<KeyRelease>", lambda _e: self._update_preview())
        return widget

    def _load_times(self, source: dict) -> None:
        start = validation.from_stored(source["start_at"])
        end = validation.from_stored(source["end_at"])
        self.start_date.set(start.date())
        set_entry(self.start_time, start.strftime("%H:%M"))
        self.end_date.set(end.date())
        set_entry(self.end_time, end.strftime("%H:%M"))

    def _person_changed(self) -> None:
        if self.schedule_menu is None:
            return
        self.schedules = {}
        if self.person.found:
            rows = self.screen.safe(lambda: self.screen.services.duty.open_schedules_for(
                self.screen.session, self.person.get()), default=[])
            for schedule in rows:
                text = f"{fmt_datetime(schedule['start_at'])} to {fmt_datetime(schedule['end_at'])}, {schedule['duty_type']}"
                self.schedules[text] = schedule
        self.schedule_menu.configure(values=[NO_SCHEDULE, *self.schedules])
        self.schedule_menu.set(NO_SCHEDULE)

    def _schedule_chosen(self, choice: str) -> None:
        schedule = self.schedules.get(choice)
        if schedule:
            self._load_times(schedule)
            self.duty_type.set(schedule["duty_type"])
            self.area.set(schedule["duty_area"] or NO_AREA)
            self._update_preview()

    def _update_preview_safe(self) -> None:
        if hasattr(self, "preview"):
            self._update_preview()

    def _update_preview(self) -> None:
        try:
            start = validation.combine(self.start_date.get(), self.start_time.get(), "Start")
            end = validation.combine(self.end_date.get(), self.end_time.get(), "End")
        except ValidationError:
            self.preview.configure(text="Duration appears here. Times use 24-hour format, such as 06:30.",
                                   text_color=theme.INK_MUTED)
            return
        if end <= start:
            self.preview.configure(text="⚠ End must be after start. For an overnight duty, set the end date to the next day.",
                                   text_color=theme.STATUS["warning"][1])
        else:
            overnight = " (crosses midnight)" if end.date() > start.date() else ""
            self.preview.configure(text=f"✓ Duration: {calc.format_minutes(calc.duration_minutes(start, end))}{overnight}",
                                   text_color=theme.STATUS["success"][1])

    def save(self) -> None:
        screen = self.screen
        service = screen.services.duty
        area = "" if self.area.get() == NO_AREA else self.area.get()
        values = (self.start_date.get(), self.start_time.get(), self.end_date.get(), self.end_time.get(),
                  self.duty_type.get(), area, self.remarks.get("1.0", "end").strip())
        if self.mode == "schedule":
            if self.existing:
                action = lambda: service.update_schedule(screen.session, self.existing["id"], *values, status=self.status.get())
            else:
                action = lambda: service.add_schedule(screen.session, self.person.get(), *values)
        elif self.existing:
            action = lambda: service.update_record(screen.session, self.existing["id"], *values)
        else:
            schedule = self.schedules.get(self.schedule_menu.get()) if self.schedule_menu else None
            action = lambda: service.add_record(screen.session, self.person.get(), *values,
                                                schedule_id=schedule["id"] if schedule else None)
        if self.attempt(action):
            self.close()
            screen.refresh()
            screen.banner.show("success", "Saved.")


class _DutyScreenBase(Screen):
    mode = "schedule"
    record_noun = "schedule"

    def _build_toolbar(self) -> None:
        self.can_manage = self.can(Permission.DUTY_MANAGE)
        self.filter_bar = FilterBar(self.body, self.app, self.refresh, duty_types=True)
        self.filter_bar.pack(fill="x", pady=(0, 10))

    def _build_actions(self, parent) -> None:
        actions = ctk.CTkFrame(parent, fg_color="transparent")
        actions.pack(fill="x", padx=8, pady=(4, 8))
        if self.can_manage:
            self.add_button = primary_button(actions, f"Add {self.record_noun}", self.open_add, width=130)
            self.add_button.pack(side="left")
            self.edit_button = secondary_button(actions, "Edit", self.open_edit, width=80)
            self.edit_button.pack(side="left", padx=(8, 0))
            self.delete_button = secondary_button(actions, "Delete", self.delete, width=80)
            self.delete_button.pack(side="left", padx=(8, 0))
        else:
            label(actions, "View only. Duty Clerks enter duty information.", theme.F_SMALL, theme.INK_MUTED).pack(side="left")
        self.count_label = label(actions, "", theme.F_SMALL, theme.INK_MUTED)
        self.count_label.pack(side="right")

    def _selection_changed(self) -> None:
        if self.can_manage:
            state = "normal" if self.table.selected() else "disabled"
            self.edit_button.configure(state=state)
            self.delete_button.configure(state=state)

    def on_show(self) -> None:
        self.refresh()

    def open_add(self) -> None:
        DutyDialog(self, self, self.mode)

    def open_edit(self) -> None:
        if row := self.table.selected():
            DutyDialog(self, self, self.mode, row)


class DutyScheduleScreen(_DutyScreenBase):
    title = "Duty Schedules"
    subtitle = "Planned duties entered from authorized schedules"
    mode = "schedule"
    record_noun = "schedule"

    def build(self) -> None:
        self._build_toolbar()
        status_row = ctk.CTkFrame(self.filter_bar, fg_color="transparent")
        status_row.pack(fill="x", padx=12, pady=(0, 10))
        label(status_row, "Status", theme.F_LABEL, theme.INK_SECONDARY).pack(side="left", padx=(0, 8))
        self.status_menu = option_menu(status_row, [ALL, *SCHEDULE_STATUSES], command=lambda _v: self.refresh(), width=130)
        self.status_menu.pack(side="left")
        holder = card(self.body)
        holder.pack(fill="both", expand=True)
        self.table = DataTable(holder, [
            Column("personnel_code", "Personnel ID", 110), Column("start_at", "Planned start", 130, fmt=fmt_datetime),
            Column("end_at", "Planned end", 130, fmt=fmt_datetime), Column("minutes", "Length", 85, fmt=calc.format_minutes),
            Column("duty_type", "Duty type", 140), Column("duty_area", "Area", 100), Column("status", "Status", 95),
            Column("remarks", "Remarks", 180, stretch=True),
        ], height=5, on_select=self._selection_changed, on_activate=self.open_edit if self.can_manage else None,
            empty_text="No schedules match this selection.")
        self.table.pack(fill="both", expand=True, padx=8, pady=(8, 2))
        self._build_actions(holder)
        self._selection_changed()

    def refresh(self) -> None:
        filt = self.safe(self.filter_bar.get_filter)
        if filt is None:
            return
        status = "" if self.status_menu.get() == ALL else self.status_menu.get()
        rows = self.safe(lambda: self.services.duty.list_schedules(self.session, filt, status), default=[])
        self.table.set_rows(rows)
        self.count_label.configure(text=f"{len(rows)} schedule(s)")

    def delete(self) -> None:
        row = self.table.selected()
        if row and confirm("Delete schedule", f"Permanently delete this schedule for {row['personnel_code']}?"):
            self.safe(lambda: self.services.duty.delete_schedule(self.session, row["id"]), "Schedule deleted.")
            self.refresh()


class DutyRecordScreen(_DutyScreenBase):
    title = "Duty Records"
    subtitle = "Actual start and end times. Duration and rest are calculated automatically."
    mode = "record"
    record_noun = "duty record"

    def build(self) -> None:
        self._build_toolbar()
        self.tabs = tab_view(self.body, ["Records", "Weekly summary", "Monthly summary"])
        self.tabs.pack(fill="both", expand=True)
        records = self.tabs.tab("Records")
        self.table = DataTable(records, [
            Column("personnel_code", "Personnel ID", 110), Column("start_at", "Start", 130, fmt=fmt_datetime),
            Column("end_at", "End", 130, fmt=fmt_datetime), Column("minutes", "Duration", 85, fmt=calc.format_minutes),
            Column("rest_before_minutes", "Rest before", 95, fmt=calc.format_minutes),
            Column("is_long", "Long duty", 85, fmt=fmt_yes), Column("is_short_rest", "Short rest", 85, fmt=fmt_yes),
            Column("duty_type", "Duty type", 130), Column("duty_area", "Area", 90),
            Column("remarks", "Remarks", 160, stretch=True),
        ], height=5, on_select=self._selection_changed, on_activate=self.open_edit if self.can_manage else None,
            empty_text="No duty records match this selection.")
        self.table.pack(fill="both", expand=True, pady=(0, 2))
        self._build_actions(records)

        summary_columns = [
            Column("period", "Period", 120), Column("duties", "Duties", 80, "center"),
            Column("personnel", "Personnel", 90, "center"),
            Column("total_minutes", "Total duty", 110, fmt=calc.format_minutes),
            Column("average_minutes", "Average duty", 110, fmt=calc.format_minutes),
            Column("long_duties", "Long duties", 90, "center"), Column("short_rests", "Short rests", 90, "center", stretch=True),
        ]
        self.weekly = DataTable(self.tabs.tab("Weekly summary"), summary_columns, height=5, empty_text="No duties in this selection.")
        self.weekly.pack(fill="both", expand=True)
        self.monthly = DataTable(self.tabs.tab("Monthly summary"), summary_columns, height=5, empty_text="No duties in this selection.")
        self.monthly.pack(fill="both", expand=True)
        self._selection_changed()

    def refresh(self) -> None:
        filt = self.safe(self.filter_bar.get_filter)
        if filt is None:
            return
        duty = self.services.duty
        rows = self.safe(lambda: duty.list_records(self.session, filt), default=[])
        for row in rows:
            row["_tag"] = "flag" if row["is_long"] or row["is_short_rest"] else None
        self.table.set_rows(rows)
        self.count_label.configure(text=f"{len(rows)} record(s)")
        self.weekly.set_rows(self.safe(lambda: duty.period_summary(self.session, filt, "week"), default=[]))
        self.monthly.set_rows(self.safe(lambda: duty.period_summary(self.session, filt, "month"), default=[]))

    def delete(self) -> None:
        row = self.table.selected()
        if row and confirm("Delete duty record", f"Permanently delete this duty record for {row['personnel_code']}?"):
            self.safe(lambda: self.services.duty.delete_record(self.session, row["id"]), "Duty record deleted.")
            self.refresh()
