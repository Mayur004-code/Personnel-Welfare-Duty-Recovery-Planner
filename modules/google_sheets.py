"""Google Sheets synchronization for online questionnaire responses.

Network work is separated from database work: ``SyncJob.fetch`` touches no database
and can run on a background thread, and ``import_rows`` runs on the main thread.
The Google libraries load only when needed, so the rest of the application runs
without credentials or internet access.
"""
from __future__ import annotations

import csv
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from authentication.permissions import Permission
from core import config, validation
from core.errors import (
    AppError, DuplicateRecord, SyncFailed, SyncNotConfigured, SyncOffline, ValidationError,
)
from modules.base import Service, now_stored
from modules.settings import SettingsService
from modules.wellbeing import SOURCE_GOOGLE, WellbeingService

log = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/spreadsheets.readonly"]
REQUEST_TIMEOUT_SECONDS = 20
MAX_ROWS = 100_000
MAX_CSV_BYTES = 20 * 1024 * 1024
MAX_KEY_FILE_BYTES = 64 * 1024
SERIAL_EPOCH = datetime(1899, 12, 30)  # Day zero of Google Sheets date serial numbers.
MAX_SHOWN_REJECTIONS = 200

_COLUMN_KEYS = ("timestamp", "personnel", "sleep", "fatigue", "stress", "energy", "wellbeing")
_RATING_KEYS = ("sleep", "fatigue", "stress", "energy", "wellbeing")
_RATING_TEXT_RE = re.compile(r"^\s*([1-5])\s*(?:$|[-:)]|\s\D)")
_SPREADSHEET_URL_RE = re.compile(r"/spreadsheets/d/([a-zA-Z0-9_-]+)")
_SPREADSHEET_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{20,}$")


@dataclass
class ParsedRow:
    row_number: int
    personnel_code: str
    submitted_at: datetime
    ratings: dict[str, int]
    comments: str


@dataclass
class Rejection:
    row_number: int
    reason: str


@dataclass
class ParseResult:
    rows: list[ParsedRow] = field(default_factory=list)
    rejections: list[Rejection] = field(default_factory=list)
    rows_read: int = 0


@dataclass
class SyncResult:
    rows_read: int = 0
    imported: int = 0
    duplicates: int = 0
    rejected: int = 0
    rejections: list[Rejection] = field(default_factory=list)

    @property
    def status(self) -> str:
        return "Partial" if self.rejected else "Success"

    def summary(self) -> str:
        return (f"{self.imported} new response(s) imported, {self.duplicates} already present, "
                f"{self.rejected} rejected, out of {self.rows_read} row(s) read.")


# ------------------------------------------------------------------------- parsing
def _norm(header: object) -> str:
    return " ".join(str(header or "").split()).casefold()


def parse_timestamp(value: object, date_order: str = "DMY") -> datetime:
    """Accept a Sheets serial number, ISO text, or common Google Forms text formats."""
    if isinstance(value, bool):
        raise ValueError("not a date")
    if isinstance(value, (int, float)):
        if not 30_000 < value < 80_000:
            raise ValueError("not a date")
        return _round_seconds(SERIAL_EPOCH + timedelta(days=float(value)))
    text = str(value or "").strip()
    if not text:
        raise ValueError("missing")
    # Google Forms exports may append a zone such as "GMT+5:30"; the wall-clock time is kept.
    text = re.sub(r"\s+GMT[+-]?\d*(:\d+)?$", "", text)
    day_first = ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%Y %I:%M:%S %p")
    month_first = ("%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%m/%d/%Y %I:%M:%S %p")
    order = day_first if date_order == "DMY" else month_first
    for pattern in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M",
                    "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %I:%M:%S %p", *order):
        try:
            return datetime.strptime(text, pattern)
        except ValueError:
            continue
    raise ValueError("unrecognised date")


def _round_seconds(moment: datetime) -> datetime:
    """Serial numbers are floating point; round so the same cell always gives the same time."""
    rounded = moment + timedelta(milliseconds=500)
    return rounded.replace(microsecond=0)


