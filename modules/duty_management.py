"""Planned duty schedules and actual duty records.

A schedule is what was planned. A record is what actually happened and may link
back to its schedule. Durations and rest intervals are always calculated, not stored.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime

from authentication.permissions import Permission
from core import validation
from core.errors import NotFound, ValidationError
from modules import calculations as calc
from modules.base import Service, now_stored
from modules.filters import ReportFilter, date_sql
from modules.settings import SettingsService

SCHEDULE_STATUSES = ("Planned", "Completed", "Cancelled")


class DutyService(Service):
    def __init__(self, db, audit, settings: SettingsService):
        super().__init__(db, audit)
        self.settings = settings

    # ---------------------------------------------------------------- validation
    def _clean_common(self, duty_type, duty_area, remarks) -> tuple[str, str, str]:
        clean_type = validation.clean_text(duty_type, "Duty type", 60, required=True)
        if clean_type not in self.settings.get("duty_types"):
            raise ValidationError("Choose a duty type from the configured list.")
        area = validation.clean_text(duty_area, "Duty area", 60)
        if area and area not in self.settings.get("approved_duty_areas"):
            raise ValidationError("Duty area must be one of the approved general areas.")
        return clean_type, area, validation.clean_free_text(remarks, "Remarks")

    @staticmethod
    def _clean_times(start_date, start_time, end_date, end_time) -> tuple[datetime, datetime]:
        start = validation.combine(start_date, start_time, "Start")
        end = validation.combine(end_date, end_time, "End")
        if end <= start:
            raise ValidationError(
                "Duty end must be after duty start. For an overnight duty, set the end "
                "date to the next day."
            )
        return start, end

    def _check_overlap(self, table: str, personnel_id: int, start: datetime, end: datetime,
                       exclude_id: int | None, label: str) -> None:
        sql = (f"SELECT start_at, end_at FROM {table} WHERE personnel_id = ? "  # table is a constant
               "AND start_at < ? AND end_at > ?")
        params: list = [personnel_id, validation.to_stored(end), validation.to_stored(start)]
        if table == "duty_schedules":
            sql += " AND status <> 'Cancelled'"
        if exclude_id is not None:
            sql += " AND id <> ?"
            params.append(exclude_id)
        clash = self.db.query_one(sql, params)
        if clash:
            raise ValidationError(
                f"This overlaps an existing {label} for this person "
                f"({clash['start_at'][:16].replace('T', ' ')} to {clash['end_at'][:16].replace('T', ' ')})."
            )

    # ----------------------------------------------------------------- schedules
    def add_schedule(self, session, code, start_date, start_time, end_date, end_time,
                     duty_type, duty_area="", remarks="") -> int:
        self._require(session, Permission.DUTY_MANAGE)
        person = self._person_in_scope(session, code, require_active=True)
        clean_type, area, clean_remarks = self._clean_common(duty_type, duty_area, remarks)
        start, end = self._clean_times(start_date, start_time, end_date, end_time)
        self._check_overlap("duty_schedules", person["id"], start, end, None, "schedule")
        now = now_stored()
        with self.db.transaction():
            cursor = self.db.execute(
                "INSERT INTO duty_schedules (personnel_id, duty_type, start_at, end_at, duty_area, remarks, "
                "created_by, updated_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (person["id"], clean_type, validation.to_stored(start), validation.to_stored(end), area,
                 clean_remarks, session.user_id, session.user_id, now, now),
            )
            self.audit.record(session, "SCHEDULE_CREATED", "duty_schedule", cursor.lastrowid,
                              details=person["personnel_code"])
        return cursor.lastrowid

    def _schedule_row(self, session, schedule_id: int):
        scope, params = self._scope_sql(session)
        row = self.db.query_one(
            "SELECT s.*, p.personnel_code FROM duty_schedules s JOIN personnel p ON p.id = s.personnel_id "
            f"WHERE s.id = ?{scope}", [schedule_id, *params],
        )
        if row is None:
            raise NotFound("That schedule was not found in the records you can access.")
        return row

    def update_schedule(self, session, schedule_id, start_date, start_time, end_date, end_time,
                        duty_type, duty_area="", remarks="", status="Planned") -> None:
        self._require(session, Permission.DUTY_MANAGE)
        current = self._schedule_row(session, schedule_id)
        clean_type, area, clean_remarks = self._clean_common(duty_type, duty_area, remarks)
        start, end = self._clean_times(start_date, start_time, end_date, end_time)
        if status not in SCHEDULE_STATUSES:
            raise ValidationError("Choose a valid schedule status.")
        if status != "Cancelled":
            self._check_overlap("duty_schedules", current["personnel_id"], start, end, schedule_id, "schedule")
        with self.db.transaction():
            self.db.execute(
                "UPDATE duty_schedules SET duty_type = ?, start_at = ?, end_at = ?, duty_area = ?, remarks = ?, "
                "status = ?, updated_by = ?, updated_at = ? WHERE id = ?",
                (clean_type, validation.to_stored(start), validation.to_stored(end), area, clean_remarks,
                 status, session.user_id, now_stored(), schedule_id),
            )
            self.audit.record(session, "SCHEDULE_UPDATED", "duty_schedule", schedule_id,
                              details=f"{current['personnel_code']}, status {status}")

    def delete_schedule(self, session, schedule_id) -> None:
        self._require(session, Permission.DUTY_MANAGE)
        current = self._schedule_row(session, schedule_id)
        with self.db.transaction():
            self.db.execute("DELETE FROM duty_schedules WHERE id = ?", (schedule_id,))
            self.audit.record(session, "SCHEDULE_DELETED", "duty_schedule", schedule_id,
                              details=current["personnel_code"])

    def list_schedules(self, session, filt: ReportFilter, status: str = "", limit: int = 2000) -> list[dict]:
        self._require(session, Permission.DUTY_VIEW)
        scope, params = self._scope_sql(session)
        sql = ("SELECT s.*, p.personnel_code, p.unit FROM duty_schedules s "
               f"JOIN personnel p ON p.id = s.personnel_id WHERE 1 = 1{scope}")
        date_part, date_params = date_sql("s.start_at", filt)
        sql += date_part
        params += date_params
        if filt.personnel_code:
            sql += " AND p.personnel_code = ?"
            params.append(filt.personnel_code)
        if filt.duty_type:
            sql += " AND s.duty_type = ?"
            params.append(filt.duty_type)
        if status:
            sql += " AND s.status = ?"
            params.append(status)
        sql += " ORDER BY s.start_at DESC LIMIT ?"
        params.append(limit)
        results = []
        for row in self.db.query(sql, params):
            data = dict(row)
            data["minutes"] = calc.duration_minutes(validation.from_stored(row["start_at"]),
                                                    validation.from_stored(row["end_at"]))
            results.append(data)
        return results

    def open_schedules_for(self, session, code: str) -> list[dict]:
        """Planned schedules with no actual record yet, for linking a new record."""
        self._require(session, Permission.DUTY_VIEW)
        person = self._person_in_scope(session, code)
        rows = self.db.query(
            "SELECT s.* FROM duty_schedules s LEFT JOIN duty_records r ON r.schedule_id = s.id "
            "WHERE s.personnel_id = ? AND s.status = 'Planned' AND r.id IS NULL ORDER BY s.start_at",
            (person["id"],),
        )
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------- records
    def _check_schedule_link(self, schedule_id, personnel_id: int, exclude_record: int | None = None) -> None:
        schedule = self.db.query_one("SELECT personnel_id FROM duty_schedules WHERE id = ?", (schedule_id,))
        if schedule is None or schedule["personnel_id"] != personnel_id:
            raise ValidationError("The linked schedule does not belong to this person.")
        sql = "SELECT id FROM duty_records WHERE schedule_id = ?"
        params: list = [schedule_id]
        if exclude_record is not None:
            sql += " AND id <> ?"
            params.append(exclude_record)
        if self.db.query_one(sql, params):
            raise ValidationError("That schedule already has an actual duty record.")

    @staticmethod
    def _check_not_future(end: datetime) -> None:
        if end > datetime.now():
            raise ValidationError(
                "An actual duty record cannot end in the future. Use Duty Schedules for planned duties."
            )

    def add_record(self, session, code, start_date, start_time, end_date, end_time,
                   duty_type, duty_area="", remarks="", schedule_id=None) -> int:
        self._require(session, Permission.DUTY_MANAGE)
        person = self._person_in_scope(session, code, require_active=True)
        clean_type, area, clean_remarks = self._clean_common(duty_type, duty_area, remarks)
        start, end = self._clean_times(start_date, start_time, end_date, end_time)
        self._check_not_future(end)
        self._check_overlap("duty_records", person["id"], start, end, None, "duty record")
        if schedule_id is not None:
            self._check_schedule_link(schedule_id, person["id"])
        now = now_stored()
        with self.db.transaction():
            cursor = self.db.execute(
                "INSERT INTO duty_records (personnel_id, schedule_id, duty_type, start_at, end_at, duty_area, "
                "remarks, created_by, updated_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (person["id"], schedule_id, clean_type, validation.to_stored(start), validation.to_stored(end),
                 area, clean_remarks, session.user_id, session.user_id, now, now),
            )
            if schedule_id is not None:
                self.db.execute("UPDATE duty_schedules SET status = 'Completed', updated_by = ?, updated_at = ? "
                                "WHERE id = ?", (session.user_id, now, schedule_id))
            self.audit.record(session, "DUTY_RECORD_CREATED", "duty_record", cursor.lastrowid,
                              details=person["personnel_code"])
        return cursor.lastrowid

    def _record_row(self, session, record_id: int):
        scope, params = self._scope_sql(session)
        row = self.db.query_one(
            "SELECT r.*, p.personnel_code FROM duty_records r JOIN personnel p ON p.id = r.personnel_id "
            f"WHERE r.id = ?{scope}", [record_id, *params],
        )
        if row is None:
            raise NotFound("That duty record was not found in the records you can access.")
        return row

    def update_record(self, session, record_id, start_date, start_time, end_date, end_time,
                      duty_type, duty_area="", remarks="") -> None:
        self._require(session, Permission.DUTY_MANAGE)
        current = self._record_row(session, record_id)
        clean_type, area, clean_remarks = self._clean_common(duty_type, duty_area, remarks)
        start, end = self._clean_times(start_date, start_time, end_date, end_time)
        self._check_not_future(end)
        self._check_overlap("duty_records", current["personnel_id"], start, end, record_id, "duty record")
        with self.db.transaction():
            self.db.execute(
                "UPDATE duty_records SET duty_type = ?, start_at = ?, end_at = ?, duty_area = ?, remarks = ?, "
                "updated_by = ?, updated_at = ? WHERE id = ?",
                (clean_type, validation.to_stored(start), validation.to_stored(end), area, clean_remarks,
                 session.user_id, now_stored(), record_id),
            )
            self.audit.record(
                session, "DUTY_RECORD_CORRECTED", "duty_record", record_id,
                details=f"{current['personnel_code']}: {current['start_at'][:16]} to {current['end_at'][:16]} "
                        f"became {validation.to_stored(start)[:16]} to {validation.to_stored(end)[:16]}",
            )

    def delete_record(self, session, record_id) -> None:
        self._require(session, Permission.DUTY_MANAGE)
        current = self._record_row(session, record_id)
        with self.db.transaction():
            self.db.execute("DELETE FROM duty_records WHERE id = ?", (record_id,))
            if current["schedule_id"] is not None:
                self.db.execute("UPDATE duty_schedules SET status = 'Planned', updated_by = ?, updated_at = ? "
                                "WHERE id = ?", (session.user_id, now_stored(), current["schedule_id"]))
            self.audit.record(session, "DUTY_RECORD_DELETED", "duty_record", record_id,
                              details=current["personnel_code"])

    def _scoped_records(self, session, filt: ReportFilter) -> list[dict]:
        """Duty history for accessible people, oldest first.

        Rest calculations need the duty before the selected period, so the date
        and duty type filters are applied by callers after rest is worked out.
        """
        scope, params = self._scope_sql(session)
        sql = ("SELECT r.*, p.personnel_code, p.unit FROM duty_records r "
               f"JOIN personnel p ON p.id = r.personnel_id WHERE 1 = 1{scope}")
        if filt.personnel_code:
            sql += " AND p.personnel_code = ?"
            params.append(filt.personnel_code)
        if filt.end:
            sql += " AND r.start_at <= ?"
            params.append(f"{filt.end.isoformat()}T23:59:59")
        sql += " ORDER BY p.personnel_code, r.start_at"
        return [dict(row) for row in self.db.query(sql, params)]

    def list_records(self, session, filt: ReportFilter, limit: int | None = 2000) -> list[dict]:
        """Actual duties, newest first, with calculated duration, rest and indicators."""
        self._require(session, Permission.DUTY_VIEW)
        long_hours = self.settings.get("long_duty_threshold_hours")
        rest_hours = self.settings.get("min_rest_threshold_hours")
        results: list[dict] = []
        previous_end: dict[int, datetime] = {}
        for record in self._scoped_records(session, filt):
            start = validation.from_stored(record["start_at"])
            end = validation.from_stored(record["end_at"])
            minutes = calc.duration_minutes(start, end)
            person = record["personnel_id"]
            rest = None
            if person in previous_end:
                rest = max(0, int((start - previous_end[person]).total_seconds() // 60))
            previous_end[person] = max(end, previous_end.get(person, end))
            if not filt.contains(start.date()):
                continue
            if filt.duty_type and record["duty_type"] != filt.duty_type:
                continue
            record.update(
                minutes=minutes,
                rest_before_minutes=rest,
                is_long=calc.is_long_duty(minutes, long_hours),
                is_short_rest=rest is not None and calc.is_short_rest(rest, rest_hours),
            )
            results.append(record)
        results.sort(key=lambda item: item["start_at"], reverse=True)
        return results if limit is None else results[:limit]

    def period_summary(self, session, filt: ReportFilter, granularity: str = "week") -> list[dict]:
        """Weekly or monthly totals. A duty counts in the period in which it started."""
        records = self.list_records(session, filt, limit=None)
        groups: dict[str, list[dict]] = defaultdict(list)
        for record in records:
            day = validation.from_stored(record["start_at"]).date()
            if granularity == "month":
                key = day.strftime("%Y-%m")
            else:
                year, week, _ = day.isocalendar()
                key = f"{year}-W{week:02d}"
            groups[key].append(record)
        summary = []
        for key in sorted(groups, reverse=True):
            items = groups[key]
            total = sum(item["minutes"] for item in items)
            summary.append({
                "period": key,
                "duties": len(items),
                "personnel": len({item["personnel_id"] for item in items}),
                "total_minutes": total,
                "average_minutes": total / len(items),
                "long_duties": sum(item["is_long"] for item in items),
                "short_rests": sum(item["is_short_rest"] for item in items),
            })
        return summary

    def planned_vs_actual(self, session, filt: ReportFilter) -> list[dict]:
        """Each planned duty beside what was actually recorded for it."""
        schedules = self.list_schedules(session, filt, limit=5000)
        results = []
        for schedule in schedules:
            record = self.db.query_one(
                "SELECT start_at, end_at FROM duty_records WHERE schedule_id = ?", (schedule["id"],)
            )
            actual = None
            if record:
                actual = calc.duration_minutes(validation.from_stored(record["start_at"]),
                                               validation.from_stored(record["end_at"]))
            results.append({
                **schedule,
                "planned_minutes": schedule["minutes"],
                "actual_minutes": actual,
                "difference_minutes": None if actual is None else actual - schedule["minutes"],
            })
        return results
