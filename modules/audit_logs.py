"""Audit trail: who did what, when, and whether it was allowed."""
from __future__ import annotations

from datetime import datetime

from authentication.permissions import Permission, check
from core import validation
from database.db_manager import Database

MAX_DETAIL_LENGTH = 1000


class AuditService:
    def __init__(self, db: Database):
        self.db = db

    def record(self, session, action: str, entity_type: str = "", entity_ref: str = "",
               outcome: str = "SUCCESS", details: str = "", actor_name: str | None = None) -> None:
        """Write one entry. Passwords, keys and tokens must never be passed in ``details``."""
        self.db.execute(
            "INSERT INTO audit_logs (occurred_at, actor_user_id, actor_username, action, "
            "entity_type, entity_ref, outcome, details) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                validation.to_stored(datetime.now()),
                session.user_id if session else None,
                session.username if session else (actor_name or "system"),
                action, entity_type, str(entity_ref)[:80], outcome,
                str(details)[:MAX_DETAIL_LENGTH],
            ),
        )

    def search(self, session, text: str = "", action: str = "", outcome: str = "",
               start: object = None, end: object = None, limit: int = 1000) -> list[dict]:
        check(session, Permission.AUDIT_VIEW)
        start_day, end_day = validation.date_range(start, end)
        sql = "SELECT * FROM audit_logs WHERE 1 = 1"
        params: list = []
        if text:
            like = f"%{validation.clean_text(text, 'Search', 80)}%"
            sql += " AND (actor_username LIKE ? OR entity_ref LIKE ? OR details LIKE ?)"
            params += [like, like, like]
        if action:
            sql += " AND action = ?"
            params.append(action)
        if outcome:
            sql += " AND outcome = ?"
            params.append(outcome)
        if start_day:
            sql += " AND occurred_at >= ?"
            params.append(f"{start_day.isoformat()}T00:00:00")
        if end_day:
            sql += " AND occurred_at <= ?"
            params.append(f"{end_day.isoformat()}T23:59:59")
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        return [dict(row) for row in self.db.query(sql, params)]

    def actions(self, session) -> list[str]:
        check(session, Permission.AUDIT_VIEW)
        return [row[0] for row in self.db.query("SELECT DISTINCT action FROM audit_logs ORDER BY action")]

    def recent_activity(self, session, limit: int = 8) -> list[dict]:
        """Dashboard feed: everyone's activity with audit access, otherwise the user's own."""
        check(session, Permission.DASHBOARD_VIEW)
        if session.has(Permission.AUDIT_VIEW):
            rows = self.db.query("SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?", (limit,))
        else:
            rows = self.db.query(
                "SELECT * FROM audit_logs WHERE actor_user_id = ? ORDER BY id DESC LIMIT ?",
                (session.user_id, limit),
            )
        return [dict(row) for row in rows]
