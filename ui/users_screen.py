"""Duty Clerk accounts and their permissions (Administrator only)."""
from __future__ import annotations

import customtkinter as ctk

from authentication.permissions import CLERK_ADJUSTABLE, ROLE_CLERK
from ui import theme
from ui.base_screen import Screen
from ui.components import (
    Column, DataTable, Dialog, add_hint, card, confirm, entry, field, fmt_datetime, label, option_menu, primary_button,
    secondary_button, set_entry,
)

ALL_UNITS = "All units"


class ClerkDialog(Dialog):
    def __init__(self, parent, screen, existing: dict | None = None):
        super().__init__(parent, "Edit Duty Clerk" if existing else "Add Duty Clerk", width=400)
        self.screen = screen
        self.existing = existing
        block = field(self.content, "Username")
        block.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        self.username = entry(block)
        self.username.pack(fill="x")
        block = field(self.content, "Full name")
        block.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        self.full_name = entry(block)
        self.full_name.pack(fill="x")
        block = field(self.content, "Personnel access")
        block.grid(row=2, column=0, sticky="ew")
        units = screen.safe(lambda: screen.services.personnel.units(screen.session), default=[])
        scope = existing["unit_scope"] if existing else None
        if scope and scope not in units:
            units.append(scope)
        self.unit = option_menu(block, [ALL_UNITS, *units])
        self.unit.pack(fill="x")
        add_hint(block, "Limits this clerk to one unit's records. Other units stay invisible.", 380)
        if existing:
            set_entry(self.username, existing["username"])
            self.username.configure(state="disabled", fg_color=theme.CONTROL)
            set_entry(self.full_name, existing["full_name"])
            self.unit.set(scope or ALL_UNITS)
        self.save_button = primary_button(self.actions, "Save", self.save, width=110)
        self.save_button.pack(side="right")
        secondary_button(self.actions, "Cancel", self.close, width=90).pack(side="right", padx=(0, 8))

    def save(self) -> None:
        screen = self.screen
        service = screen.services.users
        scope = "" if self.unit.get() == ALL_UNITS else self.unit.get()
        if self.existing:
            if self.attempt(lambda: service.update_clerk(screen.session, self.existing["id"], self.full_name.get(), scope)):
                self.close()
                screen.refresh()
                screen.banner.show("success", "Account updated.")
            return
        result: dict = {}

        def create() -> None:
            result["password"] = service.create_clerk(screen.session, self.username.get(), self.full_name.get(), scope)

        name = self.username.get().strip().lower()
        if self.attempt(create):
            self.close()
            screen.refresh()
            TemporaryPasswordDialog(screen, name, result["password"])


class TemporaryPasswordDialog(Dialog):
    """Shows a generated password once. It cannot be retrieved later."""

    def __init__(self, parent, username: str, password: str):
        super().__init__(parent, "Temporary password", width=400)
        self.banner.show("warning", "This password is shown only once. Give it to the user privately. "
                                    "They must change it when they first sign in.")
        label(self.content, f"Username: {username}", theme.F_BODY, anchor="w").grid(row=0, column=0, sticky="ew", pady=(0, 6))
        self.value = entry(self.content, width=360)
        self.value.grid(row=1, column=0, sticky="ew")
        self.value.insert(0, password)
        self.value.configure(state="readonly")
        primary_button(self.actions, "Done", self.close, width=100).pack(side="right")
        secondary_button(self.actions, "Copy", lambda: self._copy(password), width=80).pack(side="right", padx=(0, 8))

    def _copy(self, password: str) -> None:
        self.clipboard_clear()
        self.clipboard_append(password)


class PermissionsDialog(Dialog):
    def __init__(self, parent, screen, user: dict):
        super().__init__(parent, f"Permissions for {user['username']}", width=420)
        self.screen = screen
        self.user = user
        state = screen.safe(lambda: screen.services.users.permission_state(screen.session, user["id"]), default={})
        self.switches = {}
        for row, (permission, text) in enumerate(CLERK_ADJUSTABLE.items()):
            variable = ctk.BooleanVar(value=state.get(permission, False))
            switch = ctk.CTkSwitch(self.content, text=text, variable=variable, font=theme.F_BODY, text_color=theme.INK,
                                   progress_color=theme.ACCENT, fg_color=theme.FIELD_BORDER, button_color="#ffffff",
                                   button_hover_color=theme.PAGE)
            switch.grid(row=row, column=0, sticky="w", pady=4)
            self.switches[permission] = variable
        label(self.content, "Account, settings and backup management always stay with the Administrator. Changes "
                            "apply the next time this clerk signs in.", theme.F_SMALL, theme.INK_MUTED, anchor="w",
              justify="left", wraplength=400).grid(row=len(self.switches), column=0, sticky="w", pady=(8, 0))
        self.save_button = primary_button(self.actions, "Save", self.save, width=110)
        self.save_button.pack(side="right")
        secondary_button(self.actions, "Cancel", self.close, width=90).pack(side="right", padx=(0, 8))

    def save(self) -> None:
        screen = self.screen
        states = {permission: variable.get() for permission, variable in self.switches.items()}
        if self.attempt(lambda: screen.services.users.set_permissions(screen.session, self.user["id"], states)):
            self.close()
            screen.banner.show("success", "Permissions saved. They apply at this clerk's next sign-in.")


