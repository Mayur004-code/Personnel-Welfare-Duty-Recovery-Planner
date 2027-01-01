"""Additive v2 migration, preceded by a verified SQLite snapshot on existing installs."""
from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

from core.errors import AppError

WELFARE_SQL = """
CREATE TABLE IF NOT EXISTS welfare_review_cases (
    id INTEGER PRIMARY KEY,
    personnel_id INTEGER NOT NULL UNIQUE REFERENCES personnel(id),
    status TEXT NOT NULL DEFAULT 'Pending' CHECK(status IN ('Pending','In Review','Resolved')),
    attention_level TEXT NOT NULL CHECK(attention_level IN
        ('High Attention','Moderate Attention','Low Attention','Insufficient Data')),
    active_indicators INTEGER NOT NULL CHECK(active_indicators IN (0,1)),
    indicators_json TEXT NOT NULL DEFAULT '[]',
    resolved_indicators_json TEXT NOT NULL DEFAULT '[]',
    snapshot_json TEXT NOT NULL DEFAULT '{}',
    last_indicator_at TEXT,
    period_start TEXT NOT NULL,
    period_end TEXT NOT NULL,
    assigned_reviewer_id INTEGER REFERENCES users(id),
    last_reviewed_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1 CHECK(version > 0)
);
CREATE INDEX IF NOT EXISTS idx_welfare_status ON welfare_review_cases(status,active_indicators);
CREATE TABLE IF NOT EXISTS welfare_review_history (
    id INTEGER PRIMARY KEY,
    case_id INTEGER NOT NULL REFERENCES welfare_review_cases(id),
    personnel_id INTEGER NOT NULL REFERENCES personnel(id),
    previous_status TEXT CHECK(previous_status IN ('Pending','In Review','Resolved')),
    new_status TEXT NOT NULL CHECK(new_status IN ('Pending','In Review','Resolved')),
    reviewer_user_id INTEGER REFERENCES users(id),
    reviewer_username TEXT NOT NULL,
    notes TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    event_type TEXT NOT NULL CHECK(event_type IN ('Detected','Review','Reopened')),
    evidence_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_welfare_history_case ON welfare_review_history(case_id,id);
CREATE TRIGGER IF NOT EXISTS welfare_history_no_update BEFORE UPDATE ON welfare_review_history
BEGIN SELECT RAISE(ABORT,'welfare review history cannot be changed'); END;
CREATE TRIGGER IF NOT EXISTS welfare_history_no_delete BEFORE DELETE ON welfare_review_history
BEGIN SELECT RAISE(ABORT,'welfare review history cannot be deleted'); END;
CREATE TABLE IF NOT EXISTS welfare_data_revision (
    id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL DEFAULT 0
);
INSERT OR IGNORE INTO welfare_data_revision(id,revision) VALUES(1,0);
"""


def backup_before_upgrade(conn: sqlite3.Connection, path: Path) -> Path | None:
    """Never migrate existing data unless a consistent, verified fallback exists.

    Stored beside normal backups, inheriting the data folder's user permissions.
    This local recovery snapshot is unencrypted; normal exported backups retain
    their existing passphrase encryption.
    """
    version = conn.execute('PRAGMA user_version').fetchone()[0]
    if version > 2:
        raise AppError('This database needs a newer version of the application.')
    existing = conn.execute("SELECT 1 FROM sqlite_master WHERE name='personnel'").fetchone()
    if version >= 2 or not existing:
        return None
    folder = path.parent / 'backups'
    folder.mkdir(parents=True, exist_ok=True)
    destination = folder / f'before_welfare_v2_{datetime.now():%Y%m%d_%H%M%S_%f}.db'
    try:
        with sqlite3.connect(destination) as target:
            conn.backup(target)
            if target.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise AppError('The migration backup failed its integrity check.')
            # Compare the complete logical database, including existing accounts.
            if list(conn.iterdump()) != list(target.iterdump()):
                raise AppError('The migration backup did not match the existing database.')
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    return destination


def install(conn: sqlite3.Connection) -> None:
    """Runs inside schema initialization's transaction; no source tables altered."""
    statements = [WELFARE_SQL]
    # All writers, including paper, Sheets, corrections, deletion and direct SQL,
    # invalidate welfare calculations in the same transaction as their data change.
    for table in ('personnel', 'duty_records', 'wellbeing_responses', 'settings', 'questionnaire_questions'):
        for action in ('INSERT', 'UPDATE', 'DELETE'):
            statements.append(f'''CREATE TRIGGER IF NOT EXISTS welfare_revision_{table}_{action.lower()}
                AFTER {action} ON {table} BEGIN
                UPDATE welfare_data_revision SET revision=revision+1 WHERE id=1; END;''')
    try:
        conn.executescript('BEGIN IMMEDIATE;\n' + '\n'.join(statements) + '\nPRAGMA user_version=2;\nCOMMIT;')
    except Exception:
        conn.rollback()
        raise
