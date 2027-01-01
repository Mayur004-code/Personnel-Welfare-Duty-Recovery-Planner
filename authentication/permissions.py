"""Role-based access control.

Exactly two roles exist. Each has a default permission set. An Administrator can
adjust an individual Duty Clerk within the limits of CLERK_ADJUSTABLE; account,
settings and backup management can never be granted to a clerk.
"""
from __future__ import annotations

from enum import Enum

from core.errors import PermissionDenied, SessionExpired

ROLE_ADMIN = "Administrator"
ROLE_CLERK = "Duty Clerk"
ROLES = (ROLE_ADMIN, ROLE_CLERK)


class Permission(str, Enum):
    DASHBOARD_VIEW = "dashboard.view"
    PERSONNEL_VIEW = "personnel.view"
    PERSONNEL_VIEW_NAMES = "personnel.view_names"
    PERSONNEL_MANAGE = "personnel.manage"
    DUTY_VIEW = "duty.view"
    DUTY_MANAGE = "duty.manage"
    PAPER_ENTRY = "wellbeing.paper_entry"
    WELLBEING_VIEW = "wellbeing.view"
    WELLBEING_REVIEW = "wellbeing.review"
    WELLBEING_CORRECT = "wellbeing.correct"
    SHEETS_SYNC = "sheets.sync"
    SHEETS_CONFIGURE = "sheets.configure"
    ANALYSIS_VIEW = "analysis.view"
    REPORTS_VIEW = "reports.view"
    REPORTS_EXPORT = "reports.export"
    USERS_MANAGE = "users.manage"
    SETTINGS_MANAGE = "settings.manage"
    AUDIT_VIEW = "audit.view"
    BACKUP_MANAGE = "backup.manage"
    WELFARE_VIEW = "welfare.view"
    WELFARE_REVIEW = "welfare.review"


ROLE_PERMISSIONS: dict[str, frozenset[Permission]] = {
    ROLE_ADMIN: frozenset({
        Permission.DASHBOARD_VIEW, Permission.PERSONNEL_VIEW, Permission.PERSONNEL_VIEW_NAMES,
        Permission.PERSONNEL_MANAGE, Permission.DUTY_VIEW, Permission.WELLBEING_VIEW,
        Permission.SHEETS_SYNC, Permission.SHEETS_CONFIGURE, Permission.ANALYSIS_VIEW,
        Permission.REPORTS_VIEW, Permission.REPORTS_EXPORT, Permission.USERS_MANAGE,
        Permission.SETTINGS_MANAGE, Permission.AUDIT_VIEW, Permission.BACKUP_MANAGE,
        Permission.WELFARE_VIEW, Permission.WELFARE_REVIEW,
    }),
    ROLE_CLERK: frozenset({
        Permission.DASHBOARD_VIEW, Permission.PERSONNEL_VIEW, Permission.DUTY_VIEW,
        Permission.DUTY_MANAGE, Permission.PAPER_ENTRY, Permission.WELLBEING_VIEW,
        Permission.WELLBEING_REVIEW, Permission.WELLBEING_CORRECT, Permission.SHEETS_SYNC,
        Permission.ANALYSIS_VIEW, Permission.REPORTS_VIEW, Permission.REPORTS_EXPORT,
    }),
}

# What an Administrator may switch on or off for one Duty Clerk, with plain labels.
CLERK_ADJUSTABLE: dict[Permission, str] = {
    Permission.PERSONNEL_VIEW_NAMES: "See personnel names (otherwise hidden)",
    Permission.PERSONNEL_MANAGE: "Add and edit personnel records",
    Permission.AUDIT_VIEW: "View the audit log",
    Permission.DUTY_MANAGE: "Enter and change duty schedules and records",
    Permission.PAPER_ENTRY: "Enter paper questionnaires",
    Permission.WELLBEING_CORRECT: "Correct paper questionnaire records",
    Permission.WELLBEING_REVIEW: "Mark questionnaire responses as reviewed",
    Permission.SHEETS_SYNC: "Run Google Sheets synchronization",
    Permission.REPORTS_EXPORT: "Export reports to CSV and PDF",
}


def effective_permissions(role: str, overrides: dict[str, bool] | None = None) -> frozenset[Permission]:
    """Role defaults plus any allowed per-user adjustments."""
    granted = set(ROLE_PERMISSIONS.get(role, frozenset()))
    if role == ROLE_CLERK and overrides:
        for name, allowed in overrides.items():
            try:
                permission = Permission(name)
            except ValueError:
                continue
            if permission not in CLERK_ADJUSTABLE:
                continue
            (granted.add if allowed else granted.discard)(permission)
    return frozenset(granted)


def check(session, permission: Permission) -> None:
    """Raise unless the session is live and holds the permission."""
    if session is None or not session.is_live():
        raise SessionExpired("Your session has ended. Please log in again.")
    if permission not in session.permissions:
        raise PermissionDenied("You do not have permission to perform this action.")
