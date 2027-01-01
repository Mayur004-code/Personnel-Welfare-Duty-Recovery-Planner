"""Launch/restart a built EXE and close via the native Windows X-button message.

Uses a temporary database with a fictional account. No production data is opened.
Usage: python tools/check_packaged_branding.py path/to/PersonnelWelfarePlanner.exe
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    from PIL import ImageGrab
    from core import config
    from modules.services import build_services
    exe = Path(sys.argv[1]).resolve()
    assert exe.is_file()
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user.IsWindowVisible.argtypes = [wintypes.HWND]
    user.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    enum_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.EnumWindows.argtypes = [enum_type, wintypes.LPARAM]
    user.SetProcessDPIAware()
    runs = []
    with tempfile.TemporaryDirectory(prefix="pwp_packaged_branding_") as folder:
        previous = os.environ.get("PWP_DATA_DIR")
        os.environ["PWP_DATA_DIR"] = folder
        try:
            services = build_services(Path(folder) / "welfare_planner.db")
            services.auth.create_first_administrator("smoke_admin", "Fictional Packaged Administrator",
                                                      "Brand-Smoke-Pass-2026")
            services.db.close()
            for run in (1, 2):
                process = subprocess.Popen([str(exe)], env=dict(os.environ), cwd=exe.parent)
                found = []
                @enum_type
                def inspect(hwnd, _):
                    pid = wintypes.DWORD()
                    user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    if pid.value == process.pid and user.IsWindowVisible(hwnd):
                        title = ctypes.create_unicode_buffer(512)
                        user.GetWindowTextW(hwnd, title, 512)
                        if title.value == config.APP_NAME:
                            found.append(hwnd)
                    return True
                deadline = time.monotonic()+60
                while not found and time.monotonic() < deadline and process.poll() is None:
                    user.EnumWindows(inspect, 0)
                    time.sleep(.1)
                assert found, "The packaged application did not show its main window."
                # Observation time only: the application itself has no fake startup delay.
                time.sleep(1.5)
                hwnd = found[0]
                if run == 1:
                    rect = wintypes.RECT()
                    assert user.GetWindowRect(hwnd, ctypes.byref(rect))
                    ImageGrab.grab((rect.left, rect.top, rect.right, rect.bottom)).save(
                        ROOT / "docs" / "branding_screenshots" / "08_packaged_login.png")
                assert user.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE, identical to title-bar X.
                code = process.wait(timeout=15)
                assert code == 0, code
                runs.append({"run": run, "visible_window": True, "native_close_exit_code": code})
            with sqlite3.connect(Path(folder) / "welfare_planner.db") as db:
                assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                assert db.execute("SELECT count(*) FROM users").fetchone()[0] == 1
            db.close()
        finally:
            if previous is None:
                os.environ.pop("PWP_DATA_DIR", None)
            else:
                os.environ["PWP_DATA_DIR"] = previous
    result = {"passed": True, "exe": str(exe), "data": "Temporary fictional account only", "runs": runs}
    (ROOT / "docs" / "branding_packaged_launch_check.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
