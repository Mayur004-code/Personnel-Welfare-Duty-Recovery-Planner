"""Google Sheets import: parsing, duplicates, offline and missing-credential behaviour.

The Google client library itself is exercised through its own HTTP mock, so the real
request building and error handling run without a Google account or network.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import httplib2
import pytest

from core.errors import SyncFailed, SyncNotConfigured, SyncOffline, ValidationError
from modules import google_sheets as gs
from modules.filters import ReportFilter
from tests.conftest import recent

SPREADSHEET_ID = "1AbCdEfGhIjKlMnOpQrStUvWxYz_0123456789"
HEADER = ["Timestamp", "Personnel ID", "How was your sleep quality?", "How much fatigue are you experiencing?",
          "How would you rate your current stress level?", "How would you rate your energy level?",
          "How is your overall wellbeing today?", "Comments (optional)"]


def row(code="P-1001", when=None, ratings=(4, 2, 2, 4, 4), comments=""):
    stamp = (when or recent(2, 18)).strftime("%Y-%m-%d %H:%M:%S")
    return [stamp, code, *ratings, comments]


class FakeClient:
    def __init__(self, rows=None, error=None):
        self.rows = rows or []
        self.error = error

    def fetch_rows(self, spreadsheet_id, sheet_range):
        if self.error:
            raise self.error
        return self.rows


@pytest.fixture
def configured(services, admin):
    services.settings.update(admin, {"sheets_spreadsheet_id": SPREADSHEET_ID})


# --------------------------------------------------------------------------- parsing
def test_parse_serial_number_timestamp():
    # 46000.5 is noon on 9 December 2025 in the Sheets date system.
    assert gs.parse_timestamp(46000.5) == datetime(2025, 12, 9, 12, 0)


def test_serial_number_rounding_is_stable():
    serial = (datetime(2026, 3, 1, 14, 5, 22) - gs.SERIAL_EPOCH).total_seconds() / 86400
    assert gs.parse_timestamp(serial) == datetime(2026, 3, 1, 14, 5, 22)


@pytest.mark.parametrize("text,order,expected", [
    ("2026-03-04 14:05:22", "DMY", datetime(2026, 3, 4, 14, 5, 22)),
    ("04/03/2026 14:05:22", "DMY", datetime(2026, 3, 4, 14, 5, 22)),
    ("03/04/2026 14:05:22", "MDY", datetime(2026, 3, 4, 14, 5, 22)),
    ("2026/03/04 2:05:22 PM GMT+5:30", "DMY", datetime(2026, 3, 4, 14, 5, 22)),
])
def test_parse_text_timestamps(text, order, expected):
    assert gs.parse_timestamp(text, order) == expected


@pytest.mark.parametrize("bad", ["", None, "yesterday", "32/13/2026 10:00:00", True, 5])
def test_bad_timestamps_rejected(bad):
    with pytest.raises(ValueError):
        gs.parse_timestamp(bad)


@pytest.mark.parametrize("value,expected", [(3, 3), (3.0, 3), ("3", 3), ("3 - Moderate", 3), ("5: Very high", 5),
                                            ("2 Low", 2)])
def test_parse_rating_formats(value, expected):
    assert gs.parse_rating(value) == expected


@pytest.mark.parametrize("value", ["3.5", "35", "6 - Too high", "Moderate", "", None, 0, 6])
def test_parse_rating_rejects_bad_values(value):
    with pytest.raises(ValidationError):
        gs.parse_rating(value)


def test_spreadsheet_id_from_url_or_plain_id():
    url = f"https://docs.google.com/spreadsheets/d/{SPREADSHEET_ID}/edit#gid=0"
    assert gs.extract_spreadsheet_id(url) == SPREADSHEET_ID
    assert gs.extract_spreadsheet_id(SPREADSHEET_ID) == SPREADSHEET_ID
    assert gs.extract_spreadsheet_id("") == ""
    with pytest.raises(ValidationError):
        gs.extract_spreadsheet_id("not an id!")


def test_sheet_tab_name_is_quoted_for_the_api():
    assert gs.quote_sheet_range("Form Responses 1") == "'Form Responses 1'"
    assert gs.quote_sheet_range("O'Brien") == "'O''Brien'"
    assert gs.quote_sheet_range("'Form Responses 1'!1:1") == "'Form Responses 1'!1:1"


# ---------------------------------------------------------------------------- import
def test_import_saves_new_rows_as_google_form_source(services, clerk, person):
    result = services.sheets.import_rows(clerk, [HEADER, row()])
    assert (result.imported, result.duplicates, result.rejected) == (1, 0, 0)
    saved = services.wellbeing.list(clerk, ReportFilter())[0]
    assert saved["source"] == "Google Form" and saved["sleep"] == 4 and saved["sync_id"] is not None


def test_repeat_import_creates_no_duplicates(services, clerk, person):
    rows = [HEADER, row(), row(code="P-1002")]
    services.sheets.import_rows(clerk, rows)
    second = services.sheets.import_rows(clerk, rows)
    assert (second.imported, second.duplicates) == (0, 2)
    assert len(services.wellbeing.list(clerk, ReportFilter())) == 2


def test_duplicate_rows_within_one_sheet_import_once(services, clerk, person):
    result = services.sheets.import_rows(clerk, [HEADER, row(), row()])
    assert (result.imported, result.duplicates) == (1, 1)


def test_online_and_paper_same_day_flagged_as_possible_duplicate(services, clerk, person):
    moment = recent(2, 8)
    services.paper.submit(clerk, person, moment.date().isoformat(), "08:00",
                          {"sleep": 4, "fatigue": 2, "stress": 2, "energy": 4, "wellbeing": 4})
    services.sheets.import_rows(clerk, [HEADER, row(when=recent(2, 18))])
    rows = services.wellbeing.list(clerk, ReportFilter())
    assert {item["source"] for item in rows} == {"Paper", "Google Form"}
    assert all(item["possible_duplicate"] for item in rows)


def test_bad_rows_are_rejected_without_exposing_content(services, clerk, person):
    rows = [
        HEADER,
        row(),                                              # good
        row(code=""),                                       # missing ID
        row(code="P-7777"),                                 # not registered
        row(ratings=(9, 2, 2, 4, 4), when=recent(3, 18)),   # bad rating
        ["garbage", "P-1001", 1, 1, 1, 1, 1, ""],           # bad timestamp
        row(when=datetime.now() + timedelta(days=5)),       # future
        row(comments="at 28.6139, 77.2090", when=recent(4, 18)),  # coordinates
        ["short", "row"],                                   # too few cells
        ["", "", "", "", "", "", "", ""],                   # blank row is skipped, not an error
    ]
    result = services.sheets.import_rows(clerk, rows)
    assert result.imported == 1 and result.rejected == 7 and result.rows_read == 8
    assert sorted(item.row_number for item in result.rejections) == [3, 4, 5, 6, 7, 8, 9]
    text = " ".join(item.reason for item in result.rejections)
    assert "P-7777" not in text and "28.6139" not in text
    assert services.db.scalar("SELECT status FROM sync_history ORDER BY id DESC") == "Partial"


def test_inactive_person_row_rejected(services, admin, clerk, person):
    services.personnel.set_active(admin, person, False)
    result = services.sheets.import_rows(clerk, [HEADER, row()])
    assert result.imported == 0 and result.rejections[0].reason == "Personnel ID is inactive."


def test_missing_columns_give_clear_error_and_failed_history(services, clerk, person):
    with pytest.raises(SyncFailed, match="columns were not found"):
        services.sheets.import_rows(clerk, [["Timestamp", "Personnel ID"], ["x", "y"]])
    assert services.db.scalar("SELECT status FROM sync_history") == "Failed"


def test_header_matching_ignores_case_and_spacing(services, clerk, person):
    header = [f"  {name.upper()} " for name in HEADER]
    assert services.sheets.import_rows(clerk, [header, row()]).imported == 1


def test_empty_sheet_is_not_an_error(services, clerk, person):
    result = services.sheets.import_rows(clerk, [])
    assert result.imported == 0 and result.status == "Success"


def test_sync_records_last_success_time(services, admin, clerk, person, configured):
    assert services.sheets.status(clerk)["last_success"] is None
    services.sheets.sync(clerk, client=FakeClient([HEADER, row()]))
    assert services.sheets.status(clerk)["last_success"] is not None


def test_csv_file_import_uses_same_pipeline(services, clerk, person, tmp_path):
    path = tmp_path / "responses.csv"
    lines = [",".join(HEADER), ",".join(str(cell) for cell in row())]
    path.write_text("\n".join(lines), encoding="utf-8")
    result = services.sheets.import_csv_file(clerk, str(path))
    assert result.imported == 1
    assert services.db.scalar("SELECT origin FROM sync_history") == "CSV file"


def test_shipped_sample_files_behave_as_their_comments_say(services, admin, clerk):
    samples = Path(__file__).resolve().parent.parent / "samples"
    people = services.personnel.import_csv(admin, str(samples / "personnel_sample.csv"))
    assert (people.added, people.skipped, people.errors) == (12, 0, [])
    result = services.sheets.import_csv_file(clerk, str(samples / "sample_google_form_responses.csv"))
    assert result.rows_read == 12
    assert (result.imported, result.duplicates, result.rejected) == (7, 1, 4)
    flagged = services.wellbeing.list(clerk, ReportFilter(), duplicates_only=True)
    assert {row["personnel_code"] for row in flagged} == {"P-1006"}


def test_csv_import_rejects_wrong_file_type(services, clerk, person, tmp_path):
    path = tmp_path / "responses.txt"
    path.write_text("x")
    with pytest.raises(ValidationError):
        services.sheets.import_csv_file(clerk, str(path))


# ------------------------------------------------------- missing credentials / offline
def test_sync_without_spreadsheet_gives_friendly_error(services, clerk, person):
    with pytest.raises(SyncNotConfigured):
        services.sheets.sync(clerk)
    assert services.db.scalar("SELECT status FROM sync_history") == "Failed"


def test_sync_without_credentials_gives_friendly_error(services, clerk, person, configured):
    with pytest.raises(SyncNotConfigured, match="credentials"):
        services.sheets.sync(clerk)


def test_rest_of_application_works_without_credentials(services, clerk, person):
    moment = recent(2, 18)
    services.paper.submit(clerk, person, moment.date().isoformat(), "18:00",
                          {"sleep": 4, "fatigue": 2, "stress": 2, "energy": 4, "wellbeing": 4})
    assert services.analysis.dashboard_totals(clerk)["responses"] == 1
    assert services.sheets.status(clerk)["credentials"] == "Not configured"


@pytest.mark.parametrize("content", ["{not json", json.dumps({"type": "authorized_user"}), json.dumps(["x"])])
def test_invalid_key_file_rejected(tmp_path, content):
    path = tmp_path / "key.json"
    path.write_text(content)
    with pytest.raises(SyncNotConfigured):
        gs.validate_key_file(str(path))


def test_missing_key_file_rejected(tmp_path):
    with pytest.raises(SyncNotConfigured):
        gs.validate_key_file(str(tmp_path / "absent.json"))


def test_key_file_errors_do_not_leak_contents(tmp_path):
    path = tmp_path / "key.json"
    path.write_text(json.dumps({"type": "wrong", "private_key": "SECRET-VALUE"}))
    with pytest.raises(SyncNotConfigured) as error:
        gs.validate_key_file(str(path))
    assert "SECRET-VALUE" not in str(error.value)


def test_environment_variable_takes_priority_for_credentials(services, monkeypatch):
    monkeypatch.setenv("PWP_GOOGLE_CREDENTIALS_FILE", "from-env.json")
    assert services.sheets.credentials_path() == "from-env.json"


def test_offline_failure_recorded_and_application_continues(services, clerk, person, configured):
    client = FakeClient(error=SyncOffline("Google could not be reached."))
    with pytest.raises(SyncOffline):
        services.sheets.sync(clerk, client=client)
    assert services.sheets.status(clerk)["last_status"] == "Failed"
    assert services.db.scalar(
        "SELECT outcome FROM audit_logs WHERE action = 'SHEETS_IMPORT' ORDER BY id DESC") == "FAILURE"
    assert services.personnel.list(clerk)  # Local data is still available.


# ------------------------------------------------- real client library with mocked HTTP
class OfflineHttp:
    """Behaves like httplib2.Http on a computer with no internet."""
    def request(self, *args, **kwargs):
        raise httplib2.ServerNotFoundError("Unable to find the server")


class TimeoutHttp:
    def request(self, *args, **kwargs):
        raise TimeoutError("timed out")


def mock_response(status: int, body: dict):
    from googleapiclient.http import HttpMockSequence
    return HttpMockSequence([({"status": str(status)}, json.dumps(body))])


def test_real_client_reads_values():
    http = mock_response(200, {"values": [HEADER, row()]})
    assert gs.GoogleSheetsClient("unused", http=http).fetch_rows(SPREADSHEET_ID, "Form Responses 1")[0] == HEADER


def test_real_client_requests_unformatted_values_read_only():
    from googleapiclient.http import HttpMockSequence

    class Recording(HttpMockSequence):
        def request(self, uri, *args, **kwargs):
            self.uri = uri
            return super().request(uri, *args, **kwargs)

    http = Recording([({"status": "200"}, json.dumps({"values": []}))])
    assert gs.GoogleSheetsClient("unused", http=http).fetch_rows(SPREADSHEET_ID, "Form Responses 1") == []
    assert "valueRenderOption=UNFORMATTED_VALUE" in http.uri and "dateTimeRenderOption=SERIAL_NUMBER" in http.uri
    assert SPREADSHEET_ID in http.uri
    assert all("readonly" in scope for scope in gs.SCOPES)


@pytest.mark.parametrize("http_class", [OfflineHttp, TimeoutHttp])
def test_real_client_converts_no_internet_to_friendly_error(http_class):
    with pytest.raises(SyncOffline, match="internet"):
        gs.GoogleSheetsClient("unused", http=http_class()).fetch_rows(SPREADSHEET_ID, "Sheet1")


@pytest.mark.parametrize("status,message", [(403, "shared with"), (404, "not found"), (400, "tab name"),
                                            (429, "try again"), (500, "try again")])
def test_real_client_converts_http_errors(status, message):
    http = mock_response(status, {"error": {"message": "backend detail"}})
    with pytest.raises(SyncFailed, match=message) as error:
        gs.GoogleSheetsClient("unused", http=http).fetch_rows(SPREADSHEET_ID, "Sheet1")
    assert "backend detail" not in str(error.value)


def test_test_connection_checks_columns(services, admin, configured):
    message = services.sheets.test_connection(admin, client=FakeClient([HEADER]))
    assert "all expected columns" in message
    with pytest.raises(SyncFailed):
        services.sheets.test_connection(admin, client=FakeClient([["Wrong"]]))


def test_configure_saves_settings_and_rejects_bad_key(services, admin, tmp_path):
    url = f"https://docs.google.com/spreadsheets/d/{SPREADSHEET_ID}/edit"
    services.sheets.configure(admin, url, "Form Responses 1", "", "MDY")
    assert services.settings.get("sheets_spreadsheet_id") == SPREADSHEET_ID
    assert services.settings.get("sheets_date_order") == "MDY"
    with pytest.raises(SyncNotConfigured):
        services.sheets.configure(admin, url, "Form Responses 1", str(tmp_path / "absent.json"), "DMY")
