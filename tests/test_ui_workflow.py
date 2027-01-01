"""End-to-end test of the real desktop window, driven through its actual widgets.

The tests run in order and share one application window, following the path a real
user takes: first-run setup, Administrator work, Duty Clerk work, backup, timeout.
Native pop-ups are replaced by recorders so the run needs no human. Any exception
inside a Tk callback fails the test.

Set PWP_SCREENSHOT_DIR to save a screenshot of each screen.
"""
from __future__ import annotations

import os
import re
import tkinter as tk
from datetime import datetime, timedelta
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk
import pytest

from authentication.permissions import Permission
from modules.filters import ReportFilter
from modules.services import build_services
from ui import components

ADMIN_PASSWORD = "Strong-Pass-2026"
CLERK_PASSWORD = "Clerk-Pass-2026"
BACKUP_PASSPHRASE = "long-backup-passphrase"
ADMIN_SCREENS = {"dashboard", "personnel", "schedules", "records", "sheets", "wellbeing", "analysis", "reports",
                 "users", "settings", "audit", "backup", "welfare"}
CLERK_SCREENS = {"dashboard", "personnel", "schedules", "records", "paper", "sheets", "wellbeing", "analysis", "reports"}


class Harness:
    def __init__(self, app, services, folder: Path):
        self.app = app
        self.services = services
        self.folder = folder
        self.callback_errors: list = []
        self.confirm_answer = True
        self.confirm_messages: list[str] = []
        self.info_messages: list[str] = []
        self.error_messages: list[str] = []
        self.next_save_path = ""
        self.next_open_path = ""

    def pump(self, seconds: float = 0.05) -> None:
        end = datetime.now() + timedelta(seconds=seconds)
        while datetime.now() < end:
            self.app.update()
        self.app.update_idletasks()

    def screen(self, key: str):
        self.app.navigate(key)
        self.pump()
        assert self.app.active_key == key
        return self.app.screens[key]

    def dialog(self):
        """The most recently opened modal dialog."""
        self.pump(0.15)
        found = []

        def walk(widget):
            for child in widget.winfo_children():
                if isinstance(child, components.Dialog) and child.winfo_exists():
                    found.append(child)
                walk(child)

        walk(self.app)
        assert found, "expected a dialog to be open"
        return found[-1]

    def no_dialog_open(self) -> bool:
        self.pump(0.05)
        found = []

        def walk(widget):
            for child in widget.winfo_children():
                if isinstance(child, components.Dialog):
                    found.append(child)
                walk(child)

        walk(self.app)
        return not found

    def shot(self, name: str, window=None) -> None:
        target_dir = os.environ.get("PWP_SCREENSHOT_DIR")
        if not target_dir:
            return
        from PIL import ImageGrab
        window = window or self.app
        # Dialogs would otherwise be captured behind the always-on-top main window.
        self.app.attributes("-topmost", False)
        window.lift()
        self.pump(0.5)
        box = (window.winfo_rootx(), window.winfo_rooty(),
               window.winfo_rootx() + window.winfo_width(), window.winfo_rooty() + window.winfo_height())
        ImageGrab.grab(box).save(Path(target_dir) / f"{name}.png")
        self.app.attributes("-topmost", True)

    def login(self, username: str, password: str) -> None:
        view = self.app.current_view
        components.set_entry(view.username, username)
        components.set_entry(view.password, password)
        view.sign_in_button.invoke()
        self.pump()


@pytest.fixture(scope="module")
def ui(tmp_path_factory):
    folder = tmp_path_factory.mktemp("ui_run")
    previous = os.environ.get("PWP_DATA_DIR")
    os.environ["PWP_DATA_DIR"] = str(folder / "data")
    os.environ.pop("PWP_GOOGLE_CREDENTIALS_FILE", None)

    from ui.app_window import App
    services = build_services(folder / "ui.db")
    try:
        app = App(services)
    except tk.TclError as error:
        services.db.close()
        pytest.skip(f"No display available: {error}")

    harness = Harness(app, services, folder)
    app.report_callback_exception = lambda *details: harness.callback_errors.append(details)
    originals = (messagebox.askyesno, messagebox.showinfo, messagebox.showerror,
                 filedialog.asksaveasfilename, filedialog.askopenfilename)

    def fake_confirm(_title, message, **_kwargs):
        harness.confirm_messages.append(message)
        return harness.confirm_answer

    messagebox.askyesno = fake_confirm
    messagebox.showinfo = lambda _t, message, **_k: harness.info_messages.append(message)
    messagebox.showerror = lambda _t, message, **_k: harness.error_messages.append(message)
    filedialog.asksaveasfilename = lambda **_k: harness.next_save_path
    filedialog.askopenfilename = lambda **_k: harness.next_open_path
    app.attributes("-topmost", True)
    harness.pump(0.3)
    yield harness
    (messagebox.askyesno, messagebox.showinfo, messagebox.showerror,
     filedialog.asksaveasfilename, filedialog.askopenfilename) = originals
    app.on_close()
    if previous is None:
        os.environ.pop("PWP_DATA_DIR", None)
    else:
        os.environ["PWP_DATA_DIR"] = previous


@pytest.fixture(autouse=True)
def no_callback_errors(ui):
    yield
    ui.pump(0.05)
    errors, ui.callback_errors[:] = list(ui.callback_errors), []
    assert not errors, f"Tk callback raised: {[repr(e[1]) for e in errors]}"


def all_buttons(widget) -> list[ctk.CTkButton]:
    found = []
    for child in widget.winfo_children():
        if isinstance(child, ctk.CTkButton) and not isinstance(child.master, ctk.CTkSegmentedButton):
            found.append(child)
        found.extend(all_buttons(child))
    return found


