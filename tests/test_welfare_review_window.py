"""Real Windows review-window regressions: visibility, input, failures and persistence."""
from __future__ import annotations

import ctypes
import json
import os
import sys
import threading
import time
import tkinter as tk
from ctypes import wintypes
from pathlib import Path

import pytest

from core.errors import AppError
from modules.services import build_services
from modules.welfare_rules import HIGH
from tests.conftest import ADMIN_PASSWORD
from tests.test_welfare_review import duty, response
from ui.app_window import App
from ui.welfare_screen import ReviewDialog


def pump(app, predicate=lambda: True, timeout=10, minimum=.04):
    start = time.monotonic()
    while time.monotonic()-start < timeout:
        app.update()
        if time.monotonic()-start >= minimum and predicate():
            return
        time.sleep(.005)
    raise AssertionError('The GUI did not finish the review action within the timeout.')


def native_close(window):
    """Send the same Windows message as the title-bar X button."""
    if sys.platform == 'win32':
        user = ctypes.WinDLL('user32')
        user.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        user.GetAncestor.restype = wintypes.HWND
        user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        hwnd = user.GetAncestor(window.winfo_id(), 2)
        assert user.PostMessageW(hwnd, 0x0010, 0, 0)
    else:
        window.tk.call(window.protocol('WM_DELETE_WINDOW'))


@pytest.fixture
def review_app(services, admin, clerk, person):
    duty(services, clerk, person, day=4, hour=8, hours=12)
    duty(services, clerk, person, day=3, hour=2, hours=4)
    response(services, clerk, person, day=2, fatigue=5)
    duty(services, clerk, 'P-1002', day=4, hours=12)  # No wellbeing responses.
    try:
        app = App(services)
    except tk.TclError as error:
        if sys.platform == 'win32':
            raise
        pytest.skip(f'GUI display unavailable: {error}')
    errors, ticks = [], []
    app.report_callback_exception = lambda *details: errors.append(details)
    def tick():
        ticks.append(time.monotonic())
        app._review_test_tick = app.after(10, tick)
    app._review_test_tick = app.after(10, tick)
    app.on_login(admin)
    app.geometry('1240x700')
    app.navigate('welfare')
    screen = app.screens['welfare']
    pump(app, lambda: screen._future is None and screen._data is not None)
    yield app, screen, ticks
    try:
        if app.winfo_exists():
            app.after_cancel(app._review_test_tick)
            app.on_close()
    except tk.TclError:
        pass
    screen._executor.shutdown(wait=True, cancel_futures=True)
    assert not errors, [type(e[1]).__name__ for e in errors]


def open_review(app, screen, code='P-1001'):
    for iid, row in screen.table.rows.items():
        if row['personnel_code'] == code:
            screen.table.tree.selection_set(iid)
            break
    pump(app)
    screen.review_button.invoke()
    pump(app, lambda: screen._future is None and screen._review_dialog is not None)
    dialog = screen._review_dialog
    pump(app, lambda: dialog.winfo_viewable(), minimum=.15)
    assert dialog.state() == 'normal'
    assert app.grab_current() is None
    return dialog


def test_toolbar_opens_visible_high_priority_details_and_main_navigation_remains_live(review_app):
    app, screen, ticks = review_app
    dialog = open_review(app, screen)
    assert dialog.row['attention_level'] == HIGH
    assert 'P-1001' in dialog.identity.get_text() and 'Fictional One' in dialog.identity.get_text()
    assert dialog.row['indicators'] and dialog.row['total_duty_minutes'] > 0
    assert dialog.row['latest_response'] is not None
    assert dialog.close_button.winfo_viewable()
    assert dialog.manage_button.winfo_viewable()
    assert dialog.close_button.winfo_rooty()+dialog.close_button.winfo_height() <= dialog.winfo_rooty()+dialog.winfo_height()
    if os.environ.get('PWP_REVIEW_SCREENSHOT_DIR'):
        from PIL import ImageGrab
        dialog.attributes('-topmost', True)
        dialog.lift()
        pump(app, minimum=.25)
        ImageGrab.grab((dialog.winfo_rootx(),dialog.winfo_rooty(),dialog.winfo_rootx()+dialog.winfo_width(),
                        dialog.winfo_rooty()+dialog.winfo_height())).save(
            Path(os.environ['PWP_REVIEW_SCREENSHOT_DIR'])/'review_window_fixed.png')
        dialog.attributes('-topmost', False)
    before = len(ticks)
    app.navigate('personnel')
    pump(app, minimum=.15)
    assert app.active_key == 'personnel' and len(ticks) > before
    assert dialog.winfo_viewable()
    dialog.close_button.invoke()
    pump(app)
    assert screen._review_dialog is None and app.grab_current() is None


