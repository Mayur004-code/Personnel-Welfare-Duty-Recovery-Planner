"""Application exceptions.

Every message on these classes is safe to show to the user: no SQL, internal
paths or credentials. Unexpected exceptions are logged and replaced by a generic
message in the UI layer.
"""
from __future__ import annotations


class AppError(Exception):
    """Base class for errors the user can read and act on."""


class ValidationError(AppError):
    """User input failed a validation rule."""


class AuthenticationError(AppError):
    """Login failed. The message never reveals whether the username exists."""


class AccountLocked(AuthenticationError):
    """Too many failed attempts; login is temporarily blocked."""


class SessionExpired(AppError):
    """The session ended or timed out."""


class PermissionDenied(AppError):
    """The logged-in user may not perform this action."""


class NotFound(AppError):
    """The record does not exist or is outside the user's authorized scope."""


class DuplicateRecord(AppError):
    """An identical record already exists."""


class PossibleDuplicate(AppError):
    """A similar record exists; the user may confirm and continue."""


class SyncNotConfigured(AppError):
    """Google Sheets settings or credentials are missing."""


class SyncOffline(AppError):
    """Google could not be reached, typically because there is no internet."""


class SyncFailed(AppError):
    """Google was reached but the request or the data was not usable."""


class BackupError(AppError):
    """A backup could not be created or restored."""
