"""Role restrictions, per-clerk permissions, unit scope and the audit trail."""
from __future__ import annotations

import sqlite3
from datetime import timedelta

import pytest

from authentication.permissions import (
    CLERK_ADJUSTABLE, ROLE_ADMIN, ROLE_CLERK, ROLE_PERMISSIONS, Permission, effective_permissions,
)
from core.errors import NotFound, PermissionDenied, ValidationError
from modules.filters import ReportFilter
from modules.personnel import HIDDEN_NAME
from tests.conftest import CLERK_PASSWORD, RATINGS, recent


def test_exactly_two_roles_exist():
    assert set(ROLE_PERMISSIONS) == {ROLE_ADMIN, ROLE_CLERK}


def test_database_refuses_any_other_role(services):
    with pytest.raises(sqlite3.IntegrityError):
        services.db.execute(
            "INSERT INTO users (username, password_hash, role, full_name, created_at, updated_at) "
            "VALUES ('x', 'x', 'Personnel', 'x', 'x', 'x')")


@pytest.mark.parametrize("permission", [
    Permission.USERS_MANAGE, Permission.SETTINGS_MANAGE, Permission.BACKUP_MANAGE, Permission.SHEETS_CONFIGURE,
])
def test_admin_level_permissions_cannot_be_granted_to_clerk(permission):
    assert permission not in CLERK_ADJUSTABLE
    assert permission not in effective_permissions(ROLE_CLERK, {permission.value: True})


def test_admin_does_not_enter_duty_or_paper_data_by_default():
    assert Permission.DUTY_MANAGE not in ROLE_PERMISSIONS[ROLE_ADMIN]
    assert Permission.PAPER_ENTRY not in ROLE_PERMISSIONS[ROLE_ADMIN]


@pytest.mark.parametrize("call", [
    lambda s, c: s.users.list(c),
    lambda s, c: s.users.create_clerk(c, "other", "Other"),
    lambda s, c: s.settings.update(c, {"session_timeout_minutes": "60"}),
    lambda s, c: s.sheets.configure(c, "", "Sheet1", "", "DMY"),
    lambda s, c: s.sheets.test_connection(c),
    lambda s, c: s.backup.create(c, "x.pwpbak", "long-enough-passphrase"),
    lambda s, c: s.backup.restore(c, "x.pwpbak", "long-enough-passphrase"),
    lambda s, c: s.backup.existing_backups(c),
    lambda s, c: s.audit.search(c),
    lambda s, c: s.personnel.create(c, "P-5000"),
    lambda s, c: s.personnel.set_active(c, "P-1001", False),
    lambda s, c: s.wellbeing.update_question(c, "sleep", "a", "b", "c"),
    lambda s, c: s.demo.load(c),
])
def test_clerk_cannot_reach_admin_actions(services, clerk, person, call):
    with pytest.raises(PermissionDenied):
        call(services, clerk)


@pytest.mark.parametrize("call", [
    lambda s, c: s.duty.add_record(c, "P-1001", "2026-01-01", "08:00", "2026-01-01", "09:00", "General Duty"),
    lambda s, c: s.duty.add_schedule(c, "P-1001", "2026-01-01", "08:00", "2026-01-01", "09:00", "General Duty"),
    lambda s, c: s.paper.submit(c, "P-1001", "2026-01-01", "08:00", RATINGS),
    lambda s, c: s.wellbeing.mark_reviewed(c, []),
    lambda s, c: s.wellbeing.delete_paper(c, 1, "reason"),
])
def test_admin_cannot_enter_clerk_data(services, admin, person, call):
    with pytest.raises(PermissionDenied):
        call(services, admin)


def test_denied_attempts_are_audited(services, clerk):
    with pytest.raises(PermissionDenied):
        services.users.list(clerk)
    row = services.db.query_one("SELECT * FROM audit_logs WHERE action = 'ACCESS_DENIED'")
    assert row["outcome"] == "DENIED" and row["actor_username"] == "clerk1"


def test_admin_accounts_cannot_be_changed_through_clerk_management(services, admin):
    for call in (
        lambda: services.users.set_active(admin, admin.user_id, False),
        lambda: services.users.reset_password(admin, admin.user_id),
        lambda: services.users.update_clerk(admin, admin.user_id, "New Name"),
    ):
        with pytest.raises(ValidationError):
            call()


def test_duplicate_clerk_username_rejected(services, admin, clerk):
    from core.errors import DuplicateRecord
    with pytest.raises(DuplicateRecord):
        services.users.create_clerk(admin, "clerk1", "Someone Else")


def test_permission_can_be_revoked_and_granted_per_clerk(services, admin, clerk):
    services.users.set_permissions(admin, clerk.user_id, {
        Permission.REPORTS_EXPORT: False, Permission.AUDIT_VIEW: True,
    })
    fresh = services.auth.login("clerk1", CLERK_PASSWORD)
    assert Permission.REPORTS_EXPORT not in fresh.permissions
    assert Permission.AUDIT_VIEW in fresh.permissions
    state = services.users.permission_state(admin, clerk.user_id)
    assert state[Permission.AUDIT_VIEW] and not state[Permission.REPORTS_EXPORT]
    assert services.audit.search(fresh)  # Newly granted access works.


