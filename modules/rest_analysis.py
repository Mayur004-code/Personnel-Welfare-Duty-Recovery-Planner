"""Combines duty, rest and questionnaire data into neutral summaries.

Everything here describes recorded patterns and self-reported ratings. Nothing is
a medical finding, and nothing here decides employment, discipline or duty allocation.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date

from authentication.permissions import Permission
from core import validation
from modules import calculations as calc
from modules.base import Service
from modules.duty_management import DutyService
from modules.filters import ReportFilter
from modules.settings import SettingsService
from modules.wellbeing import SOURCE_GOOGLE, SOURCE_PAPER, WellbeingService

DISCLAIMER = (
    "Summaries reflect recorded duty times and self-reported ratings only. They are not a "
    "medical assessment or diagnosis and must not by themselves determine employment, "
    "disciplinary action or duty allocation."
)
TREND_MARGIN = 0.5  # Change in mean rating (1-5 scale) before a trend is described.


class AnalysisService(Service):
    def __init__(self, db, audit, settings: SettingsService, duty: DutyService, wellbeing: WellbeingService):
        super().__init__(db, audit)
        self.settings = settings
        self.duty = duty
        self.wellbeing = wellbeing

    def thresholds(self) -> dict:
        return self.settings.get_many(("long_duty_threshold_hours", "min_rest_threshold_hours"))

    def rest_rows(self, session, filt: ReportFilter) -> list[dict]:
        """One row per rest interval that ends in the selected period, newest first."""
        self._require(session, Permission.ANALYSIS_VIEW)
        rows = []
        for record in self.duty.list_records(session, filt, limit=None):
            if record["rest_before_minutes"] is None:
                continue
            rows.append({
                "personnel_code": record["personnel_code"],
                "unit": record["unit"],
                "next_start": record["start_at"],
                "next_duty_type": record["duty_type"],
                "rest_minutes": record["rest_before_minutes"],
                "is_short_rest": record["is_short_rest"],
            })
        return rows

    def personnel_summary(self, session, filt: ReportFilter) -> list[dict]:
        """Per-person duty, rest and wellbeing summary with neutral indicator text."""
        self._require(session, Permission.ANALYSIS_VIEW)
        settings = self.settings.get_many((
            "repeat_indicator_count", "high_fatigue_rating", "concern_moderate_from", "concern_higher_from",
        ))
        repeat = settings["repeat_indicator_count"]
        duty_by_person: dict[str, list[dict]] = defaultdict(list)
        for record in self.duty.list_records(session, filt, limit=None):
            duty_by_person[record["personnel_code"]].append(record)
        responses_by_person: dict[str, list[dict]] = defaultdict(list)
        for response in self.wellbeing.list(session, filt, limit=None):
            responses_by_person[response["personnel_code"]].append(response)
        units = {item["personnel_code"]: item["unit"] for items in
                 (*duty_by_person.values(), *responses_by_person.values()) for item in items}

        summary = []
        for code in sorted(set(duty_by_person) | set(responses_by_person)):
            duties = duty_by_person.get(code, [])
            responses = sorted(responses_by_person.get(code, []), key=lambda item: item["submitted_at"])
            rests = [item["rest_before_minutes"] for item in duties if item["rest_before_minutes"] is not None]
            long_count = sum(item["is_long"] for item in duties)
            short_count = sum(item["is_short_rest"] for item in duties)
            high_fatigue = sum(item["fatigue"] >= settings["high_fatigue_rating"] for item in responses)
            average = sum(item["concern"] for item in responses) / len(responses) if responses else None
            sleep_change = calc.trend_change([item["sleep"] for item in responses])
            stress_change = calc.trend_change([item["stress"] for item in responses])

            indicators = []
            if long_count >= repeat:
                indicators.append("Repeated long duty periods")
            if short_count >= repeat:
                indicators.append("Repeated short rest intervals")
            if high_fatigue >= repeat:
                indicators.append("Repeated fatigue indicators")
            if sleep_change is not None and sleep_change <= -TREND_MARGIN:
                indicators.append("Reported sleep quality lower over period")
            if stress_change is not None and stress_change >= TREND_MARGIN:
                indicators.append("Reported stress higher over period")

            summary.append({
                "personnel_code": code,
                "unit": units.get(code, ""),
                "duties": len(duties),
                "total_minutes": sum(item["minutes"] for item in duties),
                "long_duties": long_count,
                "average_rest_minutes": sum(rests) / len(rests) if rests else None,
                "shortest_rest_minutes": min(rests) if rests else None,
                "short_rests": short_count,
                "responses": len(responses),
                "high_fatigue": high_fatigue,
                "average_concern": average,
                "band": calc.concern_band(average, settings["concern_moderate_from"],
                                          settings["concern_higher_from"]),
                "indicators": indicators,
            })
        return summary

    def weekly_duty_hours(self, session, filt: ReportFilter, max_weeks: int = 12) -> list[dict]:
        self._require(session, Permission.ANALYSIS_VIEW)
        totals: dict[date, int] = defaultdict(int)
        for record in self.duty.list_records(session, filt, limit=None):
            totals[calc.week_start(validation.from_stored(record["start_at"]).date())] += record["minutes"]
        return [{"week": week, "label": calc.week_label(week), "hours": totals.get(week, 0) / 60}
                for week in self._week_axis(totals, max_weeks)]

    def weekly_ratings(self, session, filt: ReportFilter, max_weeks: int = 12) -> list[dict]:
        """Mean of each rating per week. Weeks with no responses stay None, not zero."""
        self._require(session, Permission.ANALYSIS_VIEW)
        buckets: dict[date, list[dict]] = defaultdict(list)
        for response in self.wellbeing.list(session, filt, limit=None):
            buckets[calc.week_start(validation.from_stored(response["submitted_at"]).date())].append(response)
        rows = []
        for week in self._week_axis(buckets, max_weeks):
            items = buckets.get(week, [])
            row = {"week": week, "label": calc.week_label(week), "count": len(items)}
            for key in calc.QUESTION_KEYS:
                row[key] = sum(item[key] for item in items) / len(items) if items else None
            rows.append(row)
        return rows

    def weekly_sources(self, session, filt: ReportFilter, max_weeks: int = 12) -> list[dict]:
        self._require(session, Permission.ANALYSIS_VIEW)
        buckets: dict[date, dict[str, int]] = defaultdict(lambda: {SOURCE_GOOGLE: 0, SOURCE_PAPER: 0})
        for response in self.wellbeing.list(session, filt, limit=None):
            week = calc.week_start(validation.from_stored(response["submitted_at"]).date())
            buckets[week][response["source"]] += 1
        rows = []
        for week in self._week_axis(buckets, max_weeks):
            counts = buckets.get(week, {SOURCE_GOOGLE: 0, SOURCE_PAPER: 0})
            rows.append({"week": week, "label": calc.week_label(week),
                         "online": counts[SOURCE_GOOGLE], "paper": counts[SOURCE_PAPER]})
        return rows

    @staticmethod
    def _week_axis(data, max_weeks: int) -> list[date]:
        if not data:
            return []
        weeks = calc.weeks_between(min(data), max(data))
        return weeks[-max_weeks:]

    def dashboard_totals(self, session) -> dict:
        self._require(session, Permission.DASHBOARD_VIEW)
        scope, params = self._scope_sql(session)
        personnel = self.db.scalar(f"SELECT COUNT(*) FROM personnel p WHERE p.is_active = 1{scope}", params)
        source_rows = self.db.query(
            "SELECT w.source, COUNT(*) AS total FROM wellbeing_responses w "
            f"JOIN personnel p ON p.id = w.personnel_id WHERE 1 = 1{scope} GROUP BY w.source", params)
        sources = {row["source"]: row["total"] for row in source_rows}
        records = self.duty.list_records(session, ReportFilter(), limit=None)
        minutes = [item["minutes"] for item in records]
        rests = [item["rest_before_minutes"] for item in records if item["rest_before_minutes"] is not None]
        return {
            "personnel": personnel,
            "duty_records": len(records),
            "responses": sum(sources.values()),
            "online": sources.get(SOURCE_GOOGLE, 0),
            "paper": sources.get(SOURCE_PAPER, 0),
            "average_duty_minutes": sum(minutes) / len(minutes) if minutes else None,
            "average_rest_minutes": sum(rests) / len(rests) if rests else None,
            "shortest_rest_minutes": min(rests) if rests else None,
            "short_rests": sum(item["is_short_rest"] for item in records),
            "long_duties": sum(item["is_long"] for item in records),
            "rest_values": rests,
        }