def test_window_stays_on_screen_and_uses_nonblocking_windows_titlebar(review_app):
    app, screen, _ = review_app
    dialog = open_review(app, screen)
    assert dialog._deactivate_windows_window_header_manipulation
    assert dialog.winfo_rootx() >= 0 and dialog.winfo_rooty() >= 0
    assert dialog.winfo_rootx()+dialog.winfo_width() <= dialog.winfo_screenwidth()
    assert dialog.winfo_rooty()+dialog.winfo_height() < dialog.winfo_screenheight()
    assert dialog._modal is False


def test_repeated_open_close_and_both_close_controls(review_app):
    app, screen, ticks = review_app
    for index in range(5):
        dialog = open_review(app, screen)
        if index % 2:
            native_close(dialog)
        else:
            dialog.close_button.invoke()
        pump(app, lambda: screen._review_dialog is None)
        assert app.grab_current() is None
        before = len(ticks)
        app.navigate('dashboard')
        app.navigate('welfare')
        pump(app, minimum=.08)
        assert len(ticks) > before


def test_no_selection_has_helpful_message_and_no_window(review_app):
    app, screen, _ = review_app
    screen.table.tree.selection_remove(*screen.table.tree.selection())
    pump(app)
    screen.open_review()
    assert screen._review_dialog is None
    assert 'Select a personnel record' in screen.banner.message
    assert app.grab_current() is None


def test_rapid_clicks_open_one_window_and_preserve_unsaved_notes(review_app):
    app, screen, _ = review_app
    screen.table.select_first()
    pump(app)
    for delay in (0,10,30,80,160,240,320):
        app.after(delay, screen.open_review)
    pump(app, lambda: screen._future is None and screen._review_dialog is not None, minimum=.6)
    windows = [w for w in app.winfo_children() if isinstance(w, ReviewDialog)]
    assert len(windows) == 1 and windows[0].winfo_viewable()
    windows[0].notes.insert('1.0', 'Unsaved follow-up draft')
    for _ in range(10):
        screen.open_review()
    pump(app)
    assert screen._review_dialog is windows[0]
    assert windows[0].notes.get('1.0','end').strip() == 'Unsaved follow-up draft'


def test_status_changes_history_and_restart_persistence(review_app, services, admin):
    app, screen, ticks = review_app
    dialog = open_review(app, screen)
    assert dialog.row['status'] == 'Pending'
    for status, notes in [('In Review', 'Review initiated and follow-up assigned.'),
                          ('Resolved', 'Review completed and rest consideration documented.')]:
        dialog.tabs.set('Review Management')
        dialog.status_menu.set(status)
        dialog.reviewer_menu.set(admin.username)
        dialog.notes.insert('1.0', notes)
        before = len(ticks)
        dialog.save_button.invoke()
        dialog.save()  # A duplicate click while saving must not write another event.
        assert dialog._busy
        pump(app, lambda: screen._future is None and not dialog._busy)
        assert len(ticks) > before and dialog.row['status'] == status
        assert dialog.banner.kind == 'success' and dialog.winfo_viewable()
    case_id = dialog.row['case_id']
    events = services.welfare.history(admin, case_id)
    assert len(events) == 3
    assert events[0]['reviewer_user_id'] == admin.user_id and events[0]['reviewer_username'] == admin.username
    assert events[0]['previous_status'] == 'In Review' and events[0]['new_status'] == 'Resolved'
    assert events[0]['occurred_at'] and 'documented' in events[0]['notes']
    assert json.loads(events[0]['evidence_json'])['attention_level'] == HIGH
    dialog.close_button.invoke()
    path = services.db.path
    app.after_cancel(app._review_test_tick)
    native_close(app)
    pump_until_closed(app)
    restarted = build_services(path)
    restarted_app = None
    try:
        session = restarted.auth.login('admin', ADMIN_PASSWORD)
        assert restarted.welfare.details(session, 'P-1001')['status'] == 'Resolved'
        assert len(restarted.welfare.history(session, case_id)) == 3
        restarted_app = App(restarted)
        restarted_app.on_login(session)
        restarted_app.navigate('welfare')
        restarted_screen = restarted_app.screens['welfare']
        pump(restarted_app, lambda: restarted_screen._future is None and restarted_screen._data is not None)
        reopened = open_review(restarted_app, restarted_screen)
        assert reopened.row['status'] == 'Resolved' and reopened.row['last_reviewed_at']
        assert len(reopened.history_table.rows) == 3
    finally:
        if restarted_app is not None:
            restarted_app.on_close()
        restarted.db.close()


