"""Main window: switches between login and the logged-in shell, and enforces the timeout."""
from __future__ import annotations

import logging
import tkinter as tk

import customtkinter as ctk

from core import config
from core.errors import AppError, SessionExpired
from modules.services import Services
from ui import theme
from ui.components import show_error
from ui.login_screen import ChangePasswordDialog, LoginScreen
from ui.sidebar import NAV_ITEMS, Sidebar

log = logging.getLogger(__name__)

SESSION_CHECK_MS = 5000
MIN_WIDTH, MIN_HEIGHT = 1240, 700
START_WIDTH, START_HEIGHT = 1400, 840


class App(ctk.CTk):
    def __init__(self, services: Services | None = None):
        theme.apply_global_theme()
        super().__init__(fg_color=theme.PAGE)
        self.services = services
        self.startup_error = False
        self.session = None
        self.title(config.APP_NAME)
        theme.apply_window_icon(self)
        self.update_idletasks()
        scale = theme.window_scale(self)
        # Fit Windows work areas even at 125/150% DPI; retain the usual minimum
        # wherever the display has room. Functional screen styles are unchanged.
        self.minsize(min(MIN_WIDTH, max(800, int(self.winfo_screenwidth() / scale) - 40)),
                     min(MIN_HEIGHT, max(480, int(self.winfo_screenheight() / scale) - 110)))
        self._place_window()
        theme.style_tables(self)

        self.current_view = None
        self.sidebar = None
        self.content = None
        self.screens: dict = {}
        self.active_key = ""

        for event in ("<Key>", "<Button>", "<Motion>", "<MouseWheel>"):
            self.bind_all(event, self._on_activity, add="+")
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self._session_timer = self.after(SESSION_CHECK_MS, self._check_session)
        if services is None:
            from ui.startup import StartupView
            self.current_view = StartupView(self, config.database_path())
            self.current_view.pack(fill="both", expand=True)
        else:
            self.show_login()

    def _place_window(self) -> None:
        """Centre the window, sized to fit the screen and its Windows display scaling."""
        scale = theme.window_scale(self)
        screen_width, screen_height = self.winfo_screenwidth(), self.winfo_screenheight()
        width = min(START_WIDTH, int(screen_width / scale) - 40)
        height = min(START_HEIGHT, int(screen_height / scale) - 110)
        x = max(0, (screen_width - int(width * scale)) // 2)
        y = max(0, (screen_height - int(height * scale)) // 3)
        self.geometry(f"{width}x{height}+{x}+{y}")

    # ---------------------------------------------------------------- error handling
    def report_callback_exception(self, exc_type, exc_value, traceback) -> None:
        """Last line of defence: log details, and show the user only a generic message."""
        if isinstance(exc_value, SessionExpired):
            self.handle_session_expired()
            return
        if isinstance(exc_value, AppError):
            show_error("Could not complete the action", str(exc_value))
            return
        log.error("Unhandled UI error", exc_info=(exc_type, exc_value, traceback))
        show_error("Something went wrong",
                   "The action could not be completed. Your saved data is safe. Details were written to the "
                   "application log.")

    # ----------------------------------------------------------------- view switching
    def _clear_view(self) -> None:
        for child in self.winfo_children():
            if isinstance(child, tk.Toplevel):
                child.destroy()
        if self.current_view is not None:
            self.current_view.destroy()
        self.current_view = None
        self.sidebar = None
        self.content = None
        self.screens = {}
        self.active_key = ""

    def show_login(self, notice: tuple[str, str] | None = None) -> None:
        self._clear_view()
        self.current_view = LoginScreen(self, self, notice)
        self.current_view.pack(fill="both", expand=True)

    def on_login(self, session) -> None:
        self.session = session
        self._clear_view()
        shell = ctk.CTkFrame(self, fg_color=theme.PAGE, corner_radius=0)
        shell.pack(fill="both", expand=True)
        self.current_view = shell
        self.sidebar = Sidebar(shell, self, self.navigate)
        self.sidebar.pack(side="left", fill="y")
        self.content = ctk.CTkFrame(shell, fg_color=theme.PAGE, corner_radius=0)
        self.content.pack(side="left", fill="both", expand=True)
        self.navigate("dashboard")
        if session.must_change_password:
            ChangePasswordDialog(self, self, forced=True)

    def _screen_classes(self) -> dict:
        # Imported here so the login screen appears quickly at startup.
        from ui.audit_screen import AuditScreen
        from ui.backup_screen import BackupScreen
        from ui.dashboard import DashboardScreen
        from ui.duty_screens import DutyRecordScreen, DutyScheduleScreen
        from ui.paper_entry_screen import PaperEntryScreen
        from ui.personnel_screen import PersonnelScreen
        from ui.reports_screen import ReportsScreen
        from ui.rest_analysis_screen import RestAnalysisScreen
        from ui.settings_screen import SettingsScreen
        from ui.sheets_screen import SheetsScreen
        from ui.users_screen import UsersScreen
        from ui.wellbeing_screen import WellbeingScreen
        from ui.welfare_screen import WelfareScreen
        return {
            "dashboard": DashboardScreen, "personnel": PersonnelScreen, "schedules": DutyScheduleScreen,
            "records": DutyRecordScreen, "paper": PaperEntryScreen, "sheets": SheetsScreen,
            "wellbeing": WellbeingScreen, "analysis": RestAnalysisScreen, "reports": ReportsScreen,
            "users": UsersScreen, "settings": SettingsScreen, "audit": AuditScreen, "backup": BackupScreen,
            "welfare": WelfareScreen,
        }

    def navigate(self, key: str) -> None:
        """Open a screen, re-checking the permission rather than trusting the sidebar."""
        item = next((nav for nav in NAV_ITEMS if nav.key == key), None)
        if item is None or self.session is None:
            return
        if not self.session.is_live():
            self.handle_session_expired()
            return
        if not self.session.has(item.permission):
            self.services.audit.record(self.session, "ACCESS_DENIED", "screen", key, "DENIED")
            show_error("Not permitted", "You do not have permission to open this screen.")
            return
        if self.active_key and self.active_key in self.screens:
            self.screens[self.active_key].pack_forget()
        screen = self.screens.get(key)
        if screen is None:
            screen = self._screen_classes()[key](self.content, self)
            self.screens[key] = screen
        screen.pack(fill="both", expand=True)
        self.active_key = key
        self.sidebar.set_active(key)
        screen.on_show()

    def invalidate_screens(self, keep: str) -> None:
        """Rebuild other screens next time they open, after settings that shape their menus change."""
        for key in [name for name in self.screens if name != keep]:
            self.screens.pop(key).destroy()

    def open_change_password(self) -> None:
        ChangePasswordDialog(self, self)

    # -------------------------------------------------------------- session lifecycle
    def _on_activity(self, _event=None) -> None:
        if self.session is not None:
            self.session.touch()

    def _check_session(self) -> None:
        self._session_timer = self.after(SESSION_CHECK_MS, self._check_session)
        if self.session is not None and self.session.is_expired() and not self.session.ended:
            self.handle_session_expired()

    def handle_session_expired(self) -> None:
        if self.session is None:
            return
        self.services.auth.logout(self.session, "SESSION_TIMEOUT")
        self.session = None
        self.show_login(("warning", "You were logged out because of inactivity. Please sign in again."))

    def logout(self) -> None:
        if self.session is not None:
            self.services.auth.logout(self.session)
        self.session = None
        self.show_login(("info", "You have logged out."))

    def force_relogin(self, message: str) -> None:
        """Used after a restore, when the accounts in the database may have changed."""
        self.session = None
        self.show_login(("success", message))

    def on_close(self) -> None:
        if self.session is not None:
            self.services.auth.logout(self.session)
            self.session = None
        self.after_cancel(self._session_timer)
        if self.services is not None:
            self.services.db.close()
        self.destroy()