# ---------------------------------------------------------------- first run, empty DB
def test_01_first_run_screen_on_empty_database(ui):
    view = ui.app.current_view
    assert hasattr(view, "create_button")
    ui.shot("01_first_run")


def test_02_first_run_rejects_bad_input_then_creates_admin(ui):
    view = ui.app.current_view
    components.set_entry(view.username, "admin")
    components.set_entry(view.full_name, "Fictional Administrator")
    components.set_entry(view.password, ADMIN_PASSWORD)
    components.set_entry(view.confirm_password, "Different-Pass-2026")
    view.create_button.invoke()
    ui.pump()
    assert view.banner.kind == "error" and "do not match" in view.banner.message

    components.set_entry(view.password, "weak")
    components.set_entry(view.confirm_password, "weak")
    view.create_button.invoke()
    ui.pump()
    assert "10-128" in view.banner.message
    ui.shot("01b_first_run_error")

    components.set_entry(view.password, ADMIN_PASSWORD)
    components.set_entry(view.confirm_password, ADMIN_PASSWORD)
    view.create_button.invoke()
    ui.pump(0.3)
    assert ui.app.session.role == "Administrator"
    assert ui.app.active_key == "dashboard"


def test_03_admin_sidebar_shows_only_admin_screens(ui):
    assert set(ui.app.sidebar.buttons) == ADMIN_SCREENS


def test_04_every_admin_screen_opens_on_empty_database(ui):
    for key in sorted(ADMIN_SCREENS):
        screen = ui.screen(key)
        assert screen.winfo_ismapped()
    dashboard = ui.screen("dashboard")
    assert "No personnel records yet" in dashboard.banner.message
    assert dashboard.chart_hours.figure is None  # Empty state rather than a blank chart.
    ui.shot("02_dashboard_empty")


def test_05_every_button_on_every_admin_screen_has_an_action(ui):
    for key in ADMIN_SCREENS:
        for button in all_buttons(ui.screen(key)):
            assert button.cget("command") is not None, f"Dead button {button.cget('text')!r} on {key}"


# ----------------------------------------------------------------------- administrator
def test_10_settings_validation_and_save(ui):
    screen = ui.screen("settings")
    components.set_entry(screen.inputs["session_timeout_minutes"], "abc")
    screen.save_buttons["Security"].invoke()
    ui.pump()
    assert screen.banner.kind == "error"
    components.set_entry(screen.inputs["session_timeout_minutes"], "20")
    screen.save_buttons["Security"].invoke()
    ui.pump()
    assert screen.banner.kind == "success"
    assert ui.app.session.timeout_seconds == 1200
    screen.tabs.set("Duty thresholds")
    ui.shot("10_settings_thresholds")
    screen.tabs.set("Questionnaire")
    ui.shot("10_settings_questionnaire")
    screen.tabs.set("Lists")
    ui.shot("10_settings_lists")


def test_11_question_wording_save(ui):
    screen = ui.screen("settings")
    text, _low, _high = screen.question_inputs["sleep"]
    components.set_entry(text, "How was your sleep quality?")
    screen.save_questions_button.invoke()
    ui.pump()
    assert screen.banner.kind == "success"


def test_12_load_demo_data_from_settings(ui):
    screen = ui.screen("settings")
    screen.tabs.set("Demo data")
    ui.confirm_answer = True
    screen.demo_button.invoke()
    ui.pump(0.2)
    screen = ui.app.screens["settings"]
    assert "Demo data loaded" in screen.banner.message
    assert screen.demo_button.cget("state") == "disabled"
    ui.shot("10_settings_demo")


def test_13_dashboard_shows_data_and_charts(ui):
    screen = ui.screen("dashboard")
    ui.pump(0.5)
    assert screen.tiles["personnel"].value.cget("text") == "12"
    for panel in (screen.chart_hours, screen.chart_rest, screen.chart_wellbeing, screen.chart_fatigue, screen.chart_source):
        assert panel.figure is not None
    ui.shot("03_dashboard")
    screen.body._parent_canvas.yview_moveto(1.0)
    ui.shot("03_dashboard_lower")
    screen.body._parent_canvas.yview_moveto(0.0)


def test_14_dashboard_filters(ui):
    screen = ui.screen("dashboard")
    bar = screen.filter_bar
    components.set_entry(bar.personnel_entry, "P-1002")
    bar.period.set("Date range")
    bar._show_period_inputs()
    bar.from_date.set("not-a-date")
    bar.apply_button.invoke()
    ui.pump()
    assert screen.banner.kind == "error" and "YYYY-MM-DD" in screen.banner.message
    ui.shot("03_dashboard_filter_error")
    bar.from_date.set((datetime.now() - timedelta(days=21)).date())
    bar.to_date.set(datetime.now().date())
    bar.apply_button.invoke()
    ui.pump(0.2)
    assert screen.chart_hours.figure is not None
    for mode in ("Week", "Month"):
        bar.period.set(mode)
        bar._show_period_inputs()
        bar.apply_button.invoke()
        ui.pump(0.1)
    bar.reset_button.invoke()
    ui.pump(0.2)
    assert bar.period.get() == "All dates" and bar.personnel_entry.get() == ""


def test_15_chart_tooltip_appears_on_hover(ui):
    from matplotlib.backend_bases import MouseEvent
    screen = ui.screen("dashboard")
    ui.pump(0.3)
    canvas = screen.chart_hours.canvas
    figure = screen.chart_hours.figure
    canvas.draw()
    ax = figure.axes[0]
    point = figure.hover_points[0]
    x, y = ax.transData.transform((point.x, point.y))
    event = MouseEvent("motion_notify_event", canvas, x, y - 1)
    canvas.callbacks.process("motion_notify_event", event)
    notes = [child for child in ax.texts if child.get_visible() and "duty hours" in child.get_text()]
    assert notes


