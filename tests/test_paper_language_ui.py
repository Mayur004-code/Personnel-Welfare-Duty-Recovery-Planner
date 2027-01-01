"""Real Paper Entry widgets: Hindi rendering, preserved input, save, duplicates and restart."""
from __future__ import annotations

import os
import time
import tkinter as tk
from datetime import timedelta

import pytest

from modules.filters import ReportFilter
from modules.paper_language import ENGLISH, HINDI, HINDI_QUESTIONS, TEXT
from modules.reports import REPORT_WELLBEING
from modules.services import build_services
from tests.conftest import CLERK_PASSWORD, recent
from ui.app_window import App
from ui.components import set_entry


def pump(app, seconds=.08):
    deadline = time.monotonic()+seconds
    while time.monotonic() < deadline:
        app.update()
        time.sleep(.005)
    app.update_idletasks()


def open_app(services, session):
    try:
        app = App(services)
    except tk.TclError as error:
        pytest.skip(f'No display: {error}')
    errors = []
    app.report_callback_exception = lambda *details: errors.append(details)
    app.on_login(session)
    app.geometry('1240x700')
    app.navigate('paper')
    pump(app)
    return app, app.screens['paper'], errors


def test_language_switch_preserves_inputs_saves_same_ratings_and_restarts(services, admin, clerk, person, tmp_path):
    app, screen, errors = open_app(services, clerk)
    db_path = services.db.path
    try:
        original_questions = services.wellbeing.questions()
        assert screen.language == ENGLISH and screen.language_menu.get() == ENGLISH
        for number, question in enumerate(original_questions, 1):
            assert screen.question_labels[question['key']].cget('text') == f"{number}. {question['question_text']}"
        moment = recent(3, 18)
        screen.person.set(person)
        screen.date.set(moment.date())
        set_entry(screen.time, '18:00')
        screen.comments.insert('1.0', 'आज की टिप्पणी')
        screen.selectors['sleep'].set('4')
        screen.selectors['fatigue'].set('2')
        selectors_before = dict(screen.selectors)
        fields = (screen.person.get(), screen.date.get(), screen.time.get(), screen.comments.get('1.0', 'end'))
        total_changes = services.db.conn.total_changes
        for language in (HINDI, ENGLISH, HINDI):
            screen.language_menu._command(language)  # Same callback as choosing the dropdown item.
            pump(app)
            assert fields == (screen.person.get(), screen.date.get(), screen.time.get(), screen.comments.get('1.0', 'end'))
            assert screen.selectors == selectors_before
            assert [s.get() for s in screen.selectors.values()] == ['4', '2', '', '', '']
        assert services.db.conn.total_changes == total_changes
        assert services.wellbeing.questions() == original_questions
        for number, (key, translated) in enumerate(HINDI_QUESTIONS.items(), 1):
            assert screen.question_labels[key].cget('text') == f'{number}. {translated[0]}'
            assert screen.scale_labels[key].cget('text') == f'1 = {translated[1]}    5 = {translated[2]}'
        assert screen.instructions.cget('text') == TEXT[HINDI]['instructions']
        assert screen.question_labels['sleep'].cget('font')[0] == screen.hindi_font
        assert screen.hindi_font in ('Nirmala UI', 'Mangal', 'Noto Sans Devanagari', 'Arial Unicode MS', 'Segoe UI', 'TkDefaultFont')
        # Missing answers still fail through existing validation.
        screen.save_button.invoke()
        pump(app)
        assert screen.banner.kind == 'error'
        assert services.db.scalar('SELECT COUNT(*) FROM wellbeing_responses') == 0
        expected = dict(sleep=4, fatigue=2, stress=5, energy=1, wellbeing=3)
        for key, value in expected.items():
            screen.selectors[key].set(str(value))
        screenshot_dir = os.environ.get('PWP_PAPER_SCREENSHOT_DIR')
        if screenshot_dir:
            from PIL import ImageGrab
            from pathlib import Path
            app.attributes('-topmost', True)
            app.lift()
            pump(app, .4)
            ImageGrab.grab((app.winfo_rootx(),app.winfo_rooty(),app.winfo_rootx()+app.winfo_width(),
                            app.winfo_rooty()+app.winfo_height())).save(Path(screenshot_dir)/'paper_entry_hindi.png')
            app.attributes('-topmost', False)
        screen.save_button.invoke()
        pump(app)
        assert screen.banner.kind == 'success'
        saved = services.wellbeing.list(clerk, ReportFilter(personnel_code=person))[0]
        assert {key: saved[key] for key in expected} == expected
        assert saved['comments'] == 'आज की टिप्पणी' and saved['source'] == 'Paper'
        assert saved['entered_by'] == clerk.user_id
        assert screen.language == HINDI and all(not s.get() for s in screen.selectors.values())
        report = services.reports.build(clerk, REPORT_WELLBEING, ReportFilter(personnel_code=person))
        assert report.rows[0][3:8] == list(expected.values())
        assert services.reports.export_csv(clerk, report, str(tmp_path/'wellbeing.csv')).is_file()
        assert services.reports.export_pdf(clerk, report, str(tmp_path/'wellbeing.pdf')).is_file()
        app.navigate('wellbeing')
        app.navigate('paper')
        pump(app)
        assert screen.language == HINDI
        assert not errors, [repr(e[1]) for e in errors]
    finally:
        app.on_close()
    restarted = build_services(db_path)
    session = restarted.auth.login('clerk1', CLERK_PASSWORD)
    app, screen, errors = open_app(restarted, session)
    try:
        assert screen.language == ENGLISH  # Explicit default on every fresh application launch.
        saved = restarted.wellbeing.list(session, ReportFilter(personnel_code=person))[0]
        assert saved['sleep'] == 4 and saved['stress'] == 5 and saved['energy'] == 1
        assert len(screen.selectors) == 5 and not errors
    finally:
        app.on_close()


def test_hindi_duplicate_detection_and_localized_blank_export(services, admin, clerk, person, tmp_path, monkeypatch):
    app, screen, errors = open_app(services, clerk)
    try:
        screen.set_language(HINDI)
        moment = recent(2, 18)
        services.paper.submit(clerk, person, moment.date(), '17:00', dict(sleep=4, fatigue=2, stress=2, energy=4, wellbeing=4))
        screen.person.set(person)
        screen.date.set(moment.date())
        set_entry(screen.time, '18:00')
        for selector in screen.selectors.values():
            selector.set('3')
        import ui.paper_entry_screen as module
        monkeypatch.setattr(module, 'confirm', lambda *args: False)
        screen.save_button.invoke()
        assert screen.banner.kind == 'warning'
        assert services.db.scalar('SELECT COUNT(*) FROM wellbeing_responses') == 1
        assert all(s.get() == '3' for s in screen.selectors.values())
        monkeypatch.setattr(module, 'confirm', lambda *args: True)
        screen.save_button.invoke()
        assert services.db.scalar('SELECT COUNT(*) FROM wellbeing_responses') == 2
        assert services.db.scalar('SELECT COUNT(*) FROM wellbeing_responses WHERE possible_duplicate=1') == 2
        path = tmp_path/'hindi.pdf'
        monkeypatch.setattr(module, 'ask_save_path', lambda **kwargs: str(path))
        screen.blank_button.invoke()
        assert path.read_bytes().startswith(b'%PDF') and screen.banner.kind == 'success'
        assert not errors
    finally:
        app.on_close()
