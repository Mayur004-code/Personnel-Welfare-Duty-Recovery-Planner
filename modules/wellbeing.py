"""Wellbeing responses from both channels, stored in one consistent format.

These are self-reported ratings, not a medical examination.

Duplicate rules:
* Same person and same date-time: treated as the same response and never saved twice.
* Same person and same date, different time: saved but flagged for clerk review.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from authentication.permissions import Permission
from core import validation
from core.errors import DuplicateRecord, NotFound, ValidationError
from modules import calculations as calc
from modules.base import Service, now_stored
from modules.filters import ReportFilter, date_sql

SOURCE_GOOGLE = "Google Form"
SOURCE_PAPER = "Paper"
SOURCES = (SOURCE_GOOGLE, SOURCE_PAPER)
RATING_FIELDS = {
    "sleep": "Sleep quality", "fatigue": "Fatigue", "stress": "Stress",
    "energy": "Energy", "wellbeing": "Overall wellbeing",
}
CLOCK_TOLERANCE = timedelta(days=1)


def clean_ratings(ratings: dict) -> dict[str, int]:
    return {key: validation.rating(ratings.get(key), label) for key, label in RATING_FIELDS.items()}


class WellbeingService(Service):
    # ----------------------------------------------------------------- shared save
    def exact_duplicate_exists(self, personnel_id: int, submitted_at: datetime) -> bool:
        return bool(self.db.scalar(
            "SELECT 1 FROM wellbeing_responses WHERE personnel_id = ? AND submitted_at = ?",
            (personnel_id, validation.to_stored(submitted_at)),
        ))

    def same_day_responses(self, personnel_id: int, day, exclude_id: int | None = None) -> list[dict]:
        sql = ("SELECT id, submitted_at, source FROM wellbeing_responses WHERE personnel_id = ? "
               "AND submitted_at >= ? AND submitted_at <= ?")
        params: list = [personnel_id, f"{day.isoformat()}T00:00:00", f"{day.isoformat()}T23:59:59"]
        if exclude_id is not None:
            sql += " AND id <> ?"
            params.append(exclude_id)
        return [dict(row) for row in self.db.query(sql, params)]

    def save_response(self, personnel_id: int, submitted_at: datetime, source: str, ratings: dict,
                      comments: str, entered_by: int | None, sync_id: int | None = None) -> int:
        """The single place responses are inserted, for both Paper and Google Form."""
        if source not in SOURCES:
            raise ValidationError("Unknown response source.")
        if submitted_at > datetime.now() + CLOCK_TOLERANCE:
            raise ValidationError("Submission date cannot be in the future.")
        if self.exact_duplicate_exists(personnel_id, submitted_at):
            raise DuplicateRecord("A response with this Personnel ID and date-time already exists.")
        clean = clean_ratings(ratings)
        same_day = self.same_day_responses(personnel_id, submitted_at.date())
        with self.db.transaction():
            cursor = self.db.execute(
                "INSERT INTO wellbeing_responses (personnel_id, submitted_at, source, sleep, fatigue, stress, "
                "energy, wellbeing, comments, possible_duplicate, entered_by, sync_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (personnel_id, validation.to_stored(submitted_at), source, clean["sleep"], clean["fatigue"],
                 clean["stress"], clean["energy"], clean["wellbeing"], comments, int(bool(same_day)),
                 entered_by, sync_id, now_stored()),
            )
            if same_day:
                # Flag the earlier response as well, so the reviewer sees both sides of the pair.
                self.db.execute(
                    f"UPDATE wellbeing_responses SET possible_duplicate = 1 WHERE id IN "
                    f"({', '.join('?' for _ in same_day)})",
                    [item["id"] for item in same_day],
                )
        return cursor.lastrowid

    # ------------------------------------------------------------------- reading
    def list(self, session, filt: ReportFilter, review_status: str = "", duplicates_only: bool = False,
             limit: int | None = 2000) -> list[dict]:
        self._require(session, Permission.WELLBEING_VIEW)
        scope, params = self._scope_sql(session)
        sql = (
            "SELECT w.*, p.personnel_code, p.unit, entered.username AS entered_by_name, "
            "corrected.username AS corrected_by_name FROM wellbeing_responses w "
            "JOIN personnel p ON p.id = w.personnel_id "
            "LEFT JOIN users entered ON entered.id = w.entered_by "
            f"LEFT JOIN users corrected ON corrected.id = w.corrected_by WHERE 1 = 1{scope}"
        )
        date_part, date_params = date_sql("w.submitted_at", filt)
        sql += date_part
        params += date_params
        if filt.personnel_code:
            sql += " AND p.personnel_code = ?"
            params.append(filt.personnel_code)
        if filt.source:
            sql += " AND w.source = ?"
            params.append(filt.source)
        if review_status:
            sql += " AND w.review_status = ?"
            params.append(review_status)
        if duplicates_only:
            sql += " AND w.possible_duplicate = 1"
        sql += " ORDER BY w.submitted_at DESC"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        results = []
        for row in self.db.query(sql, params):
            data = dict(row)
            data["concern"] = calc.concern_score({key: row[key] for key in calc.QUESTION_KEYS})
            results.append(data)
        return results

    def _row(self, session, response_id: int):
        scope, params = self._scope_sql(session)
        row = self.db.query_one(
            "SELECT w.*, p.personnel_code FROM wellbeing_responses w JOIN personnel p ON p.id = w.personnel_id "
            f"WHERE w.id = ?{scope}", [response_id, *params],
        )
        if row is None:
            raise NotFound("That response was not found in the records you can access.")
        return row

    # ------------------------------------------------------------ review/correct
    def mark_reviewed(self, session, response_ids: list[int]) -> int:
        self._require(session, Permission.WELLBEING_REVIEW)
        rows = [self._row(session, response_id) for response_id in response_ids]
        with self.db.transaction():
            for row in rows:
                self.db.execute(
                    "UPDATE wellbeing_responses SET review_status = 'Reviewed', reviewed_by = ?, reviewed_at = ? "
                    "WHERE id = ?", (session.user_id, now_stored(), row["id"]),
                )
            self.audit.record(session, "RESPONSES_REVIEWED", "wellbeing_response", "",
                              details=f"{len(rows)} response(s)")
        return len(rows)

    def correct_paper(self, session, response_id: int, submitted_date, submitted_time, ratings: dict,
                      comments: str, reason: str) -> None:
        """Correct a data-entry mistake. Online responses stay as the person submitted them."""
        self._require(session, Permission.WELLBEING_CORRECT)
        current = self._row(session, response_id)
        if current["source"] != SOURCE_PAPER:
            raise ValidationError("Only paper entries can be corrected. Online responses stay as submitted.")
        clean_reason = validation.clean_text(reason, "Reason for correction", 200, required=True)
        submitted = validation.combine(submitted_date, submitted_time, "Questionnaire")
        if submitted > datetime.now():
            raise ValidationError("Questionnaire date and time cannot be in the future.")
        clean = clean_ratings(ratings)
        clean_comments = validation.clean_free_text(comments, "Comments")

        clash = self.db.query_one(
            "SELECT id FROM wellbeing_responses WHERE personnel_id = ? AND submitted_at = ? AND id <> ?",
            (current["personnel_id"], validation.to_stored(submitted), response_id),
        )
        if clash:
            raise DuplicateRecord("Another response already exists for this person at that date and time.")

        new_values = {**clean, "comments": clean_comments, "submitted_at": validation.to_stored(submitted)}
        changes = [f"{key}: {current[key]} -> {value}" for key, value in new_values.items() if current[key] != value]
        if not changes:
            raise ValidationError("No changes were made to this record.")
        same_day = self.same_day_responses(current["personnel_id"], submitted.date(), exclude_id=response_id)
        with self.db.transaction():
            self.db.execute(
                "UPDATE wellbeing_responses SET submitted_at = ?, sleep = ?, fatigue = ?, stress = ?, energy = ?, "
                "wellbeing = ?, comments = ?, possible_duplicate = ?, corrected_by = ?, corrected_at = ?, "
                "correction_reason = ? WHERE id = ?",
                (validation.to_stored(submitted), clean["sleep"], clean["fatigue"], clean["stress"], clean["energy"],
                 clean["wellbeing"], clean_comments, int(bool(same_day)), session.user_id, now_stored(),
                 clean_reason, response_id),
            )
            self.audit.record(session, "RESPONSE_CORRECTED", "wellbeing_response", response_id,
                              details=f"{current['personnel_code']}; {clean_reason}; " + "; ".join(changes))

    def delete_paper(self, session, response_id: int, reason: str) -> None:
        self._require(session, Permission.WELLBEING_CORRECT)
        current = self._row(session, response_id)
        if current["source"] != SOURCE_PAPER:
            raise ValidationError("Only paper entries can be deleted. Online responses stay as submitted.")
        clean_reason = validation.clean_text(reason, "Reason for deletion", 200, required=True)
        with self.db.transaction():
            self.db.execute("DELETE FROM wellbeing_responses WHERE id = ?", (response_id,))
            self.audit.record(session, "RESPONSE_DELETED", "wellbeing_response", response_id,
                              details=f"{current['personnel_code']}, {current['submitted_at']}; {clean_reason}")

    # ------------------------------------------------------------------ questions
    def questions(self) -> list[dict]:
        rows = self.db.query("SELECT * FROM questionnaire_questions ORDER BY display_order")
        return [dict(row) for row in rows]

    def update_question(self, session, key: str, text: str, low_label: str, high_label: str) -> None:
        self._require(session, Permission.SETTINGS_MANAGE)
        if key not in calc.QUESTION_KEYS:
            raise ValidationError("Unknown question.")
        clean_text = validation.clean_text(text, "Question wording", 160, required=True)
        low = validation.clean_text(low_label, "Label for rating 1", 40, required=True)
        high = validation.clean_text(high_label, "Label for rating 5", 40, required=True)
        current = self.db.query_one(
            "SELECT question_text, low_label, high_label FROM questionnaire_questions WHERE key = ?", (key,))
        if tuple(current) == (clean_text, low, high):
            return
        with self.db.transaction():
            self.db.execute(
                "UPDATE questionnaire_questions SET question_text = ?, low_label = ?, high_label = ? WHERE key = ?",
                (clean_text, low, high, key),
            )
            self.audit.record(session, "QUESTION_WORDING_CHANGED", "question", key)
