"""Installation check: python main.py --self-check <result_file>

Confirms that an installed or packaged copy has everything it needs. It uses a throwaway
database with real accounts and normal logins, so your data is untouched and no
security check is bypassed. A window appears briefly while each screen opens.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import traceback
from pathlib import Path


def _check_google_client() -> None:
    """Build the real client from its bundled API description, with no network."""
    from googleapiclient.http import HttpMockSequence

    from modules.google_sheets import GoogleSheetsClient

    http = HttpMockSequence([({"status": "200"}, json.dumps({"values": [["Timestamp"]]}))])
    if GoogleSheetsClient("unused", http=http).fetch_rows("x" * 25, "Sheet1") != [["Timestamp"]]:
        raise RuntimeError("The Google client returned unexpected data")
    import google_auth_httplib2  # noqa: F401
    from google.oauth2 import service_account  # noqa: F401


def _check_paper_languages(screen, services, session, folder: Path) -> None:
    """Exercise real localized widgets and the native Hindi PDF in frozen builds."""
    from modules.paper_language import ENGLISH, HINDI, HINDI_QUESTIONS

    values = ('4', '2', '3', '4', '5')
    for selector, value in zip(screen.selectors.values(), values):
        selector.set(value)
    before = (screen.person.get(), screen.date.get(), screen.time.get(), screen.comments.get('1.0', 'end'))
    widgets = dict(screen.selectors)
    screen.set_language(HINDI)
    for number, (key, translated) in enumerate(HINDI_QUESTIONS.items(), 1):
        if screen.question_labels[key].cget('text') != f'{number}. {translated[0]}':
            raise RuntimeError('The packaged Hindi questionnaire did not match its translation.')
    services.reports.export_blank_questionnaire(session, str(folder/'paper_hindi.pdf'),
                                               services.wellbeing.questions(), language=HINDI)
    screen.set_language(ENGLISH)
    after = (screen.person.get(), screen.date.get(), screen.time.get(), screen.comments.get('1.0', 'end'))
    if before != after or tuple(s.get() for s in screen.selectors.values()) != values or screen.selectors != widgets:
        raise RuntimeError('Switching Paper Entry language changed existing form inputs.')
    screen.clear_form()


def _check_review_window(app, screen) -> None:
    """Exercise the user action that a screen-only installation check missed."""
    import time

    def wait_until(predicate):
        deadline = time.monotonic()+20
        while time.monotonic() < deadline:
            app.update()
            if predicate():
                return
            time.sleep(.01)
        raise RuntimeError('The welfare review window action did not finish.')

    screen.table.select_first()
    app.update()
    screen.review_button.invoke()
    wait_until(lambda: screen._future is None and screen._review_dialog is not None
               and screen._review_dialog.winfo_viewable())
    dialog = screen._review_dialog
    if dialog.state() != 'normal' or app.grab_current() is not None:
        raise RuntimeError('The welfare review window is hidden or blocks the main application.')
    for status, notes in (('In Review', 'Installation test review initiated.'),
                          ('Resolved', 'Installation test review completed and documented.')):
        dialog.status_menu.set(status)
        dialog.notes.insert('1.0', notes)
        dialog.save()
        wait_until(lambda: screen._future is None and not dialog._busy)
        if dialog.row['status'] != status:
            raise RuntimeError('The welfare review status update did not persist.')
    if len(dialog.history_table.rows) < 3:
        raise RuntimeError('The welfare review history is incomplete.')
    dialog.close_button.invoke()
    if screen._review_dialog is not None or app.grab_current() is not None:
        raise RuntimeError('Closing the welfare review left a window or input grab behind.')
    app.navigate('personnel')
    app.update()
    app.navigate('welfare')


def _check_branding_startup() -> None:
    """Exercise bundled resources and the real startup path on an isolated database."""
    import time
    from PIL import Image
    from core import branding
    from ui.app_window import App
    from ui.login_screen import LoginScreen

    for name in ("army_welfare_logo.png", "himalayan_background.jpg", branding.AUTH_BACKGROUND):
        with Image.open(branding.asset(name)) as picture:
            if name == branding.AUTH_BACKGROUND and picture.size != (1920, 1080):
                raise RuntimeError("The login background must be Full HD (1920 by 1080).")
            picture.verify()
    with Image.open(branding.asset("army_welfare.ico")) as icon:
        if icon.ico.sizes() != {(n, n) for n in (16, 32, 48, 64, 128, 256)}:
            raise RuntimeError("The bundled Windows icon is missing required sizes.")
    app = App()
    errors = []
    app.report_callback_exception = lambda *args: errors.append(type(args[1]).__name__)
    try:
        deadline = time.monotonic()+30
        while app.services is None and time.monotonic() < deadline:
            app.update()
            time.sleep(.01)
        if not isinstance(app.current_view, LoginScreen) or app.grab_current() is not None or errors:
            raise RuntimeError("Branded startup did not reach an accessible login screen.")
        app.services.db.scalar("PRAGMA foreign_keys")  # Connection belongs to this UI thread.
    finally:
        app.on_close()


def _check_screens(services, folder: Path) -> list[str]:
    from authentication import security
    from authentication.permissions import Permission
    from modules.filters import ReportFilter
    from modules.reports import REPORT_COMBINED
    from ui.app_window import App
    from ui.sidebar import NAV_ITEMS

    password = security.generate_temporary_password()
    services.auth.create_first_administrator("admin", "Check Administrator", password)
    admin = services.auth.login("admin", password)
    temporary = services.users.create_clerk(admin, "clerk", "Check Clerk")
    services.demo.load(admin)

    report = services.reports.build(admin, REPORT_COMBINED, ReportFilter())
    services.reports.export_csv(admin, report, str(folder / "check.csv"))
    services.reports.export_pdf(admin, report, str(folder / "check.pdf"), password="Check-Pass-1")
    services.backup.create(admin, str(folder / "check.pwpbak"), "check-passphrase")
    services.backup.verify(admin, str(folder / "check.pwpbak"), "check-passphrase")

    clerk_password = security.generate_temporary_password()
    first = services.auth.login("clerk", temporary)
    services.auth.change_password(first, temporary, clerk_password)

    errors: list[str] = []
    app = App(services)
    app.report_callback_exception = lambda _type, value, _trace: errors.append(repr(value))
    opened = []
    for session in (services.auth.login("admin", password), services.auth.login("clerk", clerk_password)):
        app.on_login(session)
        for item in NAV_ITEMS:
            if session.has(item.permission):
                app.navigate(item.key)
                app.update()
                if item.key == "welfare":
                    import time
                    deadline = time.monotonic() + 30
                    screen = app.screens[item.key]
                    while screen._future is not None and time.monotonic() < deadline:
                        app.update()
                        time.sleep(0.01)
                    if screen._future is not None or screen._data is None:
                        errors.append("Welfare calculations did not finish successfully")
                    else:
                        _check_review_window(app, screen)
                if item.key == "paper":
                    _check_paper_languages(app.screens[item.key], services, session, folder)
                opened.append(f"{session.role}: {item.key}")
        if session.has(Permission.USERS_MANAGE) and "users" not in app.screens:
            errors.append("The Administrator could not open User Accounts")
        app.logout()
        app.update()
    app.on_close()
    if errors:
        raise RuntimeError("; ".join(errors))
    return opened


def run_self_check(result_file: str) -> int:
    folder = Path(tempfile.mkdtemp(prefix="pwp_check_"))
    previous = os.environ.get("PWP_DATA_DIR")
    os.environ["PWP_DATA_DIR"] = str(folder / "data")
    result: dict = {"passed": False}
    services = None
    try:
        from modules.services import build_services

        services = build_services(folder / "check.db")
        _check_branding_startup()
        import gc
        gc.collect()  # Collect the independent startup test root before the screen test root.
        _check_google_client()
        result["checks"] = ["google client", "csv export", "encrypted pdf", "encrypted backup", "demo data",
                            "paper entry languages", "Hindi blank PDF", "visible welfare review window",
                            "welfare review status and history", "local branding assets and multi-size icon",
                            "responsive branded startup"]
        result["screens_opened"] = _check_screens(services, folder)
        result["passed"] = True
    except Exception:
        result["error"] = traceback.format_exc(limit=8)
    finally:
        if services is not None:
            services.db.close()
        if previous is None:
            os.environ.pop("PWP_DATA_DIR", None)
        else:
            os.environ["PWP_DATA_DIR"] = previous
        shutil.rmtree(folder, ignore_errors=True)
    Path(result_file).write_text(json.dumps(result, indent=2), encoding="utf-8")
    return 0 if result["passed"] else 1
