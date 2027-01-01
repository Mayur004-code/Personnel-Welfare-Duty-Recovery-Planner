"""Pure calculations for duty, rest and wellbeing analysis.

No database or UI here, so each rule is easy to test and to explain.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta

BAND_LOW = "Low reported concern"
BAND_MODERATE = "Moderate reported concern"
BAND_HIGHER = "Higher reported concern"
BAND_NONE = "No responses"

# Questions where a higher rating means less concern. The others work the opposite way.
HIGHER_IS_BETTER = {"sleep": True, "fatigue": False, "stress": False, "energy": True, "wellbeing": True}
QUESTION_KEYS = ("sleep", "fatigue", "stress", "energy", "wellbeing")


@dataclass(frozen=True)
class RestInterval:
    previous_end: datetime
    next_start: datetime
    minutes: int


def duration_minutes(start: datetime, end: datetime) -> int:
    """Whole minutes between start and end. End must be after start."""
    if end <= start:
        raise ValueError("Duty end must be after duty start.")
    return int((end - start).total_seconds() // 60)


def format_minutes(minutes: int | float | None) -> str:
    """Human-readable duration, for example 8h 05m."""
    if minutes is None:
        return "-"
    total = int(round(minutes))
    return f"{total // 60}h {total % 60:02d}m"


def rest_intervals(duties: Iterable[tuple[datetime, datetime]]) -> list[RestInterval]:
    """Rest between each duty's end and the next duty's start, in time order.

    If duties overlap, the interval counts from the latest end seen so far and a
    negative gap is treated as zero rest.
    """
    ordered = sorted(duties, key=lambda duty: duty[0])
    intervals: list[RestInterval] = []
    latest_end: datetime | None = None
    for start, end in ordered:
        if latest_end is not None:
            gap = max(0, int((start - latest_end).total_seconds() // 60))
            intervals.append(RestInterval(latest_end, start, gap))
        latest_end = end if latest_end is None else max(latest_end, end)
    return intervals


def is_long_duty(minutes: int, threshold_hours: float | None) -> bool:
    return threshold_hours is not None and minutes >= threshold_hours * 60


def is_short_rest(minutes: int, threshold_hours: float | None) -> bool:
    return threshold_hours is not None and minutes < threshold_hours * 60


def concern_score(ratings: dict[str, int]) -> float:
    """Average concern from 0 (least) to 4 (most) across the five questions.

    Each 1-5 rating converts to 0-4 points of concern according to the question's
    direction. This only summarises self-reported ratings. It is not a clinical score.
    """
    points = [
        (5 - ratings[key]) if HIGHER_IS_BETTER[key] else (ratings[key] - 1)
        for key in QUESTION_KEYS
    ]
    return sum(points) / len(points)


def concern_band(score: float | None, moderate_from: float, higher_from: float) -> str:
    if score is None:
        return BAND_NONE
    if score >= higher_from:
        return BAND_HIGHER
    if score >= moderate_from:
        return BAND_MODERATE
    return BAND_LOW


def trend_change(values: Sequence[float]) -> float | None:
    """Mean of the later half minus mean of the earlier half. None if under 4 values."""
    if len(values) < 4:
        return None
    middle = len(values) // 2
    earlier, later = values[:middle], values[-middle:]
    return sum(later) / len(later) - sum(earlier) / len(earlier)


def week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def week_label(monday: date) -> str:
    return monday.strftime("%d %b")


def weeks_between(first: date, last: date) -> list[date]:
    """Every week start from first to last, so charts show empty weeks honestly."""
    weeks, current = [], week_start(first)
    while current <= last:
        weeks.append(current)
        current += timedelta(days=7)
    return weeks