class UsersScreen(Screen):
    title = "User Accounts"
    subtitle = "Create and manage Duty Clerk accounts. Personnel do not log in."

    def build(self) -> None:
        toolbar = ctk.CTkFrame(self.body, fg_color="transparent")
        toolbar.pack(fill="x", pady=(0, 10))
        self.add_button = primary_button(toolbar, "Add Duty Clerk", self.open_add, width=130)
        self.add_button.pack(side="right")
        holder = card(self.body)
        holder.pack(fill="both", expand=True)
        self.table = DataTable(holder, [
            Column("username", "Username", 150), Column("full_name", "Full name", 220), Column("role", "Role", 120),
            Column("unit_scope", "Personnel access", 150, fmt=lambda v: v or ALL_UNITS),
            Column("is_active", "Status", 90, fmt=lambda v: "Active" if v else "Inactive"),
            Column("last_login_at", "Last sign-in", 140, fmt=fmt_datetime),
            Column("must_change_password", "Temporary password", 140, fmt=lambda v: "Yes" if v else "No", stretch=True),
        ], height=5, on_select=self._selection_changed, empty_text="No accounts.")
        self.table.pack(fill="both", expand=True, padx=8, pady=(8, 2))
        actions = ctk.CTkFrame(holder, fg_color="transparent")
        actions.pack(fill="x", padx=8, pady=(4, 8))
        self.edit_button = secondary_button(actions, "Edit", self.open_edit, width=80)
        self.edit_button.pack(side="left")
        self.permission_button = secondary_button(actions, "Permissions", self.open_permissions, width=110)
        self.permission_button.pack(side="left", padx=(8, 0))
        self.reset_button = secondary_button(actions, "Reset password", self.reset_password, width=130)
        self.reset_button.pack(side="left", padx=(8, 0))
        self.toggle_button = secondary_button(actions, "Deactivate", self.toggle_active, width=110)
        self.toggle_button.pack(side="left", padx=(8, 0))
        label(actions, "Use the Password button in the sidebar to change your own password.", theme.F_SMALL,
              theme.INK_MUTED).pack(side="right")
        self._selection_changed()

    def on_show(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        self.table.set_rows(self.safe(lambda: self.services.users.list(self.session), default=[]))

    def _selection_changed(self) -> None:
        row = self.table.selected()
        is_clerk = bool(row) and row["role"] == ROLE_CLERK
        state = "normal" if is_clerk else "disabled"
        for button in (self.edit_button, self.permission_button, self.reset_button, self.toggle_button):
            button.configure(state=state)
        self.toggle_button.configure(text="Activate" if is_clerk and not row["is_active"] else "Deactivate")

    def open_add(self) -> None:
        ClerkDialog(self, self)

    def open_edit(self) -> None:
        if row := self.table.selected():
            ClerkDialog(self, self, row)

    def open_permissions(self) -> None:
        if row := self.table.selected():
            PermissionsDialog(self, self, row)

    def reset_password(self) -> None:
        row = self.table.selected()
        if row and confirm("Reset password", f"Issue a new temporary password for {row['username']}? "
                                             "The current password will stop working."):
            password = self.safe(lambda: self.services.users.reset_password(self.session, row["id"]))
            if password:
                self.refresh()
                TemporaryPasswordDialog(self, row["username"], password)

    def toggle_active(self) -> None:
        row = self.table.selected()
        if not row:
            return
        activate = not row["is_active"]
        verb = "Activate" if activate else "Deactivate"
        if confirm(f"{verb} account", f"{verb} the account {row['username']}?"):
            self.safe(lambda: self.services.users.set_active(self.session, row["id"], activate), "Account updated.")
            self.refresh()