def pump_until_closed(app):
    deadline = time.monotonic()+5
    while time.monotonic()<deadline:
        try:
            app.update()
            if not app.winfo_exists():
                return
        except tk.TclError:
            return
        time.sleep(.005)
    raise AssertionError('The main window did not close normally.')


def test_missing_wellbeing_records_still_open_and_close(review_app):
    app, screen, _ = review_app
    dialog = open_review(app, screen, 'P-1002')
    assert dialog.row['latest_response'] is None and dialog.row['responses'] == []
    assert dialog.row['status'] == 'Pending'
    native_close(dialog)
    pump(app, lambda: screen._review_dialog is None)
    assert app.grab_current() is None


def test_slow_worker_shows_loading_and_does_not_block_ui(review_app, monkeypatch):
    from modules.welfare_review import WelfareReviewService
    app, screen, ticks = review_app
    entered, release = threading.Event(), threading.Event()
    real_details = WelfareReviewService.details
    def slow(service, session, code):
        entered.set()
        assert release.wait(5)
        return real_details(service, session, code)
    monkeypatch.setattr(WelfareReviewService, 'details', slow)
    screen.table.select_first()
    pump(app)
    screen.open_review()
    try:
        pump(app, entered.is_set)
        assert 'Loading welfare review' in screen.result_label.get_text()
        assert screen.progress.winfo_ismapped()
        before = len(ticks)
        pump(app, minimum=.2)
        assert len(ticks) > before+2
        app.navigate('personnel')
        pump(app)
        assert app.active_key == 'personnel'
    finally:
        release.set()
    pump(app, lambda: screen._future is None)
    assert screen._review_dialog.winfo_viewable()


@pytest.mark.parametrize('error_type', [AppError, RuntimeError])
def test_loading_failure_unlocks_ui_and_can_retry(review_app, monkeypatch, caplog, error_type):
    from modules.welfare_review import WelfareReviewService
    app, screen, ticks = review_app
    real_details = WelfareReviewService.details
    def fail(*args):
        raise error_type('private-note-value')
    monkeypatch.setattr(WelfareReviewService, 'details', fail)
    screen.table.select_first()
    pump(app)
    screen.open_review()
    pump(app, lambda: screen._future is None)
    assert not screen._review_loading and screen._review_dialog is None
    assert app.grab_current() is None
    assert 'Could not open' in screen.banner.message
    assert 'private-note-value' not in caplog.text
    if error_type is RuntimeError:
        assert 'traceback:' in caplog.text and 'RuntimeError' in caplog.text
    monkeypatch.setattr(WelfareReviewService, 'details', real_details)
    assert open_review(app, screen).winfo_viewable()


def test_constructor_exception_destroys_partial_window_and_releases_grab(review_app, monkeypatch):
    app, screen, ticks = review_app
    original = ReviewDialog._build_widgets
    def fail(dialog, payload):
        dialog.grab_set()  # Even an unexpected grab must be cleaned up on failure.
        raise RuntimeError('private-note-value')
    monkeypatch.setattr(ReviewDialog, '_build_widgets', fail)
    screen.table.select_first()
    pump(app)
    screen.open_review()
    pump(app, lambda: screen._future is None)
    assert app.grab_current() is None
    assert not [w for w in app.winfo_children() if isinstance(w, ReviewDialog)]
    assert not screen._review_loading
    monkeypatch.setattr(ReviewDialog, '_build_widgets', original)
    assert open_review(app, screen).winfo_viewable()


def test_close_dialog_while_background_save_completes(review_app, services, admin, monkeypatch):
    from modules.welfare_review import WelfareReviewService
    app, screen, _ = review_app
    dialog = open_review(app, screen)
    entered, release = threading.Event(), threading.Event()
    real_update = WelfareReviewService.update_status
    def slow(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return real_update(*args, **kwargs)
    monkeypatch.setattr(WelfareReviewService, 'update_status', slow)
    dialog.status_menu.set('In Review')
    dialog.notes.insert('1.0','Follow-up initiated and reviewer assigned.')
    dialog.save()
    try:
        pump(app, entered.is_set)
        dialog.close_button.invoke()
        assert screen._review_dialog is None and app.grab_current() is None
    finally:
        release.set()
    pump(app, lambda: screen._future is None)
    assert services.welfare.details(admin, 'P-1001')['status'] == 'In Review'


def test_main_window_closes_normally_with_review_open(review_app):
    app, screen, _ = review_app
    open_review(app, screen)
    app.after_cancel(app._review_test_tick)
    native_close(app)
    pump_until_closed(app)
    assert screen._closing and screen._review_dialog is None