def parse_rating(value: object) -> int:
    """Accept 3, 3.0, "3" or a labelled choice such as "3 - Moderate"."""
    if isinstance(value, str):
        match = _RATING_TEXT_RE.match(value)
        if match:
            return int(match.group(1))
    return validation.rating(value, "Rating")


def _code_text(value: object) -> str:
    """Numeric-looking IDs come back as numbers when reading unformatted values."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value if value is not None else "")


def parse_sheet_rows(rows: list[list], columns: dict[str, str], date_order: str = "DMY",
                     now: datetime | None = None) -> ParseResult:
    """Validate raw sheet rows. Rejection reasons name the row, never its contents."""
    result = ParseResult()
    if not rows:
        return result
    if len(rows) - 1 > MAX_ROWS:
        raise SyncFailed(f"The sheet has more than {MAX_ROWS} rows, which is more than can be imported.")
    header_index: dict[str, int] = {}
    for index, name in enumerate(rows[0]):
        header_index.setdefault(_norm(name), index)
    positions: dict[str, int] = {}
    missing = []
    for key in _COLUMN_KEYS:
        position = header_index.get(_norm(columns.get(key, "")))
        if position is None:
            missing.append(columns.get(key, key))
        else:
            positions[key] = position
    if missing:
        raise SyncFailed("These expected columns were not found in the sheet: " + "; ".join(missing)
                         + ". An Administrator can update the column names in the Google Sheets screen.")
    comments_position = header_index.get(_norm(columns.get("comments", ""))) if columns.get("comments") else None
    latest_allowed = (now or datetime.now()) + timedelta(days=1)

    for offset, row in enumerate(rows[1:], start=2):
        if not any(str(cell).strip() for cell in row):
            continue
        result.rows_read += 1

        def cell(position: int):
            return row[position] if position < len(row) else ""

        try:
            code = validation.personnel_code(_code_text(cell(positions["personnel"])))
        except ValidationError:
            result.rejections.append(Rejection(offset, "Personnel ID is missing or invalid."))
            continue
        try:
            submitted = parse_timestamp(cell(positions["timestamp"]), date_order)
        except ValueError:
            result.rejections.append(Rejection(offset, "Timestamp is missing or not a recognised date."))
            continue
        if submitted > latest_allowed:
            result.rejections.append(Rejection(offset, "Timestamp is in the future."))
            continue
        try:
            ratings = {key: parse_rating(cell(positions[key])) for key in _RATING_KEYS}
        except ValidationError:
            result.rejections.append(Rejection(offset, "One or more ratings are missing or not from 1 to 5."))
            continue
        try:
            comments = validation.clean_free_text(
                cell(comments_position) if comments_position is not None else "", "Comments")
        except ValidationError:
            result.rejections.append(Rejection(offset, "Comments are too long or contain disallowed content."))
            continue
        result.rows.append(ParsedRow(offset, code, submitted, ratings, comments))
    return result


def extract_spreadsheet_id(text: str) -> str:
    """Accept either the spreadsheet ID or its full browser URL."""
    value = (text or "").strip()
    if not value:
        return ""
    match = _SPREADSHEET_URL_RE.search(value)
    if match:
        value = match.group(1)
    if not _SPREADSHEET_ID_RE.match(value):
        raise ValidationError("That does not look like a Google Sheets ID or link.")
    return value


def validate_key_file(path: str) -> None:
    """Check a service-account key file's shape. Its contents are never logged or shown."""
    source = Path(path)
    if not source.is_file():
        raise SyncNotConfigured("The Google service account key file could not be found.")
    if source.stat().st_size > MAX_KEY_FILE_BYTES:
        raise SyncNotConfigured("The selected key file is not a valid service account key.")
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise SyncNotConfigured("The selected key file is not a valid service account key.") from None
    required = {"type", "client_email", "private_key", "token_uri"}
    if not isinstance(data, dict) or data.get("type") != "service_account" or not required <= set(data):
        raise SyncNotConfigured("The selected key file is not a valid service account key.")


