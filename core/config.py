"""Application paths and environment configuration.

Runtime data (database, backups, exports, logs) lives in the current user's
profile rather than in the source tree. That keeps personnel data out of Git and
under the Windows per-user folder permissions.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

APP_NAME = "Personnel Welfare & Duty Recovery Planner"
APP_SHORT_NAME = "Welfare Planner"
APP_VERSION = "1.0.0"
PROTOTYPE_NOTICE = (
    "Academic prototype using fictional data. Not an officially approved or "
    "certified system. Real use requires formal security, privacy and "
    "authorization reviews."
)


def source_root() -> Path:
    """Folder holding bundled read-only files (works under PyInstaller too)."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent.parent


def install_root() -> Path:
    """Folder the user runs the application from; used to find an optional .env."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


def load_environment() -> None:
    """Load a local .env file if one exists. Real variables take priority."""
    load_dotenv(install_root() / ".env", override=False)


def data_dir() -> Path:
    override = os.environ.get("PWP_DATA_DIR", "").strip()
    if override:
        base = Path(override)
    else:
        local = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
        base = Path(local) / "PersonnelWelfarePlanner"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _sub_dir(name: str) -> Path:
    path = data_dir() / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def database_path() -> Path:
    return data_dir() / "welfare_planner.db"


def backups_dir() -> Path:
    return _sub_dir("backups")


def exports_dir() -> Path:
    return _sub_dir("exports")


def logs_dir() -> Path:
    return _sub_dir("logs")


def google_credentials_env() -> str:
    """Service-account file path from the environment, if set."""
    return os.environ.get("PWP_GOOGLE_CREDENTIALS_FILE", "").strip()
