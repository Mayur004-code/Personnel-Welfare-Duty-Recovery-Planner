"""Left navigation. Only shows screens the logged-in user may open."""
from __future__ import annotations

from dataclasses import dataclass

import customtkinter as ctk

from authentication.permissions import Permission
from core import config
from ui import theme
from core import branding as brand
from ui.branding import logo_label
from ui.components import label


@dataclass(frozen=True)
class NavItem:
    key: str
    text: str
    icon: str
    permission: Permission
    group: str


NAV_ITEMS = (
    NavItem("welfare", "Welfare Review Alerts", "\ue7ba", Permission.WELFARE_VIEW, "Welfare Review"),
    NavItem("dashboard", "Dashboard", "", Permission.DASHBOARD_VIEW, "Overview"),
    NavItem("personnel", "Personnel", "", Permission.PERSONNEL_VIEW, "Records"),
    NavItem("schedules", "Duty Schedules", "", Permission.DUTY_VIEW, "Records"),
    NavItem("records", "Duty Records", "", Permission.DUTY_VIEW, "Records"),
    NavItem("paper", "Paper Entry", "", Permission.PAPER_ENTRY, "Wellbeing"),
    NavItem("sheets", "Google Sheets Sync", "", Permission.SHEETS_SYNC, "Wellbeing"),
    NavItem("wellbeing", "Wellbeing History", "", Permission.WELLBEING_VIEW, "Wellbeing"),
    NavItem("analysis", "Rest Analysis", "", Permission.ANALYSIS_VIEW, "Analysis"),
    NavItem("reports", "Reports & Charts", "", Permission.REPORTS_VIEW, "Analysis"),
    NavItem("users", "User Accounts", "", Permission.USERS_MANAGE, "Administration"),
    NavItem("settings", "Settings", "", Permission.SETTINGS_MANAGE, "Administration"),
    NavItem("audit", "Audit Log", "", Permission.AUDIT_VIEW, "Administration"),
    NavItem("backup", "Backup & Restore", "", Permission.BACKUP_MANAGE, "Administration"),
)


class _NavButton(ctk.CTkFrame):
    def __init__(self, parent, item: NavItem, on_click):
        super().__init__(parent, fg_color="transparent", corner_radius=7, height=32, cursor="hand2")
        self.pack_propagate(False)
        self.item = item
        self.active = False
        self.on_click = on_click
        self.indicator = ctk.CTkFrame(self, width=3, fg_color=brand.GREEN, corner_radius=2)
        self.indicator.pack(side="left", fill="y", padx=(0, 0), pady=7)
        self.icon = label(self, item.icon, theme.F_ICON, brand.OFF_WHITE, width=24)
        self.icon.pack(side="left", padx=(10, 8))
        self.text = label(self, item.text, theme.F_BODY, brand.OFF_WHITE, anchor="w")
        self.text.pack(side="left", fill="x", expand=True)
        for widget in (self, self.icon, self.text, self.indicator):
            widget.bind("<Button-1>", lambda _e: self.on_click(self.item.key))
            widget.bind("<Enter>", lambda _e: self._hover(True))
            widget.bind("<Leave>", lambda _e: self._hover(False))

    def _hover(self, inside: bool) -> None:
        if not self.active:
            self.configure(fg_color=brand.OLIVE if inside else "transparent")

    def set_active(self, active: bool) -> None:
        self.active = active
        self.indicator.configure(fg_color=brand.GOLD if active else brand.GREEN)
        self.configure(fg_color=brand.OLIVE if active else "transparent")
        colour = brand.GOLD if active else brand.OFF_WHITE
        self.icon.configure(text_color=colour)
        self.text.configure(text_color=colour, font=theme.F_H3 if active else theme.F_BODY)


class Sidebar(ctk.CTkFrame):
    def __init__(self, parent, app, on_navigate):
        super().__init__(parent, fg_color=brand.GREEN, corner_radius=0, width=232)
        self.pack_propagate(False)
        self.buttons: dict[str, _NavButton] = {}
        session = app.session

        branding = ctk.CTkFrame(self, fg_color="transparent")
        branding.pack(fill="x", padx=16, pady=(12, 4))
        logo_label(branding, 42).pack(side="left", padx=(0, 8))
        label(branding, "Welfare Planner", theme.F_H3, "#ffffff", anchor="w").pack(side="left")

        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.pack(side="bottom", fill="x", padx=12, pady=(4, 10))
        label(footer, session.full_name, theme.F_H3, "#ffffff", anchor="w").pack(fill="x", padx=4)
        scope = f" · {session.unit_scope}" if session.unit_scope else ""
        label(footer, f"{session.role}{scope}", theme.F_SMALL, brand.KHAKI, anchor="w").pack(fill="x", padx=4)
        actions = ctk.CTkFrame(footer, fg_color="transparent")
        actions.pack(fill="x", pady=(6, 0))
        self.password_button = ctk.CTkButton(
            actions, text="Password", command=app.open_change_password, height=30, width=100, font=theme.F_SMALL,
            fg_color=brand.OLIVE, hover_color=brand.OLIVE, text_color=brand.OFF_WHITE,
            corner_radius=6)
        self.password_button.pack(side="left", padx=(0, 4), expand=True, fill="x")
        self.logout_button = ctk.CTkButton(
            actions, text="Log out", command=app.logout, height=30, width=100, font=theme.F_SMALL,
            fg_color=brand.OLIVE, hover_color=brand.OLIVE, text_color=brand.OFF_WHITE,
            corner_radius=6)
        self.logout_button.pack(side="left", padx=(4, 0), expand=True, fill="x")

        nav = ctk.CTkScrollableFrame(self, fg_color="transparent", corner_radius=0,
                                     scrollbar_button_color=brand.OLIVE,
                                     scrollbar_button_hover_color=brand.OLIVE)
        nav.pack(fill="both", expand=True, padx=(4, 0))
        current_group = None
        for item in NAV_ITEMS:
            if not session.has(item.permission):
                continue
            if item.group != current_group:
                current_group = item.group
                label(nav, current_group.upper(), (theme.FONT_FAMILY, 11, "bold"), brand.KHAKI,
                      anchor="w", height=18).pack(fill="x", padx=12, pady=(6, 1))
            button = _NavButton(nav, item, on_navigate)
            button.pack(fill="x", padx=4)
            self.buttons[item.key] = button

    def set_active(self, key: str) -> None:
        for name, button in self.buttons.items():
            button.set_active(name == key)
