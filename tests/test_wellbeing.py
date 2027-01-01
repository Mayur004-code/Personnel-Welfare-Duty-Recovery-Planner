"""Paper entry, duplicate detection, corrections and neutral analysis."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from core.errors import DuplicateRecord, NotFound, PossibleDuplicate, ValidationError
from modules import calculations as calc
from modules.filters import ReportFilter, build_filter
from modules.rest_analysis import DISCLAIMER
from tests.conftest import RATINGS, recent


def submit(services, clerk, code="P-1001", when=None, ratings=None, comments="", confirm=False):
    moment = when or recent(2, 18)
    return services.paper.submit(clerk, code, moment.date().isoformat(), moment.strftime("%H:%M"),
                                 ratings or RATINGS, comments, confirm_same_day=confirm)


def test_paper_entry_saved_with_source_and_author(services, clerk, person):
    submit(services, clerk)
    row = services.wellbeing.list(clerk, ReportFilter())[0]
    assert row["source"] == "Paper" and row["entered_by_name"] == "clerk1"
    assert row["review_status"] == "Pending"


@pytest.mark.parametrize("bad", [0, 6, -1, 2.5, "x", "", None, True])
def test_invalid_rating_rejected(services, clerk, person, bad):
    with pytest.raises(ValidationError):
        submit(services, clerk, ratings={**RATINGS, "fatigue": bad})


def test_missing_rating_rejected(services, clerk, person):
    incomplete = {key: value for key, value in RATINGS.items() if key != "energy"}
    with pytest.raises(ValidationError):
        submit(services, clerk, ratings=incomplete)


def test_unknown_person_rejected(services, clerk, person):
    with pytest.raises(NotFound):
        submit(services, clerk, code="P-9999")


def test_future_date_rejected(services, clerk, person):
    with pytest.raises(ValidationError, match="future"):
        submit(services, clerk, when=datetime.now() + timedelta(days=2))


def test_exact_duplicate_blocked_even_when_confirmed(services, clerk, person):
    submit(services, clerk)
    with pytest.raises(DuplicateRecord):
        submit(services, clerk, confirm=True)
    assert len(services.wellbeing.list(clerk, ReportFilter())) == 1


def test_same_day_entry_needs_confirmation_and_flags_both(services, clerk, person):
    first = recent(2, 8)
    second = recent(2, 19)
    submit(services, clerk, when=first)
    with pytest.raises(PossibleDuplicate):
        submit(services, clerk, when=second)
    submit(services, clerk, when=second, confirm=True)
    rows = services.wellbeing.list(clerk, ReportFilter())
    assert len(rows) == 2 and all(row["possible_duplicate"] for row in rows)


def test_correction_records_who_why_and_what(services, clerk, person):
    response_id = submit(services, clerk)
    moment = recent(2, 18)
    services.wellbeing.correct_paper(clerk, response_id, moment.date().isoformat(), "18:00",
                                     {**RATINGS, "fatigue": 5}, "", "Typed the wrong digit")
    row = services.wellbeing.list(clerk, ReportFilter())[0]
    assert row["fatigue"] == 5 and row["corrected_by_name"] == "clerk1"
    assert row["correction_reason"] == "Typed the wrong digit"
    details = services.db.scalar("SELECT details FROM audit_logs WHERE action = 'RESPONSE_CORRECTED'")
    assert "fatigue: 2 -> 5" in details


def test_correction_requires_a_reason_and_a_change(services, clerk, person):
    response_id = submit(services, clerk)
    moment = recent(2, 18)
    with pytest.raises(ValidationError, match="Reason"):
        services.wellbeing.correct_paper(clerk, response_id, moment.date().isoformat(), "18:00",
                                         {**RATINGS, "fatigue": 5}, "", "")
    with pytest.raises(ValidationError, match="No changes"):
        services.wellbeing.correct_paper(clerk, response_id, moment.date().isoformat(), "18:00", RATINGS, "", "Why")


def test_online_responses_cannot_be_corrected_or_deleted(services, clerk, person):
    person_id = services.db.scalar("SELECT id FROM personnel WHERE personnel_code = ?", (person,))
    moment = recent(2, 18)
    response_id = services.wellbeing.save_response(person_id, moment, "Google Form", RATINGS, "", clerk.user_id)
    with pytest.raises(ValidationError, match="Online"):
        services.wellbeing.correct_paper(clerk, response_id, moment.date().isoformat(), "18:00",
                                         {**RATINGS, "fatigue": 5}, "", "Reason")
    with pytest.raises(ValidationError, match="Online"):
        services.wellbeing.delete_paper(clerk, response_id, "Reason")


def test_mark_reviewed(services, clerk, person):
    response_id = submit(services, clerk)
    services.wellbeing.mark_reviewed(clerk, [response_id])
    assert services.wellbeing.list(clerk, ReportFilter(), review_status="Reviewed")[0]["id"] == response_id
    assert services.wellbeing.list(clerk, ReportFilter(), review_status="Pending") == []


def test_filters_by_person_source_and_date(services, clerk, person):
    submit(services, clerk, when=recent(2, 18))
    submit(services, clerk, code="P-1002", when=recent(9, 18))
    assert len(services.wellbeing.list(clerk, build_filter(personnel_code="P-1002"))) == 1
    assert services.wellbeing.list(clerk, build_filter(source="Google Form")) == []
    window = build_filter(start=recent(3).date().isoformat())
    assert [row["personnel_code"] for row in services.wellbeing.list(clerk, window)] == ["P-1001"]


def test_question_wording_is_configurable_but_only_by_admin(services, admin, clerk):
    services.wellbeing.update_question(admin, "sleep", "How well did you sleep?", "Badly", "Well")
    assert services.wellbeing.questions()[0]["question_text"] == "How well did you sleep?"
    count = "SELECT COUNT(*) FROM audit_logs WHERE action = 'QUESTION_WORDING_CHANGED'"
    assert services.db.scalar(count) == 1
    services.wellbeing.update_question(admin, "sleep", "How well did you sleep?", "Badly", "Well")
    assert services.db.scalar(count) == 1  # Saving unchanged wording is not an audit event.


# -------------------------------------------------------------------------- analysis
def test_concern_score_handles_question_direction():
    best = {"sleep": 5, "fatigue": 1, "stress": 1, "energy": 5, "wellbeing": 5}
    worst = {"sleep": 1, "fatigue": 5, "stress": 5, "energy": 1, "wellbeing": 1}
    assert calc.concern_score(best) == 0
    assert calc.concern_score(worst) == 4


@pytest.mark.parametrize("score,band", [
    (None, calc.BAND_NONE), (0, calc.BAND_LOW), (1.49, calc.BAND_LOW), (1.5, calc.BAND_MODERATE),
    (2.49, calc.BAND_MODERATE), (2.5, calc.BAND_HIGHER), (4, calc.BAND_HIGHER),
])
def test_concern_bands(score, band):
    assert calc.concern_band(score, 1.5, 2.5) == band


def test_trend_change_needs_enough_data():
    assert calc.trend_change([1, 2, 3]) is None
    assert calc.trend_change([4, 4, 2, 2]) == -2


def test_repeated_fatigue_indicator_and_trends(services, clerk, person):
    tired = {"sleep": 2, "fatigue": 5, "stress": 4, "energy": 2, "wellbeing": 2}
    for days in (9, 8, 7):
        submit(services, clerk, when=recent(days, 18), ratings=tired)
    summary = services.analysis.personnel_summary(clerk, ReportFilter())[0]
    assert summary["high_fatigue"] == 3
    assert "Repeated fatigue indicators" in summary["indicators"]
    assert summary["band"] == calc.BAND_HIGHER


def test_sleep_decline_indicator(services, clerk, person):
    good, poor = {**RATINGS, "sleep": 5}, {**RATINGS, "sleep": 2}
    for days, ratings in ((9, good), (8, good), (7, poor), (6, poor)):
        submit(services, clerk, when=recent(days, 18), ratings=ratings)
    summary = services.analysis.personnel_summary(clerk, ReportFilter())[0]
    assert "Reported sleep quality lower over period" in summary["indicators"]


def test_analysis_language_stays_neutral(services, clerk, person):
    worst = {"sleep": 1, "fatigue": 5, "stress": 5, "energy": 1, "wellbeing": 1}
    for days in (9, 8, 7, 6):
        submit(services, clerk, when=recent(days, 18), ratings=worst)
    summary = services.analysis.personnel_summary(clerk, ReportFilter())[0]
    text = " ".join([summary["band"], *summary["indicators"]]).lower()
    for banned in ("unfit", "diagnos", "disorder", "depress", "medically", "mental"):
        assert banned not in text
    assert "medical" in DISCLAIMER


def test_weekly_trends_leave_empty_weeks_blank_not_zero(services, clerk, person):
    submit(services, clerk, when=recent(30, 18))
    submit(services, clerk, when=recent(2, 18))
    rows = services.analysis.weekly_ratings(clerk, ReportFilter())
    assert rows[0]["fatigue"] is not None and rows[-1]["fatigue"] is not None
    assert any(row["fatigue"] is None for row in rows[1:-1])
