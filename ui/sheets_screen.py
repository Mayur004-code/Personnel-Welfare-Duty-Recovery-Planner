"""Google Sheets synchronization and, for Administrators, its configuration."""
from __future__ import annotations

import threading

import customtkinter as ctk

from authentication.permissions import Permission
from core.errors import AppError
from modules.google_sheets import SyncResult
from ui import theme
from ui.base_screen import Screen
from ui.components import (
    Column, DataTable, add_hint, ask_open_path, card, entry, field, fmt_datetime, label, option_menu, primary_button,
    secondary_button, set_entry, show_info, tab_view,
)

COLUMN_LABELS = (
    ("timestamp", "Timestamp"), ("personnel", "Personnel ID"), ("sleep", "Sleep question"),
    ("fatigue", "Fatigue question"), ("stress", "Stress question"), ("energy", "Energy question"),
    ("wellbeing", "Wellbeing question"), ("comments", "Comments (optional)"),
)
POLL_MS = 150


class SheetsScreen(Screen):
    title = "Google Sheets Synchronization"
    subtitle = "Import online questionnaire responses when an internet connection is available"

    def build(self) -> None:
        self.worker: threading.Thread | None = None
        status = card(self.body)
        status.pack(fill="x", pady=(0, 10))
        tiles = ctk.CTkFrame(status, fg_color="transparent")
        tiles.pack(fill="x", padx=16, pady=(12, 6))
        tiles.grid_columnconfigure((0, 1, 2, 3), weight=1, uniform="status")
        self.status_values = {}
        for column, (key, title) in enumerate((("spreadsheet", "Spreadsheet"), ("credentials", "Credentials"),
                                               ("last_success", "Last successful sync"), ("last_status", "Last result"))):
            block = ctk.CTkFrame(tiles, fg_color="transparent")
            block.grid(row=0, column=column, sticky="ew")
            label(block, title, theme.F_SMALL, theme.INK_SECONDARY, anchor="w").pack(fill="x")
            value = label(block, "-", theme.F_H3, anchor="w")
            value.pack(fill="x")
            self.status_values[key] = value
        actions = ctk.CTkFrame(status, fg_color="transparent")
        actions.pack(fill="x", padx=16, pady=(4, 12))
        self.sync_button = primary_button(actions, "Sync now", self.start_sync, width=120)
        self.sync_button.pack(side="left")
        self.csv_button = secondary_button(actions, "Import downloaded CSV", self.import_csv, width=180)
        self.csv_button.pack(side="left", padx=(8, 0))
        self.progress = ctk.CTkProgressBar(actions, mode="indeterminate", width=160, progress_color=theme.ACCENT)
        self.progress_label = label(actions, "", theme.F_SMALL, theme.INK_MUTED)
        self.progress_label.pack(side="left", padx=12)

        names = ["Sync history", "Rejected rows"]
        self.can_configure = self.can(Permission.SHEETS_CONFIGURE)
        if self.can_configure:
            names.append("Configuration")
        self.tabs = tab_view(self.body, names)
        self.tabs.pack(fill="both", expand=True)

        self.history = DataTable(self.tabs.tab("Sync history"), [
            Column("finished_at", "Finished", 125, fmt=fmt_datetime), Column("origin", "From", 105),
            Column("status", "Result", 75), Column("rows_read", "Read", 55, "center"),
            Column("imported", "Imported", 70, "center"), Column("duplicates", "Duplicates", 80, "center"),
            Column("rejected", "Rejected", 70, "center"), Column("username", "By", 90),
            Column("message", "Message", 340, stretch=True),
        ], height=5, empty_text="No synchronization has been run yet.")
        self.history.pack(fill="both", expand=True)

        self.rejections = DataTable(self.tabs.tab("Rejected rows"), [
            Column("row_number", "Sheet row", 90, "center"), Column("reason", "Why it was not imported", 600, stretch=True),
        ], height=5, empty_text="Rows that cannot be imported from the latest run appear here.")
        self.rejections.pack(fill="both", expand=True)

        if self.can_configure:
            self._build_config(self.tabs.tab("Configuration"))

    # -------------------------------------------------------------------- config tab
    def _build_config(self, parent) -> None:
        scroll = ctk.CTkScrollableFrame(parent, fg_color=theme.CARD, corner_radius=0)
        scroll.pack(fill="both", expand=True)
        scroll.grid_columnconfigure((0, 1), weight=1, uniform="config")

        block = field(scroll, "Spreadsheet ID or link")
        block.grid(row=0, column=0, sticky="ew", padx=(4, 10), pady=(4, 8))
        self.spreadsheet = entry(block, "Paste the Google Sheets link")
        self.spreadsheet.pack(fill="x")

        block = field(scroll, "Sheet tab name")
        block.grid(row=0, column=1, sticky="ew", padx=(0, 4), pady=(4, 8))
        self.sheet_tab = entry(block)
        self.sheet_tab.pack(fill="x")

        block = field(scroll, "Service account key file (JSON)")
        block.grid(row=1, column=0, sticky="ew", padx=(4, 10), pady=(0, 8))
        row = ctk.CTkFrame(block, fg_color="transparent")
        row.pack(fill="x")
        self.key_path = entry(row, "Keep this file outside the project folder")
        self.key_path.pack(side="left", fill="x", expand=True)
        secondary_button(row, "Browse", self.browse_key, width=80).pack(side="left", padx=(6, 0))
        self.env_note = add_hint(block, "", 520)

        block = field(scroll, "Date order in text timestamps")
        block.grid(row=1, column=1, sticky="ew", padx=(0, 4), pady=(0, 8))
        self.date_order = option_menu(block, ["DMY", "MDY"])
        self.date_order.pack(fill="x")
        add_hint(block, "Used for CSV files. Live sync reads date numbers directly, so it needs no guess.", 480)

        label(scroll, "Column names in the sheet (must match the Google Form question titles)", theme.F_H3,
              anchor="w").grid(row=2, column=0, columnspan=2, sticky="ew", padx=4, pady=(6, 6))
        self.column_inputs = {}
        for index, (key, title) in enumerate(COLUMN_LABELS):
            block = field(scroll, title)
            block.grid(row=3 + index // 2, column=index % 2, sticky="ew", padx=(4, 10) if index % 2 == 0 else (0, 4), pady=(0, 8))
            widget = entry(block)
            widget.pack(fill="x")
            self.column_inputs[key] = widget

        actions = ctk.CTkFrame(parent, fg_color="transparent")
        actions.pack(fill="x", pady=(6, 0))
        self.save_config_button = primary_button(actions, "Save configuration", self.save_config, width=150)
        self.save_config_button.pack(side="left")
        self.test_button = secondary_button(actions, "Test connection", self.test_connection, width=130)
        self.test_button.pack(side="left", padx=(8, 0))
        self.help_button = secondary_button(actions, "Setup steps", self.show_help, width=100)
        self.help_button.pack(side="left", padx=(8, 0))

    def _load_config(self) -> None:
        settings = self.services.settings
        set_entry(self.spreadsheet, settings.get("sheets_spreadsheet_id"))
        set_entry(self.sheet_tab, settings.get("sheets_range"))
        set_entry(self.key_path, settings.get("sheets_credentials_path"))
        self.date_order.set(settings.get("sheets_date_order"))
        columns = self.services.sheets.columns()
        for key, widget in self.column_inputs.items():
            set_entry(widget, columns[key])
        self.env_note.configure(text="The PWP_GOOGLE_CREDENTIALS_FILE environment variable is set and takes priority."
                                if self.services.sheets.credentials_from_environment() else
                                "Or set the PWP_GOOGLE_CREDENTIALS_FILE environment variable.")

    def browse_key(self) -> None:
        path = ask_open_path(title="Select service account key", filetypes=[("JSON files", "*.json")])
        if path:
            set_entry(self.key_path, path)

    def save_config(self) -> bool:
        columns = {key: widget.get() for key, widget in self.column_inputs.items()}
        done = self.safe(lambda: self.services.sheets.configure(
            self.session, self.spreadsheet.get(), self.sheet_tab.get(), self.key_path.get(),
            self.date_order.get(), columns) or True, "Configuration saved.")
        self.refresh()
        return bool(done)

    def test_connection(self) -> None:
        if not self.save_config():
            return
        self._run_in_background("Testing connection...", self._test_job, self._test_done)

    def _test_job(self) -> list:
        return self.job.fetch()

    def _test_done(self, _rows: list) -> None:
        # The header check runs on the main thread because it reads settings.
        message = self.safe(lambda: self.services.sheets.test_connection(self.session, client=_ReplayClient(_rows)))
        if message:
            self.banner.show("success", message)

    def show_help(self) -> None:
        show_info("Google Sheets setup", (
            "1. In Google Cloud Console, create a project and enable the Google Sheets API.\n"
            "2. Create a service account and download its JSON key. Keep the key private.\n"
            "3. Open the Form's response sheet and share it, as Viewer, with the service account's email.\n"
            "4. Paste the sheet link above, choose the key file and press Save.\n"
            "5. Press Test connection.\n\nFull steps are in docs/GOOGLE_SHEETS_SETUP.md."
        ))

    # ----------------------------------------------------------------------- refresh
    def on_show(self) -> None:
        if self.can_configure:
            self._load_config()
        self.refresh()

    def refresh(self) -> None:
        status = self.safe(lambda: self.services.sheets.status(self.session))
        if status is None:
            return
        self.status_values["spreadsheet"].configure(text="Configured" if status["spreadsheet_configured"] else "Not configured")
        self.status_values["credentials"].configure(text=status["credentials"])
        self.status_values["last_success"].configure(text=fmt_datetime(status["last_success"]) if status["last_success"] else "Never")
        self.status_values["last_status"].configure(text=status["last_status"] or "No runs yet")
        self.history.set_rows(self.safe(lambda: self.services.sheets.history(self.session), default=[]))
        if not status["ready"] and not self.banner.kind:
            hint = "Set the spreadsheet and credentials under Configuration." if self.can_configure \
                else "An Administrator needs to set the spreadsheet and credentials."
            self.banner.show("info", f"Google Sheets is not set up yet. {hint} A downloaded CSV can still be imported.")

    # -------------------------------------------------------------------- background
    def _set_busy(self, busy: bool, text: str = "") -> None:
        state = "disabled" if busy else "normal"
        self.sync_button.configure(state=state)
        self.csv_button.configure(state=state)
        if self.can_configure:
            self.test_button.configure(state=state)
        self.progress_label.configure(text=text)
        if busy:
            self.progress.pack(side="left", padx=(12, 0), before=self.progress_label)
            self.progress.start()
        else:
            self.progress.stop()
            self.progress.pack_forget()

    def _run_in_background(self, text: str, work, on_success) -> None:
        """Run network work on a thread so the window stays responsive."""
        if self.worker is not None and self.worker.is_alive():
            return
        self.banner.hide()
        self.job = self.safe(lambda: self.services.sheets.prepare_job(self.session))
        if self.job is None:
            self.refresh()
            return
        outcome: dict = {}

        def run() -> None:
            try:
                outcome["rows"] = work()
            except Exception as error:  # Passed to the main thread, which reports it safely.
                outcome["error"] = error

        self._set_busy(True, text)
        self.worker = threading.Thread(target=run, daemon=True)
        self.worker.start()
        self.app.after(POLL_MS, lambda: self._poll(outcome, on_success))

    def _poll(self, outcome: dict, on_success) -> None:
        if not self.winfo_exists():  # The user logged out while the request was running.
            return
        if self.worker is not None and self.worker.is_alive():
            self.app.after(POLL_MS, lambda: self._poll(outcome, on_success))
            return
        self._set_busy(False)
        if self.session is None:
            return
        if "error" in outcome:
            self._report_failure(outcome["error"])
        else:
            on_success(outcome["rows"])
        self.refresh()

    def _report_failure(self, error: Exception) -> None:
        self.safe(lambda: self.services.sheets.record_failure(self.session, error))
        if isinstance(error, AppError):
            self.banner.show("error", str(error))
        else:
            raise error

    # --------------------------------------------------------------------- sync/import
    def start_sync(self) -> None:
        self._run_in_background("Contacting Google...", lambda: self.job.fetch(), self._finish_sync)

    def _finish_sync(self, rows: list) -> None:
        result = self.safe(lambda: self.services.sheets.import_rows(self.session, rows))
        if result is not None:
            self._show_result(result)

    def import_csv(self) -> None:
        path = ask_open_path(title="Import responses CSV", filetypes=[("CSV files", "*.csv")])
        if not path:
            return
        result = self.safe(lambda: self.services.sheets.import_csv_file(self.session, path))
        if result is not None:
            self._show_result(result)
        self.refresh()

    def _show_result(self, result: SyncResult) -> None:
        self.rejections.set_rows([{"row_number": item.row_number, "reason": item.reason} for item in result.rejections])
        if result.rejected:
            self.banner.show("warning", f"{result.summary()} See the Rejected rows tab.")
            self.tabs.set("Rejected rows")
        else:
            self.banner.show("success", result.summary())


class _ReplayClient:
    """Hands already fetched rows to the service without another network call."""

    def __init__(self, rows: list):
        self.rows = rows

    def fetch_rows(self, _spreadsheet_id: str, _sheet_range: str) -> list:
        return self.rows[:1]
