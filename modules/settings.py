"""Application settings: typed definitions, validation and storage.

Duty thresholds deliberately have no default. This application does not invent
official duty rules, so long-duty and rest indicators stay off until an authorized
Administrator enters values.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from authentication.permissions import Permission
from core import validation
from core.errors import ValidationError
from database.db_manager import Database
from modules.audit_logs import AuditService
from modules.base import Service, now_stored

DEFAULT_DUTY_TYPES = ["General Duty", "Guard Duty", "Night Duty", "Training", "Administrative"]


@dataclass(frozen=True)
class SettingDef:
    kind: str  # "int", "float", "text" or "list"
    default: Any
    label: str
    help: str = ""
    minimum: float | None = None
    maximum: float | None = None
    optional: bool = False


SETTING_DEFS: dict[str, SettingDef] = {
    "welfare_lookback_days": SettingDef("int", 30, "Welfare lookback (days)", "Rolling calendar days including today.", 1, 365),
    "welfare_high_stress_rating": SettingDef("int", 4, "Stress rating counted as high", "Higher means greater concern.", 2, 5),
    "welfare_poor_sleep_rating": SettingDef("int", 2, "Sleep rating counted as poor", "Ratings at or below this value; higher means better sleep.", 1, 4),
    "welfare_min_duties": SettingDef("int", 2, "Duties needed for a Low Attention result", "Requires calculable rest as well. Missing voluntary responses never imply distress.", 2, 50),
    "welfare_min_response_days": SettingDef("int", 2, "Response dates needed for a Low Attention result", "Either sufficient duty history OR this many distinct response dates.", 2, 50),
    "session_timeout_minutes": SettingDef("int", 15, "Session timeout (minutes)",
                                          "Log out automatically after this much inactivity.", 1, 240),
    "max_failed_logins": SettingDef("int", 5, "Failed logins before lockout", "", 3, 20),
    "lockout_minutes": SettingDef("int", 5, "Lockout duration (minutes)", "", 1, 120),
    "long_duty_threshold_hours": SettingDef(
        "float", None, "Long duty threshold (hours)",
        "Duties at or above this length are flagged. Leave blank until an authorized value is known.",
        0.5, 72, optional=True),
    "min_rest_threshold_hours": SettingDef(
        "float", None, "Minimum rest threshold (hours)",
        "Rest intervals below this are flagged. Leave blank until an authorized value is known.",
        0.5, 72, optional=True),
    "repeat_indicator_count": SettingDef(
        "int", 3, "Occurrences counted as 'repeated'",
        "How many occurrences in the selected period make an indicator 'repeated'.", 2, 50),
    "high_fatigue_rating": SettingDef(
        "int", 4, "Fatigue rating counted as high", "Ratings at or above this count as high fatigue.", 2, 5),
    "concern_moderate_from": SettingDef(
        "float", 1.5, "Moderate concern starts at (0-4)",
        "Summary band only, not a clinical measure.", 0.1, 4),
    "concern_higher_from": SettingDef(
        "float", 2.5, "Higher concern starts at (0-4)",
        "Summary band only, not a clinical measure.", 0.1, 4),
    "duty_types": SettingDef("list", DEFAULT_DUTY_TYPES, "Duty types", "One per line."),
    "approved_duty_areas": SettingDef(
        "list", [], "Approved general duty areas",
        "One per line. General names only: no routes, coordinates or deployment details."),
    "sheets_spreadsheet_id": SettingDef("text", "", "Spreadsheet ID", optional=True),
    "sheets_range": SettingDef("text", "Form Responses 1", "Sheet tab name"),
    "sheets_credentials_path": SettingDef("text", "", "Service account key file", optional=True),
    "sheets_date_order": SettingDef("text", "DMY", "Date order for text timestamps"),
    "sheets_col_timestamp": SettingDef("text", "Timestamp", "Timestamp column"),
    "sheets_col_personnel": SettingDef("text", "Personnel ID", "Personnel ID column"),
    "sheets_col_sleep": SettingDef("text", "How was your sleep quality?", "Sleep column"),
    "sheets_col_fatigue": SettingDef("text", "How much fatigue are you experiencing?", "Fatigue column"),
    "sheets_col_stress": SettingDef("text", "How would you rate your current stress level?", "Stress column"),
    "sheets_col_energy": SettingDef("text", "How would you rate your energy level?", "Energy column"),
    "sheets_col_wellbeing": SettingDef("text", "How is your overall wellbeing today?", "Wellbeing column"),
    "sheets_col_comments": SettingDef("text", "Comments (optional)", "Comments column", optional=True),
}

_SHEETS_PREFIX = "sheets_"


def _parse_input(key: str, definition: SettingDef, raw: Any) -> Any:
    """Convert a value from the UI to its typed form, or raise ValidationError."""
    if definition.kind == "list":
        items = raw if isinstance(raw, (list, tuple)) else str(raw or "").splitlines()
        cleaned: list[str] = []
        for item in items:
            text = validation.clean_free_text(item, definition.label, 60)
            if text and text not in cleaned:
                cleaned.append(text)
        return cleaned
    if definition.kind == "text":
        return validation.clean_text(raw, definition.label, 1024, required=not definition.optional)

    text = str(raw if raw is not None else "").strip()
    if not text:
        if definition.optional:
            return None
        raise ValidationError(f"{definition.label} is required.")
    try:
        number: float | int = int(text) if definition.kind == "int" else float(text)
    except ValueError:
        kind = "a whole number" if definition.kind == "int" else "a number"
        raise ValidationError(f"{definition.label} must be {kind}.") from None
    if number != number or number in (float("inf"), float("-inf")):
        raise ValidationError(f"{definition.label} must be a number.")
    if definition.minimum is not None and number < definition.minimum:
        raise ValidationError(f"{definition.label} must be at least {definition.minimum:g}.")
    if definition.maximum is not None and number > definition.maximum:
        raise ValidationError(f"{definition.label} must be at most {definition.maximum:g}.")
    return number


class SettingsService(Service):
    def __init__(self, db: Database, audit: AuditService):
        super().__init__(db, audit)

    def get(self, key: str) -> Any:
        definition = SETTING_DEFS[key]
        stored = self.db.scalar("SELECT value FROM settings WHERE key = ?", (key,))
        if stored is None:
            return definition.default
        try:
            return json.loads(stored)
        except json.JSONDecodeError:
            return definition.default

    def get_many(self, keys) -> dict[str, Any]:
        return {key: self.get(key) for key in keys}

    def update(self, session, values: dict[str, Any]) -> list[str]:
        """Validate and save settings together. Returns the keys that changed."""
        for key in values:
            if key not in SETTING_DEFS:
                raise ValidationError("Unknown setting.")
        needed = {
            Permission.SHEETS_CONFIGURE if key.startswith(_SHEETS_PREFIX) else Permission.SETTINGS_MANAGE
            for key in values
        }
        for permission in needed:
            self._require(session, permission)

        parsed = {key: _parse_input(key, SETTING_DEFS[key], raw) for key, raw in values.items()}

        moderate = parsed.get("concern_moderate_from", self.get("concern_moderate_from"))
        higher = parsed.get("concern_higher_from", self.get("concern_higher_from"))
        if moderate >= higher:
            raise ValidationError("Higher concern must start above where Moderate concern starts.")
        if "duty_types" in parsed and not parsed["duty_types"]:
            raise ValidationError("At least one duty type is required.")
        if parsed.get("sheets_date_order", "DMY") not in ("DMY", "MDY"):
            raise ValidationError("Date order must be DMY or MDY.")

        changed = [key for key, value in parsed.items() if value != self.get(key)]
        if not changed:
            return []
        with self.db.transaction():
            for key in changed:
                self.db.execute(
                    "INSERT INTO settings (key, value, updated_by, updated_at) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
                    "updated_by = excluded.updated_by, updated_at = excluded.updated_at",
                    (key, json.dumps(parsed[key]), session.user_id, now_stored()),
                )
            self.audit.record(session, "SETTINGS_CHANGED", "settings", "", details=", ".join(changed))
        return changed