def test_16_calendar_popup_picks_a_date(ui):
    screen = ui.screen("audit")
    screen.start.open_calendar()
    ui.pump(0.1)
    popups = [child for child in screen.start.winfo_children() if isinstance(child, components.CalendarPopup)]
    assert popups
    popup = popups[0]
    ui.shot("16_calendar", popup)
    popup._move(-1)
    popup._move(1)
    popup._pick(datetime(2026, 1, 15).date())
    ui.pump(0.1)
    assert screen.start.get() == "2026-01-15"
    screen.start.set("")


def test_17_personnel_add_edit_deactivate_history(ui):
    screen = ui.screen("personnel")
    ui.shot("04_personnel")
    screen.add_button.invoke()
    dialog = ui.dialog()
    ui.shot("04_personnel_dialog", dialog)
    components.set_entry(dialog.code, "bad id!")
    dialog.save_button.invoke()
    ui.pump()
    assert dialog.banner.kind == "error"
    components.set_entry(dialog.code, "P-2001")
    components.set_entry(dialog.name, "Fictional New Person")
    components.set_entry(dialog.rank, "Constable")
    components.set_entry(dialog.unit, "Alpha Unit")
    dialog.save_button.invoke()
    assert ui.no_dialog_open()
    assert screen.banner.kind == "success"

    components.set_entry(screen.search, "P-2001")
    screen.refresh()
    ui.pump()
    assert len(screen.table.rows) == 1
    screen.table.select_first()
    ui.pump()
    screen.edit_button.invoke()
    dialog = ui.dialog()
    components.set_entry(dialog.rank, "Head Constable")
    dialog.save_button.invoke()
    assert ui.no_dialog_open()
    screen.table.select_first()
    ui.pump()
    assert screen.table.selected()["rank"] == "Head Constable"

    ui.confirm_answer = False
    screen.toggle_button.invoke()
    ui.pump()
    assert ui.services.personnel.get(ui.app.session, "P-2001")["is_active"] == 1
    ui.confirm_answer = True
    screen.toggle_button.invoke()
    ui.pump()
    assert ui.services.personnel.get(ui.app.session, "P-2001")["is_active"] == 0
    screen.table.select_first()
    ui.pump()
    screen.toggle_button.invoke()
    ui.pump()
    assert ui.services.personnel.get(ui.app.session, "P-2001")["is_active"] == 1

    components.set_entry(screen.search, "P-1002")
    screen.refresh()
    ui.pump()
    screen.table.select_first()
    ui.pump()
    screen.history_button.invoke()
    dialog = ui.dialog()
    assert dialog.duty_table.rows and dialog.response_table.rows
    ui.shot("04_personnel_history", dialog)
    dialog.close()
    components.set_entry(screen.search, "")
    screen.refresh()


def test_18_personnel_csv_import(ui):
    path = ui.folder / "people.csv"
    path.write_text("personnel_id,name,rank,unit\nP-3001,Fictional A,Constable,Alpha Unit\nbad id!,X,Y,Z\n", encoding="utf-8")
    screen = ui.screen("personnel")
    ui.next_open_path = str(path)
    screen.import_button.invoke()
    ui.pump()
    assert screen.banner.kind == "warning" and "1 added" in screen.banner.message


def test_19_admin_duty_screens_are_view_only(ui):
    for key in ("schedules", "records"):
        screen = ui.screen(key)
        assert not screen.can_manage
        assert not hasattr(screen, "add_button")
        assert screen.table.rows


def test_20_create_clerk_with_temporary_password(ui):
    screen = ui.screen("users")
    screen.add_button.invoke()
    dialog = ui.dialog()
    ui.shot("11_users_dialog", dialog)
    components.set_entry(dialog.username, "x")
    dialog.save_button.invoke()
    ui.pump()
    assert dialog.banner.kind == "error"
    components.set_entry(dialog.username, "clerk1")
    components.set_entry(dialog.full_name, "Fictional Clerk")
    dialog.save_button.invoke()
    shown = ui.dialog()
    assert isinstance(shown, __import__("ui.users_screen", fromlist=["x"]).TemporaryPasswordDialog)
    ui.temporary_password = shown.value.get()
    assert len(ui.temporary_password) >= 10
    ui.shot("11_users_temp_password", shown)
    shown.close()
    ui.pump()
    assert any(row["username"] == "clerk1" for row in screen.table.rows.values())
    ui.shot("11_users")


def test_21_clerk_edit_and_permissions(ui):
    screen = ui.screen("users")
    rows = screen.table
    index = next(i for i, row in enumerate(rows.rows.values()) if row["username"] == "clerk1")
    rows.select_index(index)
    ui.pump()
    screen.edit_button.invoke()
    dialog = ui.dialog()
    components.set_entry(dialog.full_name, "Fictional Clerk One")
    dialog.save_button.invoke()
    assert ui.no_dialog_open()

    rows.select_index(index)
    ui.pump()
    screen.permission_button.invoke()
    dialog = ui.dialog()
    ui.shot("11_users_permissions", dialog)
    dialog.switches[Permission.AUDIT_VIEW].set(False)
    dialog.save_button.invoke()
    assert ui.no_dialog_open()
    assert screen.banner.kind == "success"


