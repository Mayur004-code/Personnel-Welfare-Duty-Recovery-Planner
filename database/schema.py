"""Database schema. Created automatically the first time the application runs.

Dates and times are stored as local ISO-8601 text (YYYY-MM-DDTHH:MM:SS), which
sorts correctly as text and lets CHECK constraints compare values directly.

Durations and rest intervals are not stored: they are calculated from duty start
and end times so they can never disagree with the source data.
"""
from __future__ import annotations

import sqlite3

SCHEMA_VERSION = 2

REQUIRED_TABLES = (
    "users", "user_permissions", "login_attempts", "personnel", "duty_schedules",
    "duty_records", "questionnaire_questions", "wellbeing_responses", "reports",
    "settings", "audit_logs", "sync_history",
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id                    INTEGER PRIMARY KEY,
    username              TEXT NOT NULL UNIQUE,
    password_hash         TEXT NOT NULL,
    role                  TEXT NOT NULL CHECK (role IN ('Administrator', 'Duty Clerk')),
    full_name             TEXT NOT NULL,
    is_active             INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    must_change_password  INTEGER NOT NULL DEFAULT 0 CHECK (must_change_password IN (0, 1)),
    unit_scope            TEXT,
    last_login_at         TEXT,
    created_at            TEXT NOT NULL,
    updated_at            TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_permissions (
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    permission  TEXT NOT NULL,
    granted     INTEGER NOT NULL CHECK (granted IN (0, 1)),
    PRIMARY KEY (user_id, permission)
);

CREATE TABLE IF NOT EXISTS login_attempts (
    username      TEXT PRIMARY KEY,
    failed_count  INTEGER NOT NULL DEFAULT 0,
    locked_until  TEXT
);

CREATE TABLE IF NOT EXISTS personnel (
    id             INTEGER PRIMARY KEY,
    personnel_code TEXT NOT NULL UNIQUE,
    display_name   TEXT NOT NULL DEFAULT '',
    rank           TEXT NOT NULL DEFAULT '',
    unit           TEXT NOT NULL DEFAULT '',
    is_active      INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_by     INTEGER REFERENCES users(id),
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_personnel_unit ON personnel(unit);

CREATE TABLE IF NOT EXISTS duty_schedules (
    id            INTEGER PRIMARY KEY,
    personnel_id  INTEGER NOT NULL REFERENCES personnel(id),
    duty_type     TEXT NOT NULL,
    start_at      TEXT NOT NULL,
    end_at        TEXT NOT NULL,
    duty_area     TEXT NOT NULL DEFAULT '',
    remarks       TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL DEFAULT 'Planned'
                  CHECK (status IN ('Planned', 'Completed', 'Cancelled')),
    created_by    INTEGER REFERENCES users(id),
    updated_by    INTEGER REFERENCES users(id),
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    CHECK (end_at > start_at)
);
CREATE INDEX IF NOT EXISTS idx_schedules_person_start ON duty_schedules(personnel_id, start_at);
CREATE INDEX IF NOT EXISTS idx_schedules_start ON duty_schedules(start_at);

CREATE TABLE IF NOT EXISTS duty_records (
    id            INTEGER PRIMARY KEY,
    personnel_id  INTEGER NOT NULL REFERENCES personnel(id),
    schedule_id   INTEGER REFERENCES duty_schedules(id) ON DELETE SET NULL,
    duty_type     TEXT NOT NULL,
    start_at      TEXT NOT NULL,
    end_at        TEXT NOT NULL,
    duty_area     TEXT NOT NULL DEFAULT '',
    remarks       TEXT NOT NULL DEFAULT '',
    created_by    INTEGER REFERENCES users(id),
    updated_by    INTEGER REFERENCES users(id),
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    CHECK (end_at > start_at)
);
CREATE INDEX IF NOT EXISTS idx_records_person_start ON duty_records(personnel_id, start_at);
CREATE INDEX IF NOT EXISTS idx_records_start ON duty_records(start_at);

CREATE TABLE IF NOT EXISTS questionnaire_questions (
    key            TEXT PRIMARY KEY
                   CHECK (key IN ('sleep', 'fatigue', 'stress', 'energy', 'wellbeing')),
    display_order  INTEGER NOT NULL,
    question_text  TEXT NOT NULL,
    low_label      TEXT NOT NULL,
    high_label     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS wellbeing_responses (
    id                 INTEGER PRIMARY KEY,
    personnel_id       INTEGER NOT NULL REFERENCES personnel(id),
    submitted_at       TEXT NOT NULL,
    source             TEXT NOT NULL CHECK (source IN ('Google Form', 'Paper')),
    sleep              INTEGER NOT NULL CHECK (sleep BETWEEN 1 AND 5),
    fatigue            INTEGER NOT NULL CHECK (fatigue BETWEEN 1 AND 5),
    stress             INTEGER NOT NULL CHECK (stress BETWEEN 1 AND 5),
    energy             INTEGER NOT NULL CHECK (energy BETWEEN 1 AND 5),
    wellbeing          INTEGER NOT NULL CHECK (wellbeing BETWEEN 1 AND 5),
    comments           TEXT NOT NULL DEFAULT '',
    possible_duplicate INTEGER NOT NULL DEFAULT 0 CHECK (possible_duplicate IN (0, 1)),
    review_status      TEXT NOT NULL DEFAULT 'Pending'
                       CHECK (review_status IN ('Pending', 'Reviewed')),
    entered_by         INTEGER REFERENCES users(id),
    reviewed_by        INTEGER REFERENCES users(id),
    reviewed_at        TEXT,
    corrected_by       INTEGER REFERENCES users(id),
    corrected_at       TEXT,
    correction_reason  TEXT,
    sync_id            INTEGER REFERENCES sync_history(id),
    created_at         TEXT NOT NULL,
    UNIQUE (personnel_id, submitted_at)
);
CREATE INDEX IF NOT EXISTS idx_responses_submitted ON wellbeing_responses(submitted_at);
CREATE INDEX IF NOT EXISTS idx_responses_source ON wellbeing_responses(source);

CREATE TABLE IF NOT EXISTS reports (
    id            INTEGER PRIMARY KEY,
    report_type   TEXT NOT NULL,
    period_label  TEXT NOT NULL,
    filters_json  TEXT NOT NULL DEFAULT '{}',
    file_format   TEXT NOT NULL CHECK (file_format IN ('CSV', 'PDF')),
    file_name     TEXT NOT NULL,
    row_count     INTEGER NOT NULL DEFAULT 0,
    generated_by  INTEGER REFERENCES users(id),
    generated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_reports_generated ON reports(generated_at);

CREATE TABLE IF NOT EXISTS settings (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL,
    updated_by  INTEGER REFERENCES users(id),
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id             INTEGER PRIMARY KEY,
    occurred_at    TEXT NOT NULL,
    actor_user_id  INTEGER,
    actor_username TEXT NOT NULL,
    action         TEXT NOT NULL,
    entity_type    TEXT NOT NULL DEFAULT '',
    entity_ref     TEXT NOT NULL DEFAULT '',
    outcome        TEXT NOT NULL DEFAULT 'SUCCESS'
                   CHECK (outcome IN ('SUCCESS', 'FAILURE', 'DENIED')),
    details        TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_audit_time ON audit_logs(occurred_at);
CREATE INDEX IF NOT EXISTS idx_audit_action ON audit_logs(action);

-- The audit trail is append-only: the application cannot edit or remove entries.
CREATE TRIGGER IF NOT EXISTS audit_logs_no_update BEFORE UPDATE ON audit_logs
BEGIN SELECT RAISE(ABORT, 'audit log entries cannot be changed'); END;
CREATE TRIGGER IF NOT EXISTS audit_logs_no_delete BEFORE DELETE ON audit_logs
BEGIN SELECT RAISE(ABORT, 'audit log entries cannot be deleted'); END;

CREATE TABLE IF NOT EXISTS sync_history (
    id             INTEGER PRIMARY KEY,
    started_at     TEXT NOT NULL,
    finished_at    TEXT,
    origin         TEXT NOT NULL CHECK (origin IN ('Google Sheets', 'CSV file')),
    status         TEXT NOT NULL CHECK (status IN ('Success', 'Partial', 'Failed')),
    rows_read      INTEGER NOT NULL DEFAULT 0,
    imported       INTEGER NOT NULL DEFAULT 0,
    duplicates     INTEGER NOT NULL DEFAULT 0,
    rejected       INTEGER NOT NULL DEFAULT 0,
    message        TEXT NOT NULL DEFAULT '',
    initiated_by   INTEGER REFERENCES users(id)
);
CREATE INDEX IF NOT EXISTS idx_sync_started ON sync_history(started_at);
"""

DEFAULT_QUESTIONS = (
    ("sleep", 1, "How was your sleep quality?", "Very poor", "Very good"),
    ("fatigue", 2, "How much fatigue are you experiencing?", "None", "Very high"),
    ("stress", 3, "How would you rate your current stress level?", "Very low", "Very high"),
    ("energy", 4, "How would you rate your energy level?", "Very low", "Very high"),
    ("wellbeing", 5, "How is your overall wellbeing today?", "Very poor", "Very good"),
)


def initialize(conn: sqlite3.Connection) -> None:
    """Create all tables and default questionnaire wording. Safe to run repeatedly."""
    conn.executescript(SCHEMA_SQL)
    conn.executemany(
        "INSERT OR IGNORE INTO questionnaire_questions "
        "(key, display_order, question_text, low_label, high_label) VALUES (?, ?, ?, ?, ?)",
        DEFAULT_QUESTIONS,
    )
    conn.commit()
    from database.welfare_migration import install
    install(conn)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    conn.commit()
