"""Login, logout, lockout and password changes."""
from __future__ import annotations

from datetime import datetime, timedelta

from authentication import security
from authentication.permissions import ROLE_ADMIN, check, effective_permissions, Permission
from authentication.session import Session
from core import validation
from core.errors import AccountLocked, AuthenticationError, SessionExpired, ValidationError
from database.db_manager import Database
from modules.audit_logs import AuditService
from modules.settings import SettingsService

INVALID_LOGIN_MESSAGE = "Invalid username or password."


def _timestamp(moment: datetime | None = None) -> str:
    return validation.to_stored(moment or datetime.now())


class AuthService:
    def __init__(self, db: Database, audit: AuditService, settings: SettingsService):
        self.db = db
        self.audit = audit
        self.settings = settings

    # ------------------------------------------------------------------ first run
    def needs_first_run_setup(self) -> bool:
        return not self.db.scalar("SELECT COUNT(*) FROM users WHERE role = ?", (ROLE_ADMIN,))

    def create_first_administrator(self, username: str, full_name: str, password: str) -> None:
        """Only allowed while no Administrator exists. No default password ever ships."""
        if not self.needs_first_run_setup():
            raise ValidationError("An Administrator account already exists.")
        name = validation.username(username)
        display = validation.clean_text(full_name, "Full name", 80, required=True)
        security.validate_password_strength(password, name)
        now = _timestamp()
        with self.db.transaction():
            self.db.execute(
                "INSERT INTO users (username, password_hash, role, full_name, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (name, security.hash_password(password), ROLE_ADMIN, display, now, now),
            )
            self.audit.record(None, "ADMIN_ACCOUNT_CREATED", "user", name, actor_name=name)

    # ---------------------------------------------------------------------- login
    def login(self, username: str, password: str, now: datetime | None = None) -> Session:
        moment = now or datetime.now()
        name = (username or "").strip().lower()[:64]
        if not name or not password or len(password) > security.MAX_PASSWORD_LENGTH:
            self.audit.record(None, "LOGIN", "user", name, "FAILURE", "missing or oversized input",
                              actor_name=name or "(blank)")
            raise AuthenticationError(INVALID_LOGIN_MESSAGE)

        # Lockout state is keyed on the typed name and applies to unknown names too,
        # so an attacker cannot use the lockout to discover which usernames exist.
        attempt = self.db.query_one(
            "SELECT failed_count, locked_until FROM login_attempts WHERE username = ?", (name,)
        )
        if attempt and attempt["locked_until"]:
            locked_until = validation.from_stored(attempt["locked_until"])
            if moment < locked_until:
                security.burn_verification_time(password)
                self.audit.record(None, "LOGIN", "user", name, "DENIED", "temporarily locked", actor_name=name)
                minutes = max(1, int((locked_until - moment).total_seconds() // 60) + 1)
                raise AccountLocked(
                    f"Too many failed attempts. Try again in about {minutes} minute(s)."
                )

        user = self.db.query_one("SELECT * FROM users WHERE username = ?", (name,))
        if user is None:
            security.burn_verification_time(password)
            verified = False
        else:
            verified = security.verify_password(user["password_hash"], password)

        if not verified or not user["is_active"]:
            reason = "deactivated account" if verified else "wrong credentials"
            self._register_failure(name, attempt, moment)
            self.audit.record(None, "LOGIN", "user", name, "FAILURE", reason, actor_name=name)
            raise AuthenticationError(INVALID_LOGIN_MESSAGE)

        if security.needs_rehash(user["password_hash"]):
            self.db.execute("UPDATE users SET password_hash = ? WHERE id = ?",
                            (security.hash_password(password), user["id"]))
        self.db.execute("DELETE FROM login_attempts WHERE username = ?", (name,))
        self.db.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (_timestamp(moment), user["id"]))
        session = self._build_session(user)
        self.audit.record(session, "LOGIN", "user", name)
        return session

    def _register_failure(self, name: str, attempt, moment: datetime) -> None:
        limit = self.settings.get("max_failed_logins")
        count = (attempt["failed_count"] if attempt else 0) + 1
        locked_until = None
        if count >= limit:
            locked_until = _timestamp(moment + timedelta(minutes=self.settings.get("lockout_minutes")))
            count = 0
        self.db.execute(
            "INSERT INTO login_attempts (username, failed_count, locked_until) VALUES (?, ?, ?) "
            "ON CONFLICT(username) DO UPDATE SET failed_count = excluded.failed_count, "
            "locked_until = excluded.locked_until",
            (name, count, locked_until),
        )

    def _build_session(self, user) -> Session:
        overrides = {
            row["permission"]: bool(row["granted"])
            for row in self.db.query(
                "SELECT permission, granted FROM user_permissions WHERE user_id = ?", (user["id"],)
            )
        }
        return Session(
            user_id=user["id"],
            username=user["username"],
            full_name=user["full_name"],
            role=user["role"],
            permissions=effective_permissions(user["role"], overrides),
            unit_scope=user["unit_scope"] or None,
            must_change_password=bool(user["must_change_password"]),
            timeout_seconds=self.settings.get("session_timeout_minutes") * 60,
        )

    def logout(self, session: Session, reason: str = "LOGOUT") -> None:
        if session.ended:
            return
        session.end()
        self.audit.record(session, reason, "user", session.username)

    # ------------------------------------------------------------------- passwords
    def change_password(self, session: Session, current: str, new: str) -> None:
        if session is None or not session.is_live():
            raise SessionExpired("Your session has ended. Please log in again.")
        user = self.db.query_one("SELECT password_hash FROM users WHERE id = ?", (session.user_id,))
        if user is None or not security.verify_password(user["password_hash"], current or ""):
            self.audit.record(session, "PASSWORD_CHANGE", "user", session.username, "FAILURE",
                              "current password incorrect")
            raise ValidationError("The current password is incorrect.")
        security.validate_password_strength(new, session.username)
        if current == new:
            raise ValidationError("The new password must be different from the current one.")
        self.db.execute(
            "UPDATE users SET password_hash = ?, must_change_password = 0, updated_at = ? WHERE id = ?",
            (security.hash_password(new), _timestamp(), session.user_id),
        )
        session.must_change_password = False
        self.audit.record(session, "PASSWORD_CHANGE", "user", session.username)

    def reset_administrator_password(self, username: str, new_password: str) -> None:
        """Recovery for a forgotten Administrator password; used only by the local tool."""
        name = validation.username(username)
        row = self.db.query_one("SELECT id FROM users WHERE username = ? AND role = ?", (name, ROLE_ADMIN))
        if row is None:
            raise ValidationError("No Administrator account has that username.")
        security.validate_password_strength(new_password, name)
        with self.db.transaction():
            self.db.execute(
                "UPDATE users SET password_hash = ?, is_active = 1, updated_at = ? WHERE id = ?",
                (security.hash_password(new_password), _timestamp(), row["id"]),
            )
            self.db.execute("DELETE FROM login_attempts WHERE username = ?", (name,))
            self.audit.record(None, "ADMIN_PASSWORD_RESET_TOOL", "user", name, actor_name="local-tool")


__all__ = ["AuthService", "INVALID_LOGIN_MESSAGE", "check", "Permission"]