def test_22_admin_row_cannot_be_managed_from_users_screen(ui):
    screen = ui.screen("users")
    index = next(i for i, row in enumerate(screen.table.rows.values()) if row["username"] == "admin")
    screen.table.select_index(index)
    ui.pump()
    for button in (screen.edit_button, screen.permission_button, screen.reset_button, screen.toggle_button):
        assert button.cget("state") == "disabled"


def test_23_sheets_screen_without_credentials(ui):
    screen = ui.screen("sheets")
    assert screen.status_values["credentials"].cget("text") == "Not configured"
    assert "not set up" in screen.banner.message
    screen.sync_button.invoke()
    ui.pump(0.2)
    assert screen.banner.kind == "error"
    ui.shot("07_sheets_not_configured")
    screen.tabs.set("Configuration")
    ui.shot("07_sheets_config")


def test_24_sheets_configuration_validates_and_saves(ui):
    screen = ui.screen("sheets")
    components.set_entry(screen.spreadsheet, "not a valid id!")
    screen.save_config_button.invoke()
    ui.pump()
    assert screen.banner.kind == "error"
    components.set_entry(screen.spreadsheet, "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz_012345/edit")
    components.set_entry(screen.key_path, str(ui.folder / "missing.json"))
    screen.save_config_button.invoke()
    ui.pump()
    assert screen.banner.kind == "error"
    components.set_entry(screen.key_path, "")
    screen.save_config_button.invoke()
    ui.pump()
    assert screen.banner.kind == "success"
    assert ui.services.settings.get("sheets_spreadsheet_id") == "1AbCdEfGhIjKlMnOpQrStUvWxYz_012345"
    screen.test_button.invoke()
    ui.pump(0.2)
    assert screen.banner.kind == "error" and "credentials" in screen.banner.message
    screen.help_button.invoke()
    ui.pump()
    assert ui.info_messages


def test_25_audit_screen_filters(ui):
    screen = ui.screen("audit")
    ui.shot("13_audit")
    assert screen.table.rows
    screen.action.set("DEMO_DATA_LOADED")
    screen.apply_button.invoke()
    ui.pump()
    assert len(screen.table.rows) == 1
    screen.table.select_first()
    ui.pump()
    assert "personnel: 12" in screen.detail.get_text()
    components.set_entry(screen.search, "nothing-matches-this")
    screen.refresh()
    ui.pump()
    assert not screen.table.rows
    ui.shot("13_audit_empty")
    screen.start.set("bad")
    screen.apply_button.invoke()
    ui.pump()
    assert screen.banner.kind == "error"
    screen.reset()
    ui.pump()
    assert screen.table.rows


def test_26_wrong_password_shows_error_and_logout(ui):
    ui.app.sidebar.logout_button.invoke()
    ui.pump()
    view = ui.app.current_view
    assert ui.app.session is None and view.banner.kind == "info"
    ui.login("admin", "Wrong-Pass-2026")
    assert ui.app.session is None
    assert ui.app.current_view.banner.message == "Invalid username or password."
    assert ui.app.current_view.password.get() == ""
    ui.shot("01_login_error")


# ---------------------------------------------------------------------------- duty clerk
def test_30_clerk_forced_password_change(ui):
    ui.login("clerk1", ui.temporary_password)
    assert ui.app.session.role == "Duty Clerk"
    dialog = ui.dialog()
    assert dialog.forced
    ui.shot("20_forced_password", dialog)
    components.set_entry(dialog.current, ui.temporary_password)
    components.set_entry(dialog.new, "short")
    components.set_entry(dialog.confirm, "short")
    dialog.save_button.invoke()
    ui.pump()
    assert dialog.banner.kind == "error"
    components.set_entry(dialog.new, CLERK_PASSWORD)
    components.set_entry(dialog.confirm, CLERK_PASSWORD)
    dialog.save_button.invoke()
    assert ui.no_dialog_open()
    assert not ui.app.session.must_change_password


def test_31_clerk_sees_only_clerk_screens(ui):
    assert set(ui.app.sidebar.buttons) == CLERK_SCREENS
    ui.shot("21_clerk_dashboard")


@pytest.mark.parametrize("key", ["users", "settings", "audit", "backup"])
def test_32_clerk_cannot_open_admin_screens(ui, key):
    ui.error_messages.clear()
    ui.app.navigate(key)
    ui.pump()
    assert ui.app.active_key != key and ui.error_messages
    assert ui.services.db.scalar(
        "SELECT COUNT(*) FROM audit_logs WHERE action = 'ACCESS_DENIED' AND entity_ref = ?", (key,)) >= 1


def test_33_every_clerk_screen_opens_and_buttons_have_actions(ui):
    for key in CLERK_SCREENS:
        for button in all_buttons(ui.screen(key)):
            assert button.cget("command") is not None, f"Dead button {button.cget('text')!r} on {key}"


def test_34_clerk_sees_ids_but_not_names(ui):
    screen = ui.screen("personnel")
    titles = [column.title for column in screen.table.columns]
    assert "Name" not in titles and "Personnel ID" in titles
    assert not hasattr(screen, "add_button")
    ui.shot("22_clerk_personnel")


def test_40_add_schedule_with_validation(ui):
    screen = ui.screen("schedules")
    ui.shot("05_schedules")
    screen.add_button.invoke()
    dialog = ui.dialog()
    ui.shot("05_schedule_dialog", dialog)
    dialog.save_button.invoke()
    ui.pump()
    assert dialog.banner.kind == "error"
    start = datetime.now() + timedelta(days=30)
    dialog.person.set("P-1003")
    assert dialog.person.found
    dialog.start_date.set(start.date())
    components.set_entry(dialog.start_time, "22:00")
    dialog.end_date.set(start.date())
    components.set_entry(dialog.end_time, "06:00")
    dialog._update_preview()
    assert "must be after start" in dialog.preview.cget("text")
    dialog.save_button.invoke()
    ui.pump()
    assert "overnight" in dialog.banner.message
    dialog.end_date.set((start + timedelta(days=1)).date())
    dialog._update_preview()
    assert "8h 00m" in dialog.preview.cget("text") and "crosses midnight" in dialog.preview.cget("text")
    dialog.save_button.invoke()
    assert ui.no_dialog_open()
    assert screen.banner.kind == "success"


