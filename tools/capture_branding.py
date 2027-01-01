"""Capture actual desktop widgets using temporary fictional records only.

Run: python tools/capture_branding.py
Screenshots and a sample PDF are written to docs/branding_screenshots.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    from PIL import ImageGrab
    from core import config
    from modules.filters import ReportFilter
    from modules.reports import REPORT_COMBINED
    from ui.app_window import App
    from ui.components import set_entry
    from ui.login_screen import LoginScreen

    output = ROOT / "docs" / "branding_screenshots"
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="pwp_branding_capture_") as folder:
        previous = os.environ.get("PWP_DATA_DIR")
        os.environ["PWP_DATA_DIR"] = folder
        app = App()
        errors = []
        app.report_callback_exception = lambda *args: errors.append(type(args[1]).__name__)
        app.attributes("-topmost", True)

        def pump(seconds=.3):
            end = time.monotonic()+seconds
            while time.monotonic() < end:
                app.update()
                time.sleep(.01)

        def shot(name, settle=True):
            if settle:
                pump()
            else:
                app.update_idletasks()
            box = (app.winfo_rootx(), app.winfo_rooty(),
                   app.winfo_rootx()+app.winfo_width(), app.winfo_rooty()+app.winfo_height())
            ImageGrab.grab(box).save(output / f"{name}.png")

        try:
            end = time.monotonic()+15
            while not isinstance(app.current_view, LoginScreen) and time.monotonic() < end:
                pump(.02)
            shot("02_first_administrator")
            view = app.current_view
            for widget, text in ((view.username, "brand_admin"), (view.full_name, "Fictional Administrator"),
                                 (view.password, "Brand-Test-Pass-2026"),
                                 (view.confirm_password, "Brand-Test-Pass-2026")):
                set_entry(widget, text)
            view.create_button.invoke()
            pump()
            app.services.demo.load(app.session)
            app.screens["dashboard"].on_show()
            shot("04_dashboard")
            app.screens["dashboard"].body._parent_canvas.yview_moveto(.55)
            shot("04b_dashboard_charts")
            app.screens["dashboard"].body._parent_canvas.yview_moveto(0)
            app.navigate("personnel")
            shot("05_personnel_preserved")
            app.navigate("welfare")
            screen = app.screens["welfare"]
            while screen._future is not None:
                pump(.02)
            shot("06_welfare_preserved")
            screen.table.select_first()
            pump(.05)
            screen.review_button.invoke()
            end = time.monotonic()+15
            while (screen._future is not None or screen._review_dialog is None) and time.monotonic() < end:
                pump(.02)
            dialog = screen._review_dialog
            pump()
            assert dialog.winfo_viewable() and app.grab_current() is None
            # Capture the review window separately, exactly as displayed.
            box = (dialog.winfo_rootx(), dialog.winfo_rooty(),
                   dialog.winfo_rootx()+dialog.winfo_width(), dialog.winfo_rooty()+dialog.winfo_height())
            ImageGrab.grab(box).save(output / "07_review_preserved.png")
            dialog.close_button.invoke()
            report = app.services.reports.build(app.session, REPORT_COMBINED, ReportFilter())
            app.services.reports.export_pdf(app.session, report, str(output / "branded_sample_report.pdf"))
            app.logout()
            shot("03_login")
            assert not errors, errors
            (output / "capture_result.json").write_text(json.dumps({
                "passed": True, "data": "Temporary fictional demo records only",
                "screen_pixels": [app.winfo_screenwidth(), app.winfo_screenheight()],
                "window_pixels": [app.winfo_width(), app.winfo_height()],
                "callback_errors": errors,
            }, indent=2), encoding="utf-8")
        finally:
            app.on_close()
            if previous is None:
                os.environ.pop("PWP_DATA_DIR", None)
            else:
                os.environ["PWP_DATA_DIR"] = previous
    print(output)


if __name__ == "__main__":
    main()