def test_set_permissions_rejects_non_adjustable(services, admin, clerk):
    with pytest.raises(ValidationError):
        services.users.set_permissions(admin, clerk.user_id, {Permission.USERS_MANAGE: True})


def test_names_hidden_from_clerk_but_visible_to_admin(services, admin, clerk, person):
    assert services.personnel.get(admin, person)["display_name"] == "Fictional One"
    assert services.personnel.get(clerk, person)["display_name"] == HIDDEN_NAME
    assert services.personnel.list(clerk, search="Fictional") == []  # Hidden names cannot be probed by search.


def test_granted_clerk_can_edit_without_wiping_hidden_name(services, admin, clerk, person):
    services.users.set_permissions(admin, clerk.user_id, {Permission.PERSONNEL_MANAGE: True})
    fresh = services.auth.login("clerk1", CLERK_PASSWORD)
    services.personnel.update(fresh, person, HIDDEN_NAME, "Head Constable", "Alpha Unit")
    assert services.personnel.get(admin, person)["display_name"] == "Fictional One"
    assert services.personnel.get(admin, person)["rank"] == "Head Constable"


@pytest.fixture
def scoped_clerk(services, admin):
    temporary = services.users.create_clerk(admin, "alphaclerk", "Alpha Clerk", unit_scope="Alpha Unit")
    session = services.auth.login("alphaclerk", temporary)
    services.auth.change_password(session, temporary, CLERK_PASSWORD)
    return session


def test_unit_scope_limits_personnel_records(services, scoped_clerk, person):
    assert [row["personnel_code"] for row in services.personnel.list(scoped_clerk)] == ["P-1001"]
    with pytest.raises(NotFound):
        services.personnel.get(scoped_clerk, "P-1002")
    assert services.personnel.find_codes(scoped_clerk, "P-") == ["P-1001"]


def test_unit_scope_limits_every_kind_of_data(services, clerk, scoped_clerk, person):
    start = recent(3)
    other_duty = services.duty.add_record(
        clerk, "P-1002", start.date().isoformat(), "08:00", start.date().isoformat(), "09:00", "General Duty")
    other_response = services.paper.submit(clerk, "P-1002", start.date().isoformat(), "18:00", RATINGS)
    assert services.duty.list_records(scoped_clerk, ReportFilter()) == []
    assert services.wellbeing.list(scoped_clerk, ReportFilter()) == []
    assert services.analysis.personnel_summary(scoped_clerk, ReportFilter()) == []
    assert services.analysis.dashboard_totals(scoped_clerk)["responses"] == 0
    with pytest.raises(NotFound):
        services.duty.delete_record(scoped_clerk, other_duty)
    with pytest.raises(NotFound):
        services.wellbeing.mark_reviewed(scoped_clerk, [other_response])
    with pytest.raises(NotFound):
        services.paper.submit(scoped_clerk, "P-1002", start.date().isoformat(), "19:00", RATINGS)


def test_clerk_sees_own_activity_only_on_dashboard(services, admin, clerk):
    activity = services.audit.recent_activity(clerk, limit=50)
    assert activity and all(row["actor_username"] == "clerk1" for row in activity)
    assert {row["actor_username"] for row in services.audit.recent_activity(admin, limit=50)} >= {"admin", "clerk1"}


# ------------------------------------------------------------------------ audit trail
def test_audit_log_cannot_be_edited_or_deleted(services, admin):
    with pytest.raises(sqlite3.IntegrityError):
        services.db.execute("UPDATE audit_logs SET actor_username = 'someone'")
    with pytest.raises(sqlite3.IntegrityError):
        services.db.execute("DELETE FROM audit_logs")


def test_audit_search_filters(services, admin, person):
    assert services.audit.search(admin, action="PERSONNEL_CREATED")
    assert services.audit.search(admin, text="P-1001")
    assert services.audit.search(admin, action="NO_SUCH_ACTION") == []
    assert services.audit.search(admin, outcome="DENIED") == []


def test_settings_validation(services, admin):
    with pytest.raises(ValidationError):
        services.settings.update(admin, {"session_timeout_minutes": "0"})
    with pytest.raises(ValidationError):
        services.settings.update(admin, {"session_timeout_minutes": "abc"})
    with pytest.raises(ValidationError):
        services.settings.update(admin, {"long_duty_threshold_hours": "nan"})
    with pytest.raises(ValidationError):
        services.settings.update(admin, {"concern_moderate_from": "3", "concern_higher_from": "2"})
    with pytest.raises(ValidationError):
        services.settings.update(admin, {"duty_types": ""})
    with pytest.raises(ValidationError):
        services.settings.update(admin, {"unknown_key": "1"})


def test_no_duty_thresholds_are_invented(services):
    assert services.settings.get("long_duty_threshold_hours") is None
    assert services.settings.get("min_rest_threshold_hours") is None


def test_session_timeout_setting_applies_to_new_sessions(services, admin):
    services.settings.update(admin, {"session_timeout_minutes": "30"})
    from tests.conftest import ADMIN_PASSWORD
    assert services.auth.login("admin", ADMIN_PASSWORD).timeout_seconds == timedelta(minutes=30).total_seconds()