def test_41_edit_and_delete_schedule(ui):
    screen = ui.screen("schedules")
    bar = screen.filter_bar
    components.set_entry(bar.personnel_entry, "P-1003")
    screen.status_menu.set("Planned")
    screen.refresh()
    ui.pump()
    screen.table.select_first()
    ui.pump()
    row = screen.table.selected()
    screen.edit_button.invoke()
    dialog = ui.dialog()
    dialog.status.set("Cancelled")
    dialog.save_button.invoke()
    assert ui.no_dialog_open()
    screen.status_menu.set("Cancelled")
    screen.refresh()
    ui.pump()
    screen.table.select_first()
    ui.pump()
    assert screen.table.selected()["id"] == row["id"]
    ui.confirm_answer = True
    screen.delete_button.invoke()
    ui.pump()
    assert not screen.table.rows
    screen.status_menu.set("All")
    bar.reset_button.invoke()
    ui.pump()


def test_42_add_duty_record_linked_to_schedule(ui):
    session = ui.app.session
    start = datetime.now() - timedelta(hours=30)
    duty = ui.services.duty
    # P-1004 is one of the personnel with a free slot just before today.
    for existing in duty.list_records(session, ReportFilter(personnel_code="P-1004"), limit=3):
        if existing["end_at"] > start.strftime("%Y-%m-%dT%H:%M:%S"):
            duty.delete_record(session, existing["id"])
    schedule_id = duty.add_schedule(session, "P-1004", start.date().isoformat(), start.strftime("%H:%M"),
                                    (start + timedelta(hours=8)).date().isoformat(),
                                    (start + timedelta(hours=8)).strftime("%H:%M"), "Training")
    screen = ui.screen("records")
    ui.shot("06_records")
    screen.add_button.invoke()
    dialog = ui.dialog()
    dialog.person.set("P-1004")
    options = [text for text, item in dialog.schedules.items() if item["id"] == schedule_id]
    assert options
    dialog.schedule_menu.set(options[0])
    dialog._schedule_chosen(options[0])
    ui.pump()
    assert dialog.duty_type.get() == "Training"
    assert "8h 00m" in dialog.preview.cget("text")
    ui.shot("06_record_dialog", dialog)
    dialog.save_button.invoke()
    assert ui.no_dialog_open()
    assert screen.banner.kind == "success"
    saved = duty.list_records(session, ReportFilter(personnel_code="P-1004"), limit=1)[0]
    assert saved["schedule_id"] == schedule_id


def test_43_duty_record_edit_delete_and_summaries(ui):
    screen = ui.screen("records")
    components.set_entry(screen.filter_bar.personnel_entry, "P-1004")
    screen.refresh()
    ui.pump()
    before = len(screen.table.rows)
    screen.table.select_first()
    ui.pump()
    screen.edit_button.invoke()
    dialog = ui.dialog()
    assert dialog.person.combo.cget("state") == "disabled"
    dialog.save_button.invoke()
    assert ui.no_dialog_open()
    screen.table.select_first()
    ui.pump()
    ui.confirm_answer = False
    screen.delete_button.invoke()
    ui.pump()
    screen.refresh()
    ui.pump()
    assert len(screen.table.rows) == before
    assert screen.weekly.rows and screen.monthly.rows
    screen.tabs.set("Weekly summary")
    ui.shot("06_records_weekly")
    screen.tabs.set("Records")
    screen.filter_bar.reset_button.invoke()
    ui.pump()


def test_44_table_sorting_works(ui):
    screen = ui.screen("records")
    screen.table._sort_by("minutes")
    screen.table._sort_by("minutes")
    screen.table._sort_by("rest_before_minutes")
    screen.table._sort_by("personnel_code")
    ui.pump()


def test_50_paper_entry_validation(ui):
    screen = ui.screen("paper")
    ui.shot("08_paper_entry")
    screen.save_button.invoke()
    ui.pump()
    assert screen.banner.kind == "error"
    screen.person.set("P-1005")
    assert screen.person.found
    screen.save_button.invoke()
    ui.pump()
    assert "rating" in screen.banner.message


def test_51_paper_entry_with_keyboard_and_save(ui):
    screen = ui.screen("paper")
    moment = datetime.now() - timedelta(minutes=5)
    screen.person.set("P-1005")
    screen.date.set(moment.date())
    components.set_entry(screen.time, moment.strftime("%H:%M"))
    screen.save_button.focus_set()
    ui.pump()

    class KeyEvent:
        def __init__(self, char):
            self.char = char

    for char in "42241":
        screen._on_key(KeyEvent(char))
    assert [s.get() for s in screen.selectors.values()] == ["4", "2", "2", "4", "1"]
    screen.comments.insert("1.0", "Fictional comment")
    ui.shot("08_paper_entry_filled")
    ui.confirm_answer = True
    screen.save_button.invoke()
    ui.pump(0.2)
    assert screen.banner.kind == "success" and "P-1005" in screen.banner.message
    assert screen.person.get() == ""
    assert all(not selector.get() for selector in screen.selectors.values())
    saved = ui.services.wellbeing.list(ui.app.session, ReportFilter(personnel_code="P-1005"), limit=1)[0]
    assert saved["source"] == "Paper" and saved["energy"] == 4 and saved["comments"] == "Fictional comment"
    assert saved["entered_by_name"] == "clerk1"


