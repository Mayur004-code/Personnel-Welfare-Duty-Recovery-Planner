"""Application entry point."""
from __future__ import annotations

import logging
import sys
from tkinter import Tk, messagebox

from core import config
from core.logging_setup import configure_logging


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "--self-check":
        from core.self_check import run_self_check

        return run_self_check(sys.argv[2])
    config.load_environment()
    configure_logging()
    from core.branding import set_windows_identity
    set_windows_identity()
    log = logging.getLogger("main")
    try:
        from ui.app_window import App

        app = App()
        app.mainloop()
        return 1 if app.startup_error else 0
    except Exception:
        log.exception("The application failed to start")
        root = Tk()
        root.withdraw()
        messagebox.showerror(
            config.APP_NAME,
            "The application could not start. Details were written to the application log.",
        )
        root.destroy()
        return 1


if __name__ == "__main__":
    sys.exit(main())
