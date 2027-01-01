"""Encrypted database backup and restore.

Backup file layout: MAGIC + 16-byte salt + Fernet token.
The key is derived from the user's passphrase with scrypt. Fernet (AES-128-CBC with
HMAC-SHA256) detects both wrong passphrases and tampered files.
"""
from __future__ import annotations

import base64
import os
import secrets
import sqlite3
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from core.errors import BackupError, ValidationError
from database import schema
from database.db_manager import Database

MAGIC = b"PWPBAK1\n"
SALT_BYTES = 16
MIN_PASSPHRASE_LENGTH = 10
MAX_BACKUP_BYTES = 512 * 1024 * 1024


def _derive_key(passphrase: str, salt: bytes) -> bytes:
    kdf = Scrypt(salt=salt, length=32, n=2**15, r=8, p=1)
    return base64.urlsafe_b64encode(kdf.derive(passphrase.encode("utf-8")))


def _check_passphrase(passphrase: str) -> None:
    if len(passphrase) < MIN_PASSPHRASE_LENGTH:
        raise ValidationError(
            f"Backup passphrase must be at least {MIN_PASSPHRASE_LENGTH} characters."
        )


def _snapshot_bytes(db: Database, work_dir: Path) -> bytes:
    """Copy the live database consistently using SQLite's backup API."""
    temp_path = work_dir / f"snapshot_{secrets.token_hex(8)}.tmp"
    try:
        target = sqlite3.connect(temp_path)
        try:
            db.conn.backup(target)
        finally:
            target.close()
        return temp_path.read_bytes()
    finally:
        temp_path.unlink(missing_ok=True)


def _write_atomic(path: Path, payload: bytes) -> None:
    temp_path = path.with_name(f"{path.name}.{secrets.token_hex(4)}.part")
    try:
        temp_path.write_bytes(payload)
        os.replace(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)


def create_backup(db: Database, destination: Path, passphrase: str) -> int:
    """Write an encrypted backup. Returns the backup size in bytes."""
    _check_passphrase(passphrase)
    plain = _snapshot_bytes(db, db.path.parent)
    salt = secrets.token_bytes(SALT_BYTES)
    token = Fernet(_derive_key(passphrase, salt)).encrypt(plain)
    payload = MAGIC + salt + token
    _write_atomic(destination, payload)
    return len(payload)


def _decrypt(source: Path, passphrase: str) -> bytes:
    if source.stat().st_size > MAX_BACKUP_BYTES:
        raise BackupError("The backup file is too large.")
    raw = source.read_bytes()
    if not raw.startswith(MAGIC) or len(raw) <= len(MAGIC) + SALT_BYTES:
        raise BackupError("This is not a valid Welfare Planner backup file.")
    salt = raw[len(MAGIC):len(MAGIC) + SALT_BYTES]
    token = raw[len(MAGIC) + SALT_BYTES:]
    try:
        return Fernet(_derive_key(passphrase, salt)).decrypt(token)
    except InvalidToken:
        raise BackupError(
            "The backup could not be opened. The passphrase is wrong or the file is damaged."
        ) from None


def _validate_database_file(path: Path) -> None:
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    except sqlite3.Error:
        raise BackupError("The backup does not contain a usable database.") from None
    try:
        if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise BackupError("The database inside the backup failed its integrity check.")
        found = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if missing := set(schema.REQUIRED_TABLES) - found:
            raise BackupError(f"The backup is missing {len(missing)} required table(s).")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > schema.SCHEMA_VERSION:
            raise BackupError("This backup was created by a newer version of the application.")
        if version >= 2 and not {'welfare_review_cases', 'welfare_review_history', 'welfare_data_revision'} <= found:
            raise BackupError("The backup is missing its welfare review tables.")
        admins = conn.execute(
            "SELECT COUNT(*) FROM users WHERE role = 'Administrator' AND is_active = 1"
        ).fetchone()[0]
        if not admins:
            raise BackupError("The backup has no active Administrator account.")
    except sqlite3.DatabaseError:
        raise BackupError("The backup does not contain a usable database.") from None
    finally:
        conn.close()


def verify_backup(source: Path, passphrase: str) -> None:
    """Fully check a backup without changing the live database."""
    plain = _decrypt(source, passphrase)
    with tempfile.TemporaryDirectory(prefix="pwp_verify_") as folder:
        temp_path = Path(folder) / "verify.db"
        temp_path.write_bytes(plain)
        _validate_database_file(temp_path)


def restore_backup(db: Database, source: Path, passphrase: str, safety_copy: Path) -> None:
    """Replace the live database with a backup.

    The backup is fully validated first and the current database is saved to
    ``safety_copy`` (encrypted with the same passphrase), so a failed or mistaken
    restore can be undone.
    """
    plain = _decrypt(source, passphrase)
    temp_path = db.path.parent / f"restore_{secrets.token_hex(8)}.tmp"
    try:
        temp_path.write_bytes(plain)
        _validate_database_file(temp_path)
        create_backup(db, safety_copy, passphrase)
        db.close()
        try:
            os.replace(temp_path, db.path)
        finally:
            db.open()
    finally:
        temp_path.unlink(missing_ok=True)