def test_52_paper_same_day_warning_flow(ui):
    screen = ui.screen("paper")
    moment = datetime.now() - timedelta(minutes=2)

    def fill():
        screen.person.set("P-1005")
        screen.date.set(moment.date())
        components.set_entry(screen.time, moment.strftime("%H:%M"))
        for selector in screen.selectors.values():
            selector.set("3")

    previous = ui.services.wellbeing.list(ui.app.session, ReportFilter(personnel_code="P-1005"), limit=1)[0]
    if previous["submitted_at"][:16] == moment.strftime("%Y-%m-%dT%H:%M"):
        moment -= timedelta(minutes=1)
    if moment.date().isoformat() != previous["submitted_at"][:10]:
        pytest.skip("The clock crossed midnight during the test")
    fill()
    ui.confirm_answer = False
    screen.save_button.invoke()
    ui.pump()
    assert screen.banner.kind == "warning" and "Not saved" in screen.banner.message
    assert ui.confirm_messages[-1].startswith("P-1005 already has a response")
    ui.confirm_answer = True
    screen.save_button.invoke()
    ui.pump()
    assert screen.banner.kind == "success"
    flagged = ui.services.wellbeing.list(ui.app.session, ReportFilter(personnel_code="P-1005"), duplicates_only=True)
    assert len(flagged) >= 2


def test_53_blank_paper_form_pdf(ui):
    screen = ui.screen("paper")
    path = ui.folder / "blank_form.pdf"
    ui.next_save_path = str(path)
    screen.blank_button.invoke()
    ui.pump(0.2)
    assert path.read_bytes().startswith(b"%PDF") and screen.banner.kind == "success"


def test_60_wellbeing_review_and_filters(ui):
    screen = ui.screen("wellbeing")
    ui.shot("09_wellbeing")
    assert screen.table.rows
    screen.duplicates_only.set(True)
    screen.refresh()
    ui.pump()
    assert all(row["possible_duplicate"] for row in screen.table.rows.values())
    screen.duplicates_only.set(False)
    screen.filter_bar.source_menu.set("Paper")
    screen.review_menu.set("Pending")
    screen.refresh()
    ui.pump()
    screen.table.select_first()
    ui.pump()
    chosen = screen.table.selected()
    assert chosen["source"] == "Paper" and "Comments:" in screen.details.get_text()
    screen.review_button.invoke()
    ui.pump()
    assert screen.banner.kind == "success"
    assert all(row["id"] != chosen["id"] for row in screen.table.rows.values())
    screen.review_menu.set("All")
    screen.refresh()
    ui.pump()


def test_61_online_response_cannot_be_corrected_from_ui(ui):
    screen = ui.screen("wellbeing")
    screen.filter_bar.source_menu.set("Google Form")
    screen.refresh()
    ui.pump()
    screen.table.select_first()
    ui.pump()
    assert screen.correct_button.cget("state") == "disabled"
    assert screen.delete_button.cget("state") == "disabled"
    screen.filter_bar.source_menu.set("All")


def test_62_correct_and_delete_paper_response(ui):
    screen = ui.screen("wellbeing")
    components.set_entry(screen.filter_bar.personnel_entry, "P-1005")
    screen.filter_bar.source_menu.set("Paper")
    screen.refresh()
    ui.pump()
    screen.table.select_first()
    ui.pump()
    screen.correct_button.invoke()
    dialog = ui.dialog()
    ui.shot("09_correction_dialog", dialog)
    dialog.selectors["fatigue"].set("5")
    dialog.save_button.invoke()
    ui.pump()
    assert "Reason" in dialog.banner.message
    components.set_entry(dialog.reason, "Typed the wrong rating")
    dialog.save_button.invoke()
    assert ui.no_dialog_open()
    assert screen.banner.kind == "success"
    screen.table.select_first()
    ui.pump()
    assert "Corrected by clerk1" in screen.details.get_text()

    before = len(screen.table.rows)
    screen.delete_button.invoke()
    dialog = ui.dialog()
    ui.shot("09_delete_dialog", dialog)
    dialog.delete_button.invoke()
    ui.pump()
    assert dialog.banner.kind == "error"
    components.set_entry(dialog.reason, "Entered for the wrong person")
    dialog.delete_button.invoke()
    assert ui.no_dialog_open()
    assert len(screen.table.rows) == before - 1
    screen.filter_bar.reset_button.invoke()
    ui.pump()


def test_63_csv_import_through_screen(ui):
    header = ["Timestamp", "Personnel ID", "How was your sleep quality?", "How much fatigue are you experiencing?",
              "How would you rate your current stress level?", "How would you rate your energy level?",
              "How is your overall wellbeing today?", "Comments (optional)"]
    moment = datetime.now() - timedelta(days=1)
    rows = [header, [moment.strftime("%Y-%m-%d %H:%M:%S"), "P-1006", 4, 2, 2, 4, 4, ""],
            [moment.strftime("%Y-%m-%d %H:%M:%S"), "P-9999", 4, 2, 2, 4, 4, ""]]
    path = ui.folder / "responses.csv"
    path.write_text("\n".join(",".join(f'"{cell}"' for cell in row) for row in rows), encoding="utf-8")
    screen = ui.screen("sheets")
    ui.next_open_path = str(path)
    screen.csv_button.invoke()
    ui.pump(0.2)
    assert screen.banner.kind == "warning" and "1 new response" in screen.banner.message
    assert [row["row_number"] for row in screen.rejections.rows.values()] == [3]
    ui.shot("07_sheets_rejected")
    screen.tabs.set("Sync history")
    ui.shot("07_sheets_history")
    # Repeating the same file adds nothing.
    screen.csv_button.invoke()
    ui.pump(0.2)
    assert "0 new response" in screen.banner.message