def quote_sheet_range(sheet: str) -> str:
    """Quote a tab name for A1 notation. A range that already has "!" is passed through."""
    text = sheet.strip()
    if "!" in text or text.startswith("'"):
        return text
    return "'" + text.replace("'", "''") + "'"


# ---------------------------------------------------------------------- Google call
class GoogleSheetsClient:
    """Thin wrapper around the Sheets API that converts failures to friendly errors."""

    def __init__(self, credentials_path: str, http=None):
        self.credentials_path = credentials_path
        self._http = http  # Tests pass a fake transport here.

    def _service(self):
        try:
            from googleapiclient.discovery import build
        except ImportError:
            raise SyncNotConfigured(
                "The Google client libraries are not installed. Run: pip install -r requirements.txt"
            ) from None
        if self._http is not None:
            return build("sheets", "v4", http=self._http, cache_discovery=False)
        try:
            import google_auth_httplib2
            import httplib2
            from google.oauth2 import service_account
        except ImportError:
            raise SyncNotConfigured(
                "The Google client libraries are not installed. Run: pip install -r requirements.txt"
            ) from None
        try:
            credentials = service_account.Credentials.from_service_account_file(
                self.credentials_path, scopes=SCOPES)
        except (OSError, ValueError):
            raise SyncNotConfigured("The Google service account key file could not be loaded.") from None
        authorized = google_auth_httplib2.AuthorizedHttp(
            credentials, http=httplib2.Http(timeout=REQUEST_TIMEOUT_SECONDS))
        return build("sheets", "v4", http=authorized, cache_discovery=False)

    def fetch_rows(self, spreadsheet_id: str, sheet_range: str) -> list[list]:
        try:
            import httplib2
            from google.auth import exceptions as auth_exceptions
            from googleapiclient.errors import HttpError
        except ImportError:
            raise SyncNotConfigured(
                "The Google client libraries are not installed. Run: pip install -r requirements.txt"
            ) from None

        try:
            response = self._service().spreadsheets().values().get(
                spreadsheetId=spreadsheet_id,
                range=quote_sheet_range(sheet_range),
                majorDimension="ROWS",
                # Serial numbers avoid guessing the sheet's locale-specific date format.
                valueRenderOption="UNFORMATTED_VALUE",
                dateTimeRenderOption="SERIAL_NUMBER",
            ).execute()
        except HttpError as error:
            raise _friendly_http_error(error) from None
        except auth_exceptions.RefreshError:
            raise SyncFailed(
                "Google rejected the service account credentials. The key may be revoked, or "
                "this computer's clock may be wrong."
            ) from None
        except (auth_exceptions.TransportError, httplib2.HttpLib2Error, OSError):
            raise SyncOffline(
                "Google could not be reached. Check the internet connection and try again. "
                "All other features keep working offline."
            ) from None
        return response.get("values", [])


def _friendly_http_error(error) -> AppError:
    status = getattr(getattr(error, "resp", None), "status", 0)
    log.warning("Google Sheets request failed with HTTP status %s", status)
    if status in (401, 403):
        return SyncFailed(
            "Google refused access. Check that the Sheets API is enabled and the spreadsheet "
            "is shared with the service account's email address."
        )
    if status == 404:
        return SyncFailed("The spreadsheet was not found. Check the Spreadsheet ID.")
    if status == 400:
        return SyncFailed("Google could not read that sheet tab. Check the tab name.")
    if status == 429 or status >= 500:
        return SyncFailed("Google is busy or temporarily unavailable. Please try again shortly.")
    return SyncFailed(f"Google returned an unexpected error (status {status}).")


@dataclass
class SyncJob:
    """Everything the background fetch needs, with no database access."""
    credentials_path: str
    spreadsheet_id: str
    sheet_range: str
    client: object | None = None

    def fetch(self) -> list[list]:
        client = self.client or GoogleSheetsClient(self.credentials_path)
        return client.fetch_rows(self.spreadsheet_id, self.sheet_range)


