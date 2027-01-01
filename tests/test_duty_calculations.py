"""Duty duration, rest intervals, thresholds and duty entry rules."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from core.errors import NotFound, ValidationError
from modules import calculations as calc
from modules.filters import ReportFilter, build_filter
from tests.conftest import recent


def dt(day, hour, minute=0):
    return datetime(2026, 3, day, hour, minute)


def add(services, clerk, code, start, end, **kwargs):
    return services.duty.add_record(
        clerk, code, start.date().isoformat(), start.strftime("%H:%M"),
        end.date().isoformat(), end.strftime("%H:%M"), kwargs.pop("duty_type", "General Duty"), **kwargs)


# ----------------------------------------------------------------- pure calculations
def test_duration_same_day():
    assert calc.duration_minutes(dt(1, 8), dt(1, 16, 30)) == 510


def test_duration_across_midnight():
    assert calc.duration_minutes(dt(1, 22), dt(2, 6)) == 480


def test_duration_across_month_end():
    assert calc.duration_minutes(datetime(2026, 2, 28, 22), datetime(2026, 3, 1, 4)) == 360


@pytest.mark.parametrize("start,end", [(dt(1, 8), dt(1, 8)), (dt(1, 9), dt(1, 8))])
def test_duration_rejects_end_not_after_start(start, end):
    with pytest.raises(ValueError):
        calc.duration_minutes(start, end)


@pytest.mark.parametrize("minutes,text", [(0, "0h 00m"), (65, "1h 05m"), (480, "8h 00m"), (None, "-")])
def test_format_minutes(minutes, text):
    assert calc.format_minutes(minutes) == text


def test_rest_intervals_are_sorted_and_calculated():
    duties = [(dt(2, 8), dt(2, 16)), (dt(1, 8), dt(1, 16)), (dt(3, 0), dt(3, 8))]
    assert [item.minutes for item in calc.rest_intervals(duties)] == [16 * 60, 8 * 60]


def test_single_duty_has_no_rest_interval():
    assert calc.rest_intervals([(dt(1, 8), dt(1, 16))]) == []


def test_overlapping_duties_count_as_zero_rest():
    duties = [(dt(1, 8), dt(1, 20)), (dt(1, 10), dt(1, 12)), (dt(1, 21), dt(1, 22))]
    assert [item.minutes for item in calc.rest_intervals(duties)] == [0, 60]


def test_threshold_boundaries():
    assert calc.is_long_duty(720, 12) and not calc.is_long_duty(719, 12)
    assert calc.is_short_rest(479, 8) and not calc.is_short_rest(480, 8)


def test_thresholds_not_configured_flag_nothing():
    assert not calc.is_long_duty(10_000, None)
    assert not calc.is_short_rest(0, None)


# ----------------------------------------------------------------- service behaviour
def test_record_list_calculates_duration_and_rest(services, clerk, person, thresholds):
    first = recent(5, 6)
    add(services, clerk, person, first, first + timedelta(hours=13))
    second = first + timedelta(hours=19)  # Six hours of rest.
    add(services, clerk, person, second, second + timedelta(hours=8))
    newest, oldest = services.duty.list_records(clerk, ReportFilter())
    assert oldest["minutes"] == 780 and oldest["is_long"] and oldest["rest_before_minutes"] is None
    assert newest["minutes"] == 480 and not newest["is_long"]
    assert newest["rest_before_minutes"] == 360 and newest["is_short_rest"]


def test_indicators_stay_off_until_thresholds_configured(services, clerk, person):
    first = recent(5, 6)
    add(services, clerk, person, first, first + timedelta(hours=20))
    add(services, clerk, person, first + timedelta(hours=21), first + timedelta(hours=22))
    assert not any(item["is_long"] or item["is_short_rest"] for item in services.duty.list_records(clerk, ReportFilter()))


def test_rest_uses_duty_before_selected_period(services, clerk, person):
    first = recent(10, 8)
    second = recent(5, 8)
    add(services, clerk, person, first, first + timedelta(hours=8))
    add(services, clerk, person, second, second + timedelta(hours=8))
    only_second = services.duty.list_records(clerk, build_filter(start=second.date().isoformat()))
    assert len(only_second) == 1
    assert only_second[0]["rest_before_minutes"] == int((second - first - timedelta(hours=8)).total_seconds() // 60)


def test_duty_type_filter_does_not_change_rest(services, clerk, person):
    first = recent(5, 6)
    add(services, clerk, person, first, first + timedelta(hours=8), duty_type="Training")
    second = first + timedelta(hours=10)
    add(services, clerk, person, second, second + timedelta(hours=8), duty_type="Guard Duty")
    rows = services.duty.list_records(clerk, build_filter(duty_type="Guard Duty"))
    assert len(rows) == 1 and rows[0]["rest_before_minutes"] == 120


def test_end_before_start_rejected(services, clerk, person):
    start = recent(3)
    with pytest.raises(ValidationError, match="after duty start"):
        add(services, clerk, person, start, start - timedelta(hours=1))


def test_overlapping_records_rejected(services, clerk, person):
    start = recent(3)
    add(services, clerk, person, start, start + timedelta(hours=8))
    with pytest.raises(ValidationError, match="overlaps"):
        add(services, clerk, person, start + timedelta(hours=7), start + timedelta(hours=9))


def test_adjacent_duties_allowed(services, clerk, person):
    start = recent(3)
    add(services, clerk, person, start, start + timedelta(hours=8))
    add(services, clerk, person, start + timedelta(hours=8), start + timedelta(hours=9))


def test_actual_record_cannot_be_in_future(services, clerk, person):
    start = datetime.now() + timedelta(days=1)
    with pytest.raises(ValidationError, match="future"):
        add(services, clerk, person, start, start + timedelta(hours=1))


@pytest.mark.parametrize("date_text,time_text", [("2026-13-01", "08:00"), ("not-a-date", "08:00"),
                                                 ("2026-01-01", "25:00"), ("2026-01-01", "8am"), ("", "")])
def test_invalid_dates_and_times_rejected(services, clerk, person, date_text, time_text):
    with pytest.raises(ValidationError):
        services.duty.add_record(clerk, person, date_text, time_text, "2026-01-02", "08:00", "General Duty")


def test_unknown_person_rejected(services, clerk, person):
    start = recent(3)
    with pytest.raises(NotFound):
        add(services, clerk, "P-9999", start, start + timedelta(hours=1))


def test_inactive_person_cannot_receive_new_duty(services, admin, clerk, person):
    services.personnel.set_active(admin, person, False)
    start = recent(3)
    with pytest.raises(NotFound):
        add(services, clerk, person, start, start + timedelta(hours=1))


def test_unlisted_duty_type_and_area_rejected(services, clerk, person):
    start = recent(3)
    with pytest.raises(ValidationError, match="duty type"):
        add(services, clerk, person, start, start + timedelta(hours=1), duty_type="Made Up Duty")
    with pytest.raises(ValidationError, match="approved"):
        add(services, clerk, person, start, start + timedelta(hours=1), duty_area="Grid 44 North Ridge")


def test_coordinates_refused_in_remarks(services, clerk, person):
    start = recent(3)
    with pytest.raises(ValidationError, match="coordinates"):
        add(services, clerk, person, start, start + timedelta(hours=1), remarks="post at 28.6139, 77.2090")


def test_sql_injection_text_is_stored_as_plain_data(services, clerk, person):
    start = recent(3)
    attack = "'); DROP TABLE duty_records; --"
    add(services, clerk, person, start, start + timedelta(hours=1), remarks=attack)
    rows = services.duty.list_records(clerk, ReportFilter())
    assert rows[0]["remarks"] == attack


def test_weekly_and_monthly_summaries(services, clerk, person):
    start = recent(3)
    add(services, clerk, person, start, start + timedelta(hours=8))
    add(services, clerk, person, start + timedelta(hours=12), start + timedelta(hours=16))
    for granularity in ("week", "month"):
        rows = services.duty.period_summary(clerk, ReportFilter(), granularity)
        assert sum(row["total_minutes"] for row in rows) == 720
        assert sum(row["duties"] for row in rows) == 2


def test_schedule_links_to_record_and_compares_planned_with_actual(services, clerk, person):
    start = recent(4)
    end = start + timedelta(hours=8)
    schedule_id = services.duty.add_schedule(
        clerk, person, start.date().isoformat(), "08:00", end.date().isoformat(), "16:00", "General Duty")
    assert [row["id"] for row in services.duty.open_schedules_for(clerk, person)] == [schedule_id]
    record_id = services.duty.add_record(
        clerk, person, start.date().isoformat(), "08:00", end.date().isoformat(), "16:30", "General Duty",
        schedule_id=schedule_id)
    comparison = services.duty.planned_vs_actual(clerk, ReportFilter())[0]
    assert comparison["status"] == "Completed" and comparison["difference_minutes"] == 30
    assert services.duty.open_schedules_for(clerk, person) == []
    services.duty.delete_record(clerk, record_id)
    assert services.duty.list_schedules(clerk, ReportFilter())[0]["status"] == "Planned"


def test_schedules_may_be_in_the_future_and_cannot_overlap(services, clerk, person):
    start = datetime.now() + timedelta(days=3)
    end = start + timedelta(hours=8)
    services.duty.add_schedule(clerk, person, start.date().isoformat(), start.strftime("%H:%M"),
                               end.date().isoformat(), end.strftime("%H:%M"), "General Duty")
    with pytest.raises(ValidationError, match="overlaps"):
        services.duty.add_schedule(clerk, person, start.date().isoformat(), start.strftime("%H:%M"),
                                   end.date().isoformat(), end.strftime("%H:%M"), "General Duty")


def test_correction_and_deletion_are_audited(services, clerk, person):
    start = recent(3)
    record_id = add(services, clerk, person, start, start + timedelta(hours=8))
    services.duty.update_record(clerk, record_id, start.date().isoformat(), "09:00",
                                start.date().isoformat(), "17:00", "Training")
    services.duty.delete_record(clerk, record_id)
    actions = [row[0] for row in services.db.query("SELECT action FROM audit_logs")]
    assert "DUTY_RECORD_CORRECTED" in actions and "DUTY_RECORD_DELETED" in actions