def test_64_sync_runs_on_background_thread_and_reports_offline(ui, monkeypatch):
    """Fully configured but offline: the failure is friendly and the window stays usable."""
    import json

    from core.errors import SyncOffline
    from modules import google_sheets

    key = ui.folder / "fake_key.json"
    key.write_text(json.dumps({"type": "service_account", "client_email": "x@example.invalid",
                               "private_key": "not-a-real-key", "token_uri": "https://example.invalid"}))
    monkeypatch.setenv("PWP_GOOGLE_CREDENTIALS_FILE", str(key))

    def offline(self, _sheet_id, _range):
        raise SyncOffline("Google could not be reached. Check the internet connection and try again.")

    monkeypatch.setattr(google_sheets.GoogleSheetsClient, "fetch_rows", offline)
    screen = ui.screen("sheets")
    screen.refresh()
    ui.pump()
    assert screen.status_values["credentials"].cget("text") == "Configured"
    screen.sync_button.invoke()
    ui.pump(0.1)
    for _ in range(40):
        if screen.worker is None or not screen.worker.is_alive():
            break
        ui.pump(0.05)
    ui.pump(0.4)
    assert screen.banner.kind == "error" and "internet" in screen.banner.message
    assert screen.sync_button.cget("state") == "normal"
    ui.shot("07_sheets_offline")


def test_65_sync_success_through_screen(ui, monkeypatch):
    import json

    from modules import google_sheets

    key = ui.folder / "fake_key.json"
    key.write_text(json.dumps({"type": "service_account", "client_email": "x@example.invalid",
                               "private_key": "not-a-real-key", "token_uri": "https://example.invalid"}))
    monkeypatch.setenv("PWP_GOOGLE_CREDENTIALS_FILE", str(key))
    moment = datetime.now() - timedelta(days=2)
    serial = (moment.replace(microsecond=0) - google_sheets.SERIAL_EPOCH).total_seconds() / 86400
    header = ["Timestamp", "Personnel ID", "How was your sleep quality?", "How much fatigue are you experiencing?",
              "How would you rate your current stress level?", "How would you rate your energy level?",
              "How is your overall wellbeing today?", "Comments (optional)"]
    monkeypatch.setattr(google_sheets.GoogleSheetsClient, "fetch_rows",
                        lambda self, _i, _r: [header, [serial, "P-1007", 4, 2, 2, 4, 4, "Fictional online"]])
    screen = ui.screen("sheets")
    screen.sync_button.invoke()
    ui.pump(0.1)
    for _ in range(40):
        if screen.worker is None or not screen.worker.is_alive():
            break
        ui.pump(0.05)
    ui.pump(0.4)
    assert screen.banner.kind == "success" and "1 new response" in screen.banner.message
    assert screen.status_values["last_success"].cget("text") != "Never"


def test_70_rest_analysis_screen(ui):
    screen = ui.screen("analysis")
    ui.pump(0.3)
    ui.shot("10_analysis")
    assert screen.summary.rows and screen.rest_table.rows
    text = " ".join(" ".join(row["indicators"]) + row["band"] for row in screen.summary.rows.values()).lower()
    for banned in ("unfit", "diagnos", "medically"):
        assert banned not in text
    assert "repeated" in text
    screen.tabs.set("Rest intervals")
    ui.shot("10_analysis_rest")
    screen.tabs.set("Charts")
    ui.pump(0.3)
    assert screen.chart_rest.figure is not None and screen.chart_fatigue.figure is not None
    ui.shot("10_analysis_charts")
    screen.tabs.set("Personnel summary")


def test_71_reports_generate_every_type(ui):
    from modules.reports import REPORT_TYPES
    screen = ui.screen("reports")
    for report_type in REPORT_TYPES:
        screen.report_menu.set(report_type)
        screen.filter_bar.apply_button.invoke()
        ui.pump(0.2)
        assert screen.report.report_type == report_type
        assert screen.table.rows, report_type
        assert "Reporting period: All recorded dates" in screen.info.get_text()
    screen.report_menu.set(REPORT_TYPES[0])
    screen.filter_bar.apply_button.invoke()
    ui.pump(0.3)
    ui.shot("11_reports_table")
    screen.tabs.set("Charts")
    ui.pump(0.4)
    assert screen.chart_panels[0].figure is not None
    ui.shot("11_reports_charts")
    screen.tabs.set("Table")


def test_72_reports_export_csv_and_pdf(ui):
    screen = ui.screen("reports")
    csv_path = ui.folder / "report.csv"
    ui.next_save_path = str(csv_path)
    screen.csv_button.invoke()
    ui.pump(0.2)
    assert csv_path.exists() and screen.banner.kind == "success"

    pdf_path = ui.folder / "report.pdf"
    ui.next_save_path = str(pdf_path)
    screen.pdf_button.invoke()
    dialog = ui.dialog()
    ui.shot("11_reports_pdf_dialog", dialog)
    components.set_entry(dialog.password, "short")
    dialog.export_button.invoke()
    ui.pump(0.2)
    assert dialog.banner.kind == "error"
    assert not pdf_path.exists()
    components.set_entry(dialog.password, "Report-Pass-1")
    dialog.export_button.invoke()
    assert ui.no_dialog_open()
    assert b"/Encrypt" in pdf_path.read_bytes()
    assert screen.history.rows
    screen.tabs.set("Export history")
    ui.shot("11_reports_history")
    screen.tabs.set("Table")


