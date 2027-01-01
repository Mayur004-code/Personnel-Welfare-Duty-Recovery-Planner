"""Shared behaviour for services: permission checks and personnel access scope."""
from __future__ import annotations

from datetime import datetime

from authentication.permissions import Permission, check
from core import validation
from core.errors import NotFound, PermissionDenied
from database.db_manager import Database
from modules.audit_logs import AuditService


def now_stored() -> str:
    return validation.to_stored(datetime.now())


class Service:
    def __init__(self, db: Database, audit: AuditService):
        self.db = db
        self.audit = audit

    def _require(self, session, permission: Permission) -> None:
        """Enforce a permission and record refused attempts in the audit log."""
        try:
            check(session, permission)
        except PermissionDenied:
            self.audit.record(session, "ACCESS_DENIED", "permission", permission.value, "DENIED")
            raise

    @staticmethod
    def _scope_sql(session, alias: str = "p") -> tuple[str, list]:
        """SQL fragment restricting results to the user's assigned unit, if any."""
        if session.unit_scope:
            return f" AND {alias}.unit = ?", [session.unit_scope]
        return "", []

    def _person_in_scope(self, session, code: str, require_active: bool = False):
        """Fetch a person the user may access. Out-of-scope looks the same as not found."""
        clean = validation.personnel_code(code)
        scope, params = self._scope_sql(session)
        row = self.db.query_one(
            f"SELECT p.* FROM personnel p WHERE p.personnel_code = ?{scope}", [clean, *params]
        )
        if row is None:
            raise NotFound(f"Personnel ID {clean} was not found in the records you can access.")
        if require_active and not row["is_active"]:
            raise NotFound(f"Personnel ID {clean} is inactive.")
        return row
