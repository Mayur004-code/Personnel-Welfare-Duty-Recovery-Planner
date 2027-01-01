"""The logged-in user's session, including the inactivity timeout."""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from authentication.permissions import Permission


@dataclass
class Session:
    user_id: int
    username: str
    full_name: str
    role: str
    permissions: frozenset[Permission]
    unit_scope: str | None = None
    must_change_password: bool = False
    timeout_seconds: float = 900
    clock: Callable[[], float] = time.monotonic
    last_activity: float = field(default=0.0)
    ended: bool = False

    def __post_init__(self) -> None:
        self.last_activity = self.clock()

    def touch(self) -> None:
        """Record user activity, unless the session has already timed out."""
        if self.is_live():
            self.last_activity = self.clock()

    def is_expired(self) -> bool:
        return self.clock() - self.last_activity >= self.timeout_seconds

    def is_live(self) -> bool:
        return not self.ended and not self.is_expired()

    def has(self, permission: Permission) -> bool:
        return permission in self.permissions

    def end(self) -> None:
        self.ended = True
