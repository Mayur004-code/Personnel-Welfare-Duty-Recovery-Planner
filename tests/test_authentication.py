"""Login, logout, lockout, session timeout and password handling."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from authentication import security
from authentication.session import Session
from core.errors import AccountLocked, AuthenticationError, SessionExpired, ValidationError
from tests.conftest import ADMIN_PASSWORD, CLERK_PASSWORD


def test_empty_database_requires_first_run_setup(services):
    assert services.auth.needs_first_run_setup()
    assert services.db.scalar("SELECT COUNT(*) FROM users") == 0  # No default account ships.


def test_first_admin_only_once(services, admin):
    with pytest.raises(ValidationError):
        services.auth.create_first_administrator("second", "Second", ADMIN_PASSWORD)


def test_password_is_hashed_with_argon2_never_plain(services, admin):
    stored = services.db.scalar("SELECT password_hash FROM users WHERE username = 'admin'")
    assert stored.startswith("$argon2id$")
    assert ADMIN_PASSWORD not in stored


@pytest.mark.parametrize("weak", ["short1A", "alllowercase1234", "ALLUPPERCASE1234", "NoDigitsInThisOne"])
def test_weak_passwords_rejected(weak):
    with pytest.raises(ValidationError):
        security.validate_password_strength(weak)


def test_password_may_not_contain_username():
    with pytest.raises(ValidationError):
        security.validate_password_strength("Xadmin123456", "admin")


def test_generated_temporary_password_meets_policy():
    for _ in range(20):
        security.validate_password_strength(security.generate_temporary_password())


def test_login_success_and_logout(services, admin):
    session = services.auth.login("ADMIN ", ADMIN_PASSWORD)  # Case and spaces are normalised.
    assert session.is_live() and session.role == "Administrator"
    services.auth.logout(session)
    assert not session.is_live()
    actions = [row[0] for row in services.db.query("SELECT action FROM audit_logs")]
    assert "LOGIN" in actions and "LOGOUT" in actions


def test_same_error_for_wrong_password_and_unknown_user(services, admin):
    with pytest.raises(AuthenticationError) as wrong:
        services.auth.login("admin", "Wrong-Pass-2026")
    with pytest.raises(AuthenticationError) as unknown:
        services.auth.login("nobody", "Wrong-Pass-2026")
    assert str(wrong.value) == str(unknown.value)


@pytest.mark.parametrize("username,password", [("", "x"), ("admin", ""), ("admin", "x" * 500), (None, None)])
def test_invalid_login_input_rejected(services, admin, username, password):
    with pytest.raises(AuthenticationError):
        services.auth.login(username, password)


def test_lockout_after_repeated_failures_then_recovers(services, admin):
    start = datetime(2026, 1, 1, 12, 0)
    for _ in range(5):
        with pytest.raises(AuthenticationError):
            services.auth.login("admin", "Wrong-Pass-2026", now=start)
    # Even the correct password is refused during the lockout.
    with pytest.raises(AccountLocked):
        services.auth.login("admin", ADMIN_PASSWORD, now=start + timedelta(minutes=1))
    session = services.auth.login("admin", ADMIN_PASSWORD, now=start + timedelta(minutes=6))
    assert session.is_live()


def test_unknown_usernames_lock_the_same_way(services, admin):
    start = datetime(2026, 1, 1, 12, 0)
    for _ in range(5):
        with pytest.raises(AuthenticationError):
            services.auth.login("ghost", "Wrong-Pass-2026", now=start)
    with pytest.raises(AccountLocked):
        services.auth.login("ghost", "Wrong-Pass-2026", now=start + timedelta(minutes=1))


def test_deactivated_account_cannot_log_in(services, admin, clerk):
    services.users.set_active(admin, clerk.user_id, False)
    with pytest.raises(AuthenticationError):
        services.auth.login("clerk1", CLERK_PASSWORD)


def test_new_clerk_must_change_temporary_password(services, admin):
    temporary = services.users.create_clerk(admin, "newclerk", "New Clerk")
    session = services.auth.login("newclerk", temporary)
    assert session.must_change_password
    services.auth.change_password(session, temporary, CLERK_PASSWORD)
    assert not services.auth.login("newclerk", CLERK_PASSWORD).must_change_password


def test_change_password_requires_correct_current(services, admin):
    with pytest.raises(ValidationError):
        services.auth.change_password(admin, "Wrong-Pass-2026", "Another-Pass-2026")


def test_admin_reset_tool_clears_lockout(services, admin):
    start = datetime.now()
    for _ in range(5):
        with pytest.raises(AuthenticationError):
            services.auth.login("admin", "Wrong-Pass-2026", now=start)
    services.auth.reset_administrator_password("admin", "Recovered-Pass-2026")
    assert services.auth.login("admin", "Recovered-Pass-2026").is_live()


def test_session_times_out_after_inactivity():
    clock = {"now": 0.0}
    session = Session(1, "u", "User", "Duty Clerk", frozenset(), timeout_seconds=60, clock=lambda: clock["now"])
    clock["now"] = 59
    assert session.is_live()
    session.touch()
    clock["now"] = 118  # 59 seconds after the activity at t=59.
    assert session.is_live()
    clock["now"] = 119
    assert not session.is_live()
    session.touch()  # Activity after expiry does not revive the session.
    assert not session.is_live()


def test_expired_session_is_refused_by_services(services, admin):
    admin.end()
    with pytest.raises(SessionExpired):
        services.users.list(admin)


def test_no_passwords_written_to_audit_log(services, admin):
    with pytest.raises(AuthenticationError):
        services.auth.login("admin", "Secret-Attempt-2026")
    text = " ".join(str(tuple(row)) for row in services.db.query("SELECT * FROM audit_logs"))
    assert "Secret-Attempt-2026" not in text and ADMIN_PASSWORD not in text
