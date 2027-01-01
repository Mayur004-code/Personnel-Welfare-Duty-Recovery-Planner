"""Personnel records. Data is kept minimal and people are identified by Personnel ID."""
from __future__ import annotations

import csv
import sqlite3
from dataclasses import dataclass, field

from authentication.permissions import Permission
from core import validation
from core.errors import AppError, DuplicateRecord, ValidationError
from modules.base import Service, now_stored

HIDDEN_NAME = "Hidden"
MAX_CSV_BYTES = 2 * 1024 * 1024


@dataclass
class PersonnelImportResult:
    added: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)


class PersonnelService(Service):
    def _present(self, session, row) -> dict:
        data = dict(row)
        if not session.has(Permission.PERSONNEL_VIEW_NAMES):
            data["display_name"] = HIDDEN_NAME
        return data

    def list(self, session, search: str = "", include_inactive: bool = True, unit: str = "") -> list[dict]:
        self._require(session, Permission.PERSONNEL_VIEW)
        scope, params = self._scope_sql(session)
        sql = f"SELECT p.* FROM personnel p WHERE 1 = 1{scope}"
        term = validation.clean_text(search, "Search", 60)
        if term:
            like = f"%{term}%"
            if session.has(Permission.PERSONNEL_VIEW_NAMES):
                sql += " AND (p.personnel_code LIKE ? OR p.rank LIKE ? OR p.unit LIKE ? OR p.display_name LIKE ?)"
                params += [like, like, like, like]
            else:
                sql += " AND (p.personnel_code LIKE ? OR p.rank LIKE ? OR p.unit LIKE ?)"
                params += [like, like, like]
        if not include_inactive:
            sql += " AND p.is_active = 1"
        if unit:
            sql += " AND p.unit = ?"
            params.append(unit)
        sql += " ORDER BY p.personnel_code"
        return [self._present(session, row) for row in self.db.query(sql, params)]

    def get(self, session, code: str) -> dict:
        self._require(session, Permission.PERSONNEL_VIEW)
        return self._present(session, self._person_in_scope(session, code))

    def find_codes(self, session, prefix: str, limit: int = 12, active_only: bool = True) -> list[str]:
        """Personnel IDs starting with the typed text, for search boxes."""
        self._require(session, Permission.PERSONNEL_VIEW)
        scope, params = self._scope_sql(session)
        text = str(prefix or "").strip().upper()[:20].replace("%", "").replace("_", "")
        sql = f"SELECT p.personnel_code FROM personnel p WHERE p.personnel_code LIKE ?{scope}"
        if active_only:
            sql += " AND p.is_active = 1"
        sql += " ORDER BY p.personnel_code LIMIT ?"
        return [row[0] for row in self.db.query(sql, [f"{text}%", *params, limit])]

    def units(self, session) -> list[str]:
        self._require(session, Permission.PERSONNEL_VIEW)
        scope, params = self._scope_sql(session)
        rows = self.db.query(
            f"SELECT DISTINCT p.unit FROM personnel p WHERE p.unit <> ''{scope} ORDER BY p.unit", params
        )
        return [row[0] for row in rows]

    @staticmethod
    def _clean_fields(display_name: object, rank: object, unit: object) -> tuple[str, str, str]:
        return (
            validation.clean_text(display_name, "Name", 80),
            validation.clean_text(rank, "Rank", 40),
            validation.clean_text(unit, "Unit", 60),
        )

    def _check_unit_allowed(self, session, unit: str) -> None:
        if session.unit_scope and unit != session.unit_scope:
            raise ValidationError(f"You can only manage personnel in {session.unit_scope}.")

    def create(self, session, code: str, display_name: str = "", rank: str = "", unit: str = "") -> int:
        self._require(session, Permission.PERSONNEL_MANAGE)
        clean_code = validation.personnel_code(code)
        name, clean_rank, clean_unit = self._clean_fields(display_name, rank, unit)
        self._check_unit_allowed(session, clean_unit)
        now = now_stored()
        with self.db.transaction():
            try:
                cursor = self.db.execute(
                    "INSERT INTO personnel (personnel_code, display_name, rank, unit, created_by, "
                    "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (clean_code, name, clean_rank, clean_unit, session.user_id, now, now),
                )
            except sqlite3.IntegrityError:
                raise DuplicateRecord(f"Personnel ID {clean_code} already exists.") from None
            self.audit.record(session, "PERSONNEL_CREATED", "personnel", clean_code)
        return cursor.lastrowid

    def update(self, session, code: str, display_name: str | None, rank: str, unit: str) -> None:
        self._require(session, Permission.PERSONNEL_MANAGE)
        current = self._person_in_scope(session, code)
        if display_name is None or display_name == HIDDEN_NAME:
            # A user who cannot see names must not overwrite the hidden value.
            display_name = current["display_name"]
        name, clean_rank, clean_unit = self._clean_fields(display_name, rank, unit)
        self._check_unit_allowed(session, clean_unit)
        changed = [
            label for label, old, new in (
                ("name", current["display_name"], name),
                ("rank", current["rank"], clean_rank),
                ("unit", current["unit"], clean_unit),
            ) if old != new
        ]
        if not changed:
            return
        with self.db.transaction():
            self.db.execute(
                "UPDATE personnel SET display_name = ?, rank = ?, unit = ?, updated_at = ? WHERE id = ?",
                (name, clean_rank, clean_unit, now_stored(), current["id"]),
            )
            self.audit.record(session, "PERSONNEL_UPDATED", "personnel", current["personnel_code"],
                              details="changed: " + ", ".join(changed))

    def set_active(self, session, code: str, active: bool) -> None:
        self._require(session, Permission.PERSONNEL_MANAGE)
        current = self._person_in_scope(session, code)
        with self.db.transaction():
            self.db.execute("UPDATE personnel SET is_active = ?, updated_at = ? WHERE id = ?",
                            (int(active), now_stored(), current["id"]))
            self.audit.record(session, "PERSONNEL_ACTIVATED" if active else "PERSONNEL_DEACTIVATED",
                              "personnel", current["personnel_code"])

    def import_csv(self, session, path: str) -> PersonnelImportResult:
        """Add personnel from a CSV with columns personnel_id, name, rank, unit."""
        self._require(session, Permission.PERSONNEL_MANAGE)
        source = validation.safe_input_path(path, (".csv",), MAX_CSV_BYTES)
        result = PersonnelImportResult()
        try:
            with source.open(newline="", encoding="utf-8-sig") as handle:
                reader = csv.DictReader(handle)
                headers = {(name or "").strip().lower() for name in (reader.fieldnames or [])}
                if "personnel_id" not in headers:
                    raise ValidationError("The CSV must have a personnel_id column.")
                for number, row in enumerate(reader, start=2):
                    values = {(key or "").strip().lower(): value for key, value in row.items()}
                    try:
                        self.create(session, values.get("personnel_id", ""), values.get("name", ""),
                                    values.get("rank", ""), values.get("unit", ""))
                        result.added += 1
                    except DuplicateRecord:
                        result.skipped += 1
                    except ValidationError as error:
                        result.errors.append(f"Row {number}: {error}")
        except (UnicodeDecodeError, csv.Error):
            raise ValidationError("The file could not be read as a UTF-8 CSV file.") from None
        except OSError:
            raise AppError("The file could not be opened.") from None
        self.audit.record(session, "PERSONNEL_CSV_IMPORT", "personnel", "",
                          details=f"added {result.added}, skipped {result.skipped}, errors {len(result.errors)}")
        return result
