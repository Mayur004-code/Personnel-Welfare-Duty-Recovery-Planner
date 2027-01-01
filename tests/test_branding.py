"""Scoped styling, real Tk geometry, original assets and startup thread ownership."""
from __future__ import annotations

import hashlib
import gc
import os
import threading
import time
import subprocess
import sys
from tkinter import messagebox

import customtkinter as ctk
from customtkinter.windows.widgets.scaling import ScalingTracker
from PIL import Image
from pypdf import PdfReader
import pytest

from core import branding as brand, config
from modules.filters import ReportFilter
from modules.reports import REPORT_COMBINED
from ui import theme
from ui.app_window import App
from ui.branding import AuthenticationBrand
from ui.login_screen import LoginScreen
from ui.startup import StartupView


@pytest.fixture(autouse=True)
def collect_destroyed_test_interpreters():
    # These stress tests repeatedly create independent Tk roots in one process.
    # Collect the previous interpreter before Tcl_Init starts the next one; image
    # finalizers must not re-enter Tcl halfway through its initialization.
    gc.collect()
    yield
    gc.collect()


def pump(app, predicate=lambda: True, minimum=.15, timeout=15):
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        app.update()
        if time.monotonic()-start >= minimum and predicate():
            return
        time.sleep(.005)
    raise AssertionError("Branding UI action did not complete")


