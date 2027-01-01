"""Shared fixtures. Each test gets its own temporary database."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from modules.services import build_services

ADMIN_PASSWORD = "Strong-Pass-2026"
CLERK_PASSWORD = "Clerk-Pass-2026"


@pytest.fixture
def services(tmp_path, monkeypatch):
    monkeypatch.setenv("PWP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("PWP_GOOGLE_CREDENTIALS_FILE", raising=False)
    built = build_services(tmp_path / "test.db")
    yield built
    built.db.close()


@pytest.fixture
def admin(services):
    services.auth.create_first_administrator("admin", "Test Administrator", ADMIN_PASSWORD)
    return services.auth.login("admin", ADMIN_PASSWORD)


@pytest.fixture
def clerk(services, admin):
    temporary = services.users.create_clerk(admin, "clerk1", "Test Clerk")
    session = services.auth.login("clerk1", temporary)
    services.auth.change_password(session, temporary, CLERK_PASSWORD)
    return session


@pytest.fixture
def person(services, admin):
    services.personnel.create(admin, "P-1001", "Fictional One", "Constable", "Alpha Unit")
    services.personnel.create(admin, "P-1002", "Fictional Two", "Constable", "Bravo Unit")
    return "P-1001"


@pytest.fixture
def thresholds(services, admin):
    services.settings.update(admin, {"long_duty_threshold_hours": "12", "min_rest_threshold_hours": "8"})


RATINGS = {"sleep": 4, "fatigue": 2, "stress": 2, "energy": 4, "wellbeing": 4}


def recent(days: int = 3, hour: int = 8) -> datetime:
    """A moment safely in the past, so tests never depend on today's clock time."""
    moment = datetime.now() - timedelta(days=days)
    return moment.replace(hour=hour, minute=0, second=0, microsecond=0)
