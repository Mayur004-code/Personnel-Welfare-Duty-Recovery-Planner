"""Drive the actual welfare widgets, asynchronous refresh and review dialogs."""
from __future__ import annotations

import time
import tkinter as tk

import pytest

from ui.app_window import App
from ui.components import set_entry
from ui.welfare_screen import AlertSettingsDialog, ReviewDialog
from tests.test_welfare_review import duty, response


def pump(app, predicate=lambda: True, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.update()
        if predicate():
            app.update_idletasks()
            return
        time.sleep(.01)
    raise AssertionError('UI operation did not finish in time')


def test_welfare_window_filters_review_history_refresh_and_permissions(services, admin, clerk, person, tmp_path):
    duty(services, clerk, person, day=4, hours=12)
    try:
        app = App(services)
    except tk.TclError as error:
        pytest.skip(f'No display: {error}')
    errors = []
    app.report_callback_exception = lambda *details: errors.append(details)
    try:
        app.on_login(admin)
        app.geometry('1240x700')
        assert 'welfare' in app.sidebar.buttons
        app.navigate('welfare')
        screen = app.screens['welfare']
        pump(app, lambda: screen._future is None and screen._data is not None)
        assert screen.tiles['total'].value.cget('text') == '2'
        assert screen.tiles['attention'].value.cget('text') == '1'
        assert len(screen.table.rows) == 1
        set_entry(screen.search, 'no such person')
        screen.apply_filters()
        assert not screen.table.rows
        set_entry(screen.search, 'Fictional One')
        screen.apply_filters()
        assert len(screen.table.rows) == 1
        set_entry(screen.search, '')
        screen.show_all.set(True)
        screen.apply_filters()
        assert len(screen.table.rows) == 2
        screen.show_all.set(False)
        screen.apply_filters()
        screen.table._sort_by('attention_level')
        screen.table.select_first()
        screen.table.tree.xview_moveto(1)
        pump(app, lambda: bool(screen.table._row_buttons))
        next(iter(screen.table._row_buttons.values())).invoke()
        pump(app, lambda: screen._future is None)
        dialog = next(w for w in app.winfo_children() if isinstance(w, ReviewDialog))
        assert dialog.row['personnel_code'] == person
        assert dialog.manage_button.cget('state') == 'normal'
        dialog.manage_button.invoke()
        assert dialog.tabs.get() == 'Review Management'
        dialog.status_menu.set('Resolved')
        dialog.notes.insert('1.0', 'done')
        dialog.save_button.invoke()
        pump(app, lambda: screen._future is None)
        assert dialog.banner.kind == 'error'
        dialog.notes.delete('1.0', 'end')
        dialog.notes.insert('1.0', 'Follow-up initiated and assigned to reviewer.')
        dialog.status_menu.set('In Review')
        dialog.save_button.invoke()
        pump(app, lambda: screen._future is None)
        assert dialog.row['status'] == 'In Review'
        assert dialog.banner.kind == 'success'
        dialog.notes.insert('1.0', 'Follow-up completed and rest consideration documented.')
        dialog.status_menu.set('Resolved')
        dialog.save_button.invoke()
        pump(app, lambda: screen._future is None)
        assert dialog.row['status'] == 'Resolved'
        assert len(dialog.history_table.rows) == 3
        dialog.history_table.select_first()
        dialog._history_selected()
        assert 'completed' in dialog.history_notes.get('1.0', 'end')
        assert 'Evidence at this event' in dialog.history_notes.get('1.0', 'end')
        dialog.close()
        screen.table.tree.xview_moveto(0)
        response(services, clerk, person, day=2, fatigue=5)
        pump(app, lambda: screen._future is None and screen._data['counts']['resolved'] == 0)
        assert screen._data['counts']['pending'] == 1
        screen.open_settings()
        settings_dialog = next(w for w in app.winfo_children() if isinstance(w, AlertSettingsDialog))
        set_entry(settings_dialog.inputs['welfare_high_stress_rating'], '9')
        settings_dialog.save()
        assert settings_dialog.banner.kind == 'error'
        set_entry(settings_dialog.inputs['welfare_high_stress_rating'], '5')
        settings_dialog.save()
        pump(app, lambda: screen._future is None)
        assert services.settings.get('welfare_high_stress_rating') == 5
        # Save a visual artifact using fictional test data only.
        from PIL import ImageGrab
        app.attributes('-topmost', True)
        app.lift()
        ready = time.monotonic() + .4
        pump(app, lambda: time.monotonic() >= ready)
        ImageGrab.grab((app.winfo_rootx(), app.winfo_rooty(), app.winfo_rootx()+app.winfo_width(),
                        app.winfo_rooty()+app.winfo_height())).save(tmp_path/'welfare_screen.png')
        assert screen.review_button.winfo_rooty() + screen.review_button.winfo_height() <= app.winfo_rooty() + app.winfo_height()
        assert screen.result_label.winfo_ismapped()
        app.attributes('-topmost', False)
        app.logout()
        app.on_login(clerk)
        assert 'welfare' not in app.sidebar.buttons
        assert not errors, [repr(e[1]) for e in errors]
    finally:
        app.on_close()