def test_73_reports_filter_error_and_empty_result(ui):
    screen = ui.screen("reports")
    bar = screen.filter_bar
    components.set_entry(bar.personnel_entry, "!!")
    bar.apply_button.invoke()
    ui.pump()
    assert screen.banner.kind == "error"
    components.set_entry(bar.personnel_entry, "P-9999")
    bar.apply_button.invoke()
    ui.pump(0.2)
    assert not screen.table.rows
    ui.shot("11_reports_empty")
    bar.reset_button.invoke()
    ui.pump(0.2)


def test_74_change_own_password_from_sidebar(ui):
    ui.app.sidebar.password_button.invoke()
    dialog = ui.dialog()
    components.set_entry(dialog.current, "Wrong-Pass-2026")
    components.set_entry(dialog.new, "Clerk-Pass-2027")
    components.set_entry(dialog.confirm, "Clerk-Pass-2027")
    dialog.save_button.invoke()
    ui.pump()
    assert "incorrect" in dialog.banner.message
    dialog.close()
    assert ui.no_dialog_open()
    assert ui.app.session is not None  # Cancelling a voluntary change does not log out.


# ------------------------------------------------------------------- session and backup
def test_80_session_timeout_returns_to_login(ui):
    session = ui.app.session
    session.last_activity -= session.timeout_seconds + 1
    ui.app._check_session()
    ui.pump()
    assert ui.app.session is None
    assert "inactivity" in ui.app.current_view.banner.message
    ui.shot("01_login_timeout")
    assert ui.services.db.scalar("SELECT COUNT(*) FROM audit_logs WHERE action = 'SESSION_TIMEOUT'") == 1


def test_81_lockout_message_on_login_screen(ui):
    for _ in range(5):
        ui.login("ghost-user", "Wrong-Pass-2026")
    ui.login("ghost-user", "Wrong-Pass-2026")
    assert "Too many failed attempts" in ui.app.current_view.banner.message


def test_82_backup_create_verify_restore(ui):
    ui.login("admin", ADMIN_PASSWORD)
    assert ui.app.session.role == "Administrator"
    screen = ui.screen("backup")
    ui.shot("14_backup_empty")
    components.set_entry(screen.create_pass, "short")
    components.set_entry(screen.create_confirm, "different")
    screen.backup_button.invoke()
    ui.pump()
    assert "do not match" in screen.banner.message
    components.set_entry(screen.create_confirm, "short")
    screen.backup_button.invoke()
    ui.pump()
    assert "at least" in screen.banner.message

    components.set_entry(screen.create_pass, BACKUP_PASSPHRASE)
    components.set_entry(screen.create_confirm, BACKUP_PASSPHRASE)
    screen.backup_button.invoke()
    ui.pump(0.5)
    assert screen.banner.kind == "success"
    assert screen.table.rows
    screen.table.select_first()
    ui.pump()
    assert screen.restore_path.get().endswith(".pwpbak")
    ui.shot("14_backup")

    components.set_entry(screen.restore_pass, "wrong-passphrase-value")
    screen.verify_button.invoke()
    ui.pump(0.5)
    assert screen.banner.kind == "error" and "passphrase" in screen.banner.message
    components.set_entry(screen.restore_pass, BACKUP_PASSPHRASE)
    screen.verify_button.invoke()
    ui.pump(0.5)
    assert screen.banner.kind == "success"

    # A record added after the backup should vanish on restore.
    ui.services.personnel.create(ui.app.session, "P-8888", "After Backup")
    ui.confirm_answer = False
    screen.restore_button.invoke()
    ui.pump()
    assert ui.app.session is not None
    ui.confirm_answer = True
    screen.restore_button.invoke()
    ui.pump(0.6)
    assert ui.app.session is None
    view = ui.app.current_view
    assert "Backup restored" in view.banner.message
    ui.shot("14_restored")

    ui.login("admin", ADMIN_PASSWORD)
    codes = {row["personnel_code"] for row in ui.services.personnel.list(ui.app.session)}
    assert "P-8888" not in codes and "P-1001" in codes


def test_83_save_as_backup_path_validation(ui):
    screen = ui.screen("backup")
    components.set_entry(screen.create_pass, BACKUP_PASSPHRASE)
    components.set_entry(screen.create_confirm, BACKUP_PASSPHRASE)
    ui.next_save_path = str(ui.folder / "chosen.txt")
    screen.backup_as_button.invoke()
    ui.pump(0.2)
    assert screen.banner.kind == "error"
    ui.next_save_path = str(ui.folder / "chosen.pwpbak")
    screen.backup_as_button.invoke()
    ui.pump(0.5)
    assert (ui.folder / "chosen.pwpbak").exists()


def test_84_unexpected_errors_show_a_generic_message(ui):
    """Internal details never reach the user."""
    from ui.app_window import App
    ui.error_messages.clear()
    try:
        raise RuntimeError(r"secret path C:\Users\someone\data.db")
    except RuntimeError as error:
        App.report_callback_exception(ui.app, type(error), error, error.__traceback__)
    assert ui.error_messages
    assert not re.search(r"secret|Users|data\.db", " ".join(ui.error_messages))


def test_90_last_screenshots_at_minimum_window_size(ui):
    from ui.app_window import MIN_HEIGHT, MIN_WIDTH
    ui.app.geometry(f"{MIN_WIDTH}x{MIN_HEIGHT}")
    ui.pump(0.4)
    for key in ("dashboard", "wellbeing", "reports", "users"):
        ui.screen(key)
        ui.pump(0.3)
        ui.shot(f"min_{key}")
