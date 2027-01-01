"""Duty Clerk account management and per-user permissions (Administrator only)."""
from __future__ import annotations

import sqlite3

from authentication import security
from authentication.permissions import CLERK_ADJUSTABLE, ROLE_CLERK, Permission, effective_permissions
from core import validation
from core.errors import DuplicateRecord, NotFound, ValidationError
from modules.base import Service, now_stored


class UserService(Service):
    def list(self, session) -> list[dict]:
        self._require(session, Permission.USERS_MANAGE)
        rows = self.db.query(
            "SELECT id, username, full_name, role, is_active, must_change_password, unit_scope, "
            "last_login_at, created_at FROM users ORDER BY role, username"
        )
        return [dict(row) for row in rows]

    def _clerk(self, user_id: int):
        row = self.db.query_one("SELECT * FROM users WHERE id = ?", (user_id,))
        if row is None:
            raise NotFound("Account not found.")
        if row["role"] != ROLE_CLERK:
            raise ValidationError("Administrator accounts cannot be changed from this screen.")
        return row

    def create_clerk(self, session, username: str, full_name: str, unit_scope: str = "") -> str:
        """Create a Duty Clerk. Returns a temporary password, shown to the Administrator once."""
        self._require(session, Permission.USERS_MANAGE)
        name = validation.username(username)
        display = validation.clean_text(full_name, "Full name", 80, required=True)
        scope = validation.clean_text(unit_scope, "Unit", 60) or None
        temporary = security.generate_temporary_password()
        now = now_stored()
        with self.db.transaction():
            try:
                self.db.execute(
                    "INSERT INTO users (username, password_hash, role, full_name, must_change_password, "
                    "unit_scope, created_at, updated_at) VALUES (?, ?, ?, ?, 1, ?, ?, ?)",
                    (name, security.hash_password(temporary), ROLE_CLERK, display, scope, now, now),
                )
            except sqlite3.IntegrityError:
                raise DuplicateRecord(f"The username {name} is already taken.") from None
            self.audit.record(session, "CLERK_CREATED", "user", name)
        return temporary

    def update_clerk(self, session, user_id: int, full_name: str, unit_scope: str = "") -> None:
        self._require(session, Permission.USERS_MANAGE)
        clerk = self._clerk(user_id)
        display = validation.clean_text(full_name, "Full name", 80, required=True)
        scope = validation.clean_text(unit_scope, "Unit", 60) or None
        with self.db.transaction():
            self.db.execute("UPDATE users SET full_name = ?, unit_scope = ?, updated_at = ? WHERE id = ?",
                            (display, scope, now_stored(), user_id))
            self.audit.record(session, "CLERK_UPDATED", "user", clerk["username"],
                              details=f"unit access: {scope or 'all units'}")

    def set_active(self, session, user_id: int, active: bool) -> None:
        self._require(session, Permission.USERS_MANAGE)
        clerk = self._clerk(user_id)
        with self.db.transaction():
            self.db.execute("UPDATE users SET is_active = ?, updated_at = ? WHERE id = ?",
                            (int(active), now_stored(), user_id))
            self.audit.record(session, "CLERK_ACTIVATED" if active else "CLERK_DEACTIVATED",
                              "user", clerk["username"])

    def reset_password(self, session, user_id: int) -> str:
        """Issue a new temporary password for a clerk, also clearing any lockout."""
        self._require(session, Permission.USERS_MANAGE)
        clerk = self._clerk(user_id)
        temporary = security.generate_temporary_password()
        with self.db.transaction():
            self.db.execute(
                "UPDATE users SET password_hash = ?, must_change_password = 1, updated_at = ? WHERE id = ?",
                (security.hash_password(temporary), now_stored(), user_id),
            )
            self.db.execute("DELETE FROM login_attempts WHERE username = ?", (clerk["username"],))
            self.audit.record(session, "CLERK_PASSWORD_RESET", "user", clerk["username"])
        return temporary

    def permission_state(self, session, user_id: int) -> dict[Permission, bool]:
        """Current on/off state of each adjustable permission for one clerk."""
        self._require(session, Permission.USERS_MANAGE)
        self._clerk(user_id)
        overrides = {
            row["permission"]: bool(row["granted"])
            for row in self.db.query(
                "SELECT permission, granted FROM user_permissions WHERE user_id = ?", (user_id,)
            )
        }
        effective = effective_permissions(ROLE_CLERK, overrides)
        return {permission: permission in effective for permission in CLERK_ADJUSTABLE}

    def set_permissions(self, session, user_id: int, states: dict[Permission, bool]) -> None:
        self._require(session, Permission.USERS_MANAGE)
        clerk = self._clerk(user_id)
        for permission in states:
            if permission not in CLERK_ADJUSTABLE:
                raise ValidationError("That permission cannot be given to a Duty Clerk.")
        defaults = effective_permissions(ROLE_CLERK)
        with self.db.transaction():
            self.db.execute("DELETE FROM user_permissions WHERE user_id = ?", (user_id,))
            changed = []
            for permission, allowed in states.items():
                if allowed != (permission in defaults):
                    self.db.execute(
                        "INSERT INTO user_permissions (user_id, permission, granted) VALUES (?, ?, ?)",
                        (user_id, permission.value, int(allowed)),
                    )
                    changed.append(f"{permission.value}={'on' if allowed else 'off'}")
            self.audit.record(session, "CLERK_PERMISSIONS_CHANGED", "user", clerk["username"],
                              details=", ".join(changed) or "reset to role defaults")