# ------------------------------------------------------------------------- service
class SheetsService(Service):
    def __init__(self, db, audit, settings: SettingsService, wellbeing: WellbeingService):
        super().__init__(db, audit)
        self.settings = settings
        self.wellbeing = wellbeing

    # Configuration ---------------------------------------------------------------
    def columns(self) -> dict[str, str]:
        return {key: self.settings.get(f"sheets_col_{key}") for key in (*_COLUMN_KEYS, "comments")}

    def credentials_path(self) -> str:
        """The environment variable takes priority over the saved path."""
        return config.google_credentials_env() or self.settings.get("sheets_credentials_path")

    def credentials_from_environment(self) -> bool:
        return bool(config.google_credentials_env())

    def configure(self, session, spreadsheet: str, sheet_tab: str, credentials_path: str,
                  date_order: str, columns: dict[str, str] | None = None) -> None:
        self._require(session, Permission.SHEETS_CONFIGURE)
        spreadsheet_id = extract_spreadsheet_id(spreadsheet)
        key_path = (credentials_path or "").strip()
        if key_path:
            validate_key_file(key_path)
        values = {
            "sheets_spreadsheet_id": spreadsheet_id,
            "sheets_range": sheet_tab,
            "sheets_credentials_path": key_path,
            "sheets_date_order": date_order,
        }
        for key, name in (columns or {}).items():
            values[f"sheets_col_{key}"] = name
        self.settings.update(session, values)

    def status(self, session) -> dict:
        self._require(session, Permission.SHEETS_SYNC)
        spreadsheet_id = self.settings.get("sheets_spreadsheet_id")
        key_path = self.credentials_path()
        credentials_state = "Not configured"
        if key_path:
            try:
                validate_key_file(key_path)
                credentials_state = "Configured"
            except SyncNotConfigured:
                credentials_state = "Invalid or missing file"
        success = self.db.query_one(
            "SELECT finished_at FROM sync_history WHERE origin = 'Google Sheets' AND status <> 'Failed' "
            "ORDER BY id DESC LIMIT 1")
        last = self.db.query_one(
            "SELECT status, message, finished_at FROM sync_history ORDER BY id DESC LIMIT 1")
        return {
            "spreadsheet_configured": bool(spreadsheet_id),
            "credentials": credentials_state,
            "ready": bool(spreadsheet_id) and credentials_state == "Configured",
            "last_success": success["finished_at"] if success else None,
            "last_status": last["status"] if last else None,
            "last_message": last["message"] if last else "",
        }

    def history(self, session, limit: int = 50) -> list[dict]:
        self._require(session, Permission.SHEETS_SYNC)
        rows = self.db.query(
            "SELECT h.*, u.username FROM sync_history h LEFT JOIN users u ON u.id = h.initiated_by "
            "ORDER BY h.id DESC LIMIT ?", (limit,))
        return [dict(row) for row in rows]

    # Synchronization -------------------------------------------------------------
    def prepare_job(self, session, client=None) -> SyncJob:
        """Check configuration on the main thread and build the fetch job."""
        self._require(session, Permission.SHEETS_SYNC)
        spreadsheet_id = self.settings.get("sheets_spreadsheet_id")
        key_path = self.credentials_path()
        if not spreadsheet_id:
            raise SyncNotConfigured("No spreadsheet is configured. An Administrator can set it on this screen.")
        if client is None:
            if not key_path:
                raise SyncNotConfigured(
                    "Google credentials are not configured. An Administrator can set them on this screen. "
                    "All other features keep working."
                )
            validate_key_file(key_path)
        return SyncJob(key_path, spreadsheet_id, self.settings.get("sheets_range"), client)

    def import_rows(self, session, rows: list[list], origin: str = "Google Sheets",
                    started_at: str | None = None) -> SyncResult:
        """Validate rows and save new ones. Repeating an import never creates duplicates."""
        self._require(session, Permission.SHEETS_SYNC)
        started = started_at or now_stored()
        try:
            parsed = parse_sheet_rows(rows, self.columns(), self.settings.get("sheets_date_order"))
        except SyncFailed as error:
            self.record_failure(session, error, origin, started)
            raise

        result = SyncResult(rows_read=parsed.rows_read, rejections=list(parsed.rejections))
        with self.db.transaction():
            cursor = self.db.execute(
                "INSERT INTO sync_history (started_at, origin, status, initiated_by) VALUES (?, ?, 'Success', ?)",
                (started, origin, session.user_id),
            )
            sync_id = cursor.lastrowid
            for row in parsed.rows:
                person = self.db.query_one(
                    "SELECT id, is_active FROM personnel WHERE personnel_code = ?", (row.personnel_code,))
                if person is None:
                    result.rejections.append(Rejection(row.row_number, "Personnel ID is not registered."))
                    continue
                if not person["is_active"]:
                    result.rejections.append(Rejection(row.row_number, "Personnel ID is inactive."))
                    continue
                try:
                    self.wellbeing.save_response(person["id"], row.submitted_at, SOURCE_GOOGLE, row.ratings,
                                                 row.comments, session.user_id, sync_id=sync_id)
                    result.imported += 1
                except DuplicateRecord:
                    result.duplicates += 1
            result.rejected = len(result.rejections)
            result.rejections.sort(key=lambda item: item.row_number)
            self.db.execute(
                "UPDATE sync_history SET finished_at = ?, status = ?, rows_read = ?, imported = ?, "
                "duplicates = ?, rejected = ?, message = ? WHERE id = ?",
                (now_stored(), result.status, result.rows_read, result.imported, result.duplicates,
                 result.rejected, result.summary(), sync_id),
            )
            self.audit.record(session, "SHEETS_IMPORT", "sync", sync_id,
                              "SUCCESS", f"{origin}: {result.summary()}")
        result.rejections = result.rejections[:MAX_SHOWN_REJECTIONS]
        return result

    def record_failure(self, session, error: Exception, origin: str = "Google Sheets",
                       started_at: str | None = None) -> None:
        message = str(error) if isinstance(error, AppError) else "The synchronization failed unexpectedly."
        now = now_stored()
        self.db.execute(
            "INSERT INTO sync_history (started_at, finished_at, origin, status, message, initiated_by) "
            "VALUES (?, ?, ?, 'Failed', ?, ?)",
            (started_at or now, now, origin, message[:500], session.user_id),
        )
        self.audit.record(session, "SHEETS_IMPORT", "sync", "", "FAILURE", f"{origin}: {message[:300]}")

    def sync(self, session, client=None) -> SyncResult:
        """Complete synchronization on the calling thread."""
        started = now_stored()
        try:
            job = self.prepare_job(session, client)
            rows = job.fetch()
        except (SyncNotConfigured, SyncOffline, SyncFailed) as error:
            self.record_failure(session, error, started_at=started)
            raise
        return self.import_rows(session, rows, started_at=started)

    def test_connection(self, session, client=None) -> str:
        """Read only the header row and report whether the expected columns exist."""
        self._require(session, Permission.SHEETS_CONFIGURE)
        job = self.prepare_job(session, client)
        job.sheet_range = f"{quote_sheet_range(job.sheet_range)}!1:1"
        header = job.fetch()
        parse_sheet_rows(header, self.columns(), self.settings.get("sheets_date_order"))
        self.audit.record(session, "SHEETS_TEST_CONNECTION", "sync", "")
        if not header:
            return "Connected, but the sheet is empty. Submit one test response first."
        return "Connection succeeded and all expected columns were found."

    def import_csv_file(self, session, path: str) -> SyncResult:
        """Import a CSV downloaded from the response sheet, using the same validation."""
        self._require(session, Permission.SHEETS_SYNC)
        source = validation.safe_input_path(path, (".csv",), MAX_CSV_BYTES)
        try:
            with source.open(newline="", encoding="utf-8-sig") as handle:
                rows = [list(row) for row in csv.reader(handle)]
        except (UnicodeDecodeError, csv.Error):
            raise ValidationError("The file could not be read as a UTF-8 CSV file.") from None
        except OSError:
            raise AppError("The file could not be opened.") from None
        return self.import_rows(session, rows, origin="CSV file")