def _run_startup_in_fresh_process(test_name):
    """Startup, like display-size checks, owns exactly one Tk interpreter/process."""
    if os.environ.get("PWP_BRANDING_GUI_CHILD") == test_name:
        return False
    env = dict(os.environ, PWP_BRANDING_GUI_CHILD=test_name)
    result = subprocess.run([sys.executable, "-m", "pytest", "-q", f"tests/test_branding.py::{test_name}"],
                            cwd=config.source_root(), env=env, capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr
    return True


def test_original_logo_and_multiresolution_icon():
    assert hashlib.sha256(brand.asset("army_welfare_logo.png").read_bytes()).hexdigest() == (
        "ba6127087d635ab54e7437a7ac746b955a82104d13d9674eb9d997cb192b055f")
    with Image.open(brand.asset("army_welfare_logo.png")) as original:
        aspect = original.width / original.height
        for size in (48, 96, 192, 384):
            with Image.open(brand.asset(f"army_welfare_{size}.png")) as small:
                assert small.mode == "RGBA" and max(small.size) == size
                assert abs(small.width / small.height - aspect) < .03
    with Image.open(brand.asset("army_welfare.ico")) as icon:
        assert icon.ico.sizes() == {(n, n) for n in (16, 32, 48, 64, 128, 256)}


def test_assets_are_local_cached_and_use_frozen_resource_root(monkeypatch, tmp_path):
    assert brand.asset("himalayan_background.jpg").is_file()
    with Image.open(brand.asset(brand.AUTH_BACKGROUND)) as full_hd:
        assert full_hd.size == (1920, 1080)
    assert brand.background(1920, 1080, asset_name=brand.AUTH_BACKGROUND).size == (1920, 1080)
    assert brand.background(640, 240) is brand.background(640, 240)
    assert brand.logo(192) is brand.logo(192)
    monkeypatch.setattr(config, "source_root", lambda: tmp_path)
    assert brand.asset("army_welfare.ico") == tmp_path / "assets" / "army_welfare.ico"


def test_functional_palette_remains_original():
    assert (theme.PAGE, theme.CARD, theme.ACCENT, theme.FIELD_BORDER, theme.DANGER) == (
        "#f3f5f8", "#ffffff", "#1f5fbf", "#c6cedb", "#b42323")
    assert theme.STATUS["warning"][:2] == ("#fdf3d9", "#7a5200")
    assert theme.STATUS["error"][:2] == ("#fce9e9", "#971c1c")


@pytest.mark.parametrize("width,height", [(1280, 720), (1366, 768), (1600, 900), (1920, 1080)])
@pytest.mark.parametrize("scale", [1.0, 1.25])
def test_responsive_authentication_and_dashboard(services, admin, width, height, scale):
    # One Tk interpreter per application process, as in real use. Reinitializing
    # Tk repeatedly while changing process-wide DPI state produces intermittent
    # Tcl library loading errors on Windows, before application code runs.
    code = """
import sys
from modules.services import build_services
from tests.conftest import ADMIN_PASSWORD
from tests.test_branding import _assert_responsive_layout
services = build_services(sys.argv[1])
try:
    admin = services.auth.login('admin', ADMIN_PASSWORD)
    _assert_responsive_layout(services, admin, int(sys.argv[2]), int(sys.argv[3]), float(sys.argv[4]))
finally:
    services.db.close()
"""
    result = subprocess.run([sys.executable, "-c", code, str(services.db.path), str(width), str(height), str(scale)],
                            cwd=config.source_root(), capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr


def _assert_responsive_layout(services, admin, width, height, scale):
    previous = (ScalingTracker.deactivate_automatic_dpi_awareness,
                ScalingTracker.widget_scaling, ScalingTracker.window_scaling)
    ScalingTracker.deactivate_automatic_dpi_awareness = True
    ctk.set_widget_scaling(scale)
    ctk.set_window_scaling(scale)
    app = App(services)
    errors = []
    app.report_callback_exception = lambda *args: errors.append(args)
    try:
        app.minsize(800, 480)
        app.geometry(f"{int(width / scale)}x{int((height - 60) / scale)}+0+0")
        pump(app, minimum=.3)
        login = app.current_view
        assert isinstance(login, LoginScreen)
        form = login.form
        side = form.master
        # Scrollable authentication keeps tall first-run forms reachable.
        assert form.winfo_x() >= 0
        assert form.winfo_x() + form.winfo_width() <= side.winfo_width() + 2
        assert login.sign_in_button.winfo_viewable()
        assert login.background.winfo_width() == login.winfo_width()
        assert login.background.winfo_height() == login.winfo_height()
        assert login.background._asset_name == brand.AUTH_BACKGROUND
        assert login.small_logo.cget("image").cget("size") == (44, 44)
        assert login.glass._photos
        assert login.glass._texts
        assert login.username.cget("fg_color") == theme.FIELD
        assert login.sign_in_button.cget("fg_color") == brand.OLIVE
        glass = login.glass
        assert login.side._parent_frame.winfo_width() < login.winfo_width() * .65
        login.username.insert(0, "resize_check")
        login.password.insert(0, "Preserve-Input-2026")
        app.geometry(f"{int(width / scale)}x{int((height - 80) / scale)}+0+0")
        pump(app)
        assert login.username.get() == "resize_check"
        assert login.password.get() == "Preserve-Input-2026"
        assert app.grab_current() is None
        app.on_login(admin)
        pump(app)
        assert glass._closed and glass._job is None
        dashboard = app.screens["dashboard"]
        assert dashboard.title == "Welfare Command Centre"
        assert len(dashboard.tiles) == 7
        assert dashboard.totals["personnel"] == 0
        bounds = [(tile.winfo_x(), tile.winfo_x()+tile.winfo_width()) for tile in dashboard.tiles.values()]
        assert min(a for a, _ in bounds) >= 0
        assert max(b for _, b in bounds) <= dashboard.tiles["personnel"].master.winfo_width() + 2
        assert app.sidebar.logout_button.winfo_viewable()
        app.navigate("personnel")
        pump(app)
        assert app.screens["personnel"].cget("fg_color") == theme.PAGE
        assert not errors
    finally:
        app.on_close()
        ScalingTracker.deactivate_automatic_dpi_awareness = previous[0]
        ctk.set_widget_scaling(previous[1])
        ctk.set_window_scaling(previous[2])


def test_startup_is_single_root_and_returns_ui_owned_connection(tmp_path, monkeypatch):
    if _run_startup_in_fresh_process("test_startup_is_single_root_and_returns_ui_owned_connection"):
        return
    monkeypatch.setenv("PWP_DATA_DIR", str(tmp_path))
    app = App()
    errors = []
    app.report_callback_exception = lambda *args: errors.append(args)
    try:
        assert isinstance(app.current_view, StartupView)
        assert app.grab_current() is None
        pump(app, lambda: isinstance(app.current_view, LoginScreen))
        assert app.services.auth.needs_first_run_setup()
        assert app.services.db.scalar("PRAGMA foreign_keys") == 1
        app.minsize(800, 480)
        app.geometry("1000x480")
        pump(app)
        form = app.current_view.form
        canvas = form.master._parent_canvas
        canvas.yview_moveto(1)
        pump(app)
        assert app.current_view.glass._photos
        button = app.current_view.create_button
        assert button.winfo_rooty() >= canvas.winfo_rooty()
        assert button.winfo_rooty()+button.winfo_height() <= canvas.winfo_rooty()+canvas.winfo_height()+2
        panel = app.current_view.background
        assert isinstance(panel, AuthenticationBrand) and not hasattr(panel, "inner")
        card = app.current_view.side._parent_frame
        assert card.winfo_rooty() >= panel.winfo_rooty()
        assert card.winfo_rooty()+card.winfo_height() <= panel.winfo_rooty()+panel.winfo_height()
        assert not app.startup_error and not errors
    finally:
        app.on_close()


def test_slow_startup_remains_responsive_and_can_close(tmp_path, monkeypatch):
    if _run_startup_in_fresh_process("test_slow_startup_remains_responsive_and_can_close"):
        return
    import ui.startup as startup
    entered, release = threading.Event(), threading.Event()
    calls = []
    class SlowDatabase:
        def __init__(self, _path):
            calls.append(threading.get_ident())
            entered.set()
            release.wait(5)
        def close(self):
            calls.append(threading.get_ident())
    monkeypatch.setenv("PWP_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(startup, "Database", SlowDatabase)
    app = App()
    try:
        ticks = []
        app.after(20, lambda: ticks.append(True))
        pump(app, lambda: entered.is_set() and bool(ticks))
        assert isinstance(app.current_view, StartupView)
        assert calls[0] != threading.get_ident()
        assert app.grab_current() is None
        app.on_close()
    finally:
        release.set()


def test_startup_failure_shows_safe_error_and_closes(tmp_path, monkeypatch):
    if _run_startup_in_fresh_process("test_startup_failure_shows_safe_error_and_closes"):
        return
    import ui.startup as startup
    def fail(_path):
        raise RuntimeError("simulated initialization failure")
    errors = []
    monkeypatch.setenv("PWP_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(startup, "Database", fail)
    monkeypatch.setattr(messagebox, "showerror", lambda title, text, **kwargs: errors.append(text))
    app = App()
    end = time.monotonic() + 5
    while not errors and time.monotonic() < end:
        app.update()
        time.sleep(.01)
    assert app.startup_error and errors
    assert "simulated" not in errors[0]


def test_branded_pdf_keeps_report_content_and_embeds_logo(services, admin, tmp_path):
    report = services.reports.build(admin, REPORT_COMBINED, ReportFilter())
    target = services.reports.export_pdf(admin, report, str(tmp_path / "brand.pdf"))
    pdf = PdfReader(target)
    text = "\n".join(page.extract_text() for page in pdf.pages)
    assert config.APP_NAME in text and report.title in text
    assert "Reporting period:" in text and "Generated:" in text
    assert pdf.pages[0].images
