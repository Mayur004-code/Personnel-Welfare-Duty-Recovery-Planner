"""Base class for all screens: page header, message banner, safe error handling."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import customtkinter as ctk

from authentication.permissions import Permission
from core.errors import AppError, SessionExpired
from ui import theme
from ui.components import Banner, label


class Screen(ctk.CTkFrame):
    title = ""
    subtitle = ""
    scrollable = False

    def __init__(self, parent, app):
        super().__init__(parent, fg_color=theme.PAGE, corner_radius=0)
        self.app = app
        self.services = app.services
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=26, pady=(20, 8))
        label(header, self.title, theme.F_TITLE, anchor="w").pack(fill="x")
        if self.subtitle:
            label(header, self.subtitle, theme.F_BODY, theme.INK_SECONDARY, anchor="w", justify="left").pack(fill="x")

        self.banner_slot = ctk.CTkFrame(self, fg_color="transparent", height=1)
        self.banner_slot.pack(fill="x", padx=26)
        # A permanent 1px child lets the slot collapse again when the banner is hidden.
        ctk.CTkFrame(self.banner_slot, fg_color="transparent", height=1).pack(fill="x")
        self.banner = Banner(self.banner_slot).place_with(fill="x", pady=(0, 8))
        if self.scrollable:
            self.body = ctk.CTkScrollableFrame(self, fg_color=theme.PAGE, corner_radius=0,
                                               scrollbar_button_color=theme.FIELD_BORDER,
                                               scrollbar_button_hover_color=theme.INK_MUTED)
            self.body.pack(fill="both", expand=True, padx=(16, 4), pady=(0, 12))
        else:
            self.body = ctk.CTkFrame(self, fg_color=theme.PAGE, corner_radius=0)
            self.body.pack(fill="both", expand=True, padx=26, pady=(0, 18))
        self.build()

    @property
    def session(self):
        return self.app.session

    def can(self, permission: Permission) -> bool:
        return bool(self.session) and self.session.has(permission)

    def build(self) -> None:
        """Create the widgets. Runs once."""

    def on_show(self) -> None:
        """Refresh the data. Runs each time the screen is opened."""

    def safe(self, action: Callable[[], Any], success: str | None = None, default: Any = None) -> Any:
        """Run a service call and show any readable error in the banner."""
        try:
            result = action()
        except AppError as error:
            self.show_app_error(error)
            return default
        if success:
            self.banner.show("success", success)
        return result

    def show_app_error(self, error: AppError) -> None:
        if isinstance(error, SessionExpired):
            self.app.handle_session_expired()
        else:
            self.banner.show("error", str(error))
