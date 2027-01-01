"""The filter used by lists, analysis, charts and reports."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from core import validation


@dataclass(frozen=True)
class ReportFilter:
    personnel_code: str = ""
    start: date | None = None
    end: date | None = None
    duty_type: str = ""
    source: str = ""

    def period_label(self) -> str:
        if self.start and self.end:
            return f"{self.start.isoformat()} to {self.end.isoformat()}"
        if self.start:
            return f"From {self.start.isoformat()}"
        if self.end:
            return f"Up to {self.end.isoformat()}"
        return "All recorded dates"

    def contains(self, day: date) -> bool:
        return (self.start is None or day >= self.start) and (self.end is None or day <= self.end)

    def as_dict(self) -> dict:
        return {
            "personnel_code": self.personnel_code,
            "start": self.start.isoformat() if self.start else "",
            "end": self.end.isoformat() if self.end else "",
            "duty_type": self.duty_type,
            "source": self.source,
        }


def build_filter(personnel_code: str = "", start: object = None, end: object = None,
                 duty_type: str = "", source: str = "") -> ReportFilter:
    code = validation.personnel_code(personnel_code) if str(personnel_code or "").strip() else ""
    start_day, end_day = validation.date_range(start, end)
    return ReportFilter(code, start_day, end_day, duty_type or "", source or "")


def date_sql(column: str, filt: ReportFilter) -> tuple[str, list]:
    """Date-range conditions on a stored datetime column."""
    sql, params = "", []
    if filt.start:
        sql += f" AND {column} >= ?"
        params.append(f"{filt.start.isoformat()}T00:00:00")
    if filt.end:
        sql += f" AND {column} <= ?"
        params.append(f"{filt.end.isoformat()}T23:59:59")
    return sql, params
