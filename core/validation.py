"""Input validation shared by every module. All functions raise ValidationError."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from pathlib import Path

from core.errors import ValidationError

PERSONNEL_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]{1,19}$")
USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,31}$")
# Latitude/longitude pairs, e.g. "28.6139, 77.2090". Used to keep precise locations out.
COORDINATE_RE = re.compile(r"-?\b\d{1,3}\.\d{3,}\s*[,;/ ]\s*-?\d{1,3}\.\d{3,}\b")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

DATE_FORMAT = "%Y-%m-%d"
TIME_FORMAT = "%H:%M"
STORED_DATETIME_FORMAT = "%Y-%m-%dT%H:%M:%S"


def clean_text(value: object, field: str, max_length: int, required: bool = False) -> str:
    """Trim text, reject control characters and enforce a length limit."""
    text = "" if value is None else str(value).strip()
    if required and not text:
        raise ValidationError(f"{field} is required.")
    if len(text) > max_length:
        raise ValidationError(f"{field} must be {max_length} characters or fewer.")
    if _CONTROL_RE.search(text):
        raise ValidationError(f"{field} contains characters that are not allowed.")
    return text


def clean_free_text(value: object, field: str, max_length: int = 500) -> str:
    """Remarks and comments: as clean_text, plus a guard against precise locations."""
    text = clean_text(value, field, max_length)
    if COORDINATE_RE.search(text):
        raise ValidationError(
            f"{field} appears to contain map coordinates. Precise locations must "
            "not be recorded in this application."
        )
    return text


def personnel_code(value: object) -> str:
    code = clean_text(value, "Personnel ID", 20, required=True).upper()
    if not PERSONNEL_CODE_RE.match(code):
        raise ValidationError(
            "Personnel ID must be 2-20 characters using letters, digits and hyphens, "
            "for example P-1001."
        )
    return code


def username(value: object) -> str:
    name = clean_text(value, "Username", 32, required=True).lower()
    if not USERNAME_RE.match(name):
        raise ValidationError(
            "Username must be 3-32 characters using letters, digits, dot, hyphen or "
            "underscore, and must start with a letter or digit."
        )
    return name


def parse_date(value: object, field: str = "Date") -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = clean_text(value, field, 10, required=True)
    try:
        return datetime.strptime(text, DATE_FORMAT).date()
    except ValueError:
        raise ValidationError(f"{field} must be a valid date in YYYY-MM-DD format.") from None


def parse_time(value: object, field: str = "Time") -> tuple[int, int]:
    text = clean_text(value, field, 5, required=True)
    if not re.fullmatch(r"\d{1,2}:\d{2}", text):
        raise ValidationError(f"{field} must use 24-hour HH:MM format, for example 06:30.")
    hour, minute = (int(part) for part in text.split(":"))
    if hour > 23 or minute > 59:
        raise ValidationError(f"{field} must use 24-hour HH:MM format, for example 06:30.")
    return hour, minute


def combine(date_value: object, time_value: object, label: str) -> datetime:
    """Build a datetime from separate date and HH:MM inputs."""
    day = parse_date(date_value, f"{label} date")
    hour, minute = parse_time(time_value, f"{label} time")
    return datetime(day.year, day.month, day.day, hour, minute)


def to_stored(moment: datetime) -> str:
    return moment.strftime(STORED_DATETIME_FORMAT)


def from_stored(text: str) -> datetime:
    return datetime.strptime(text, STORED_DATETIME_FORMAT)


def rating(value: object, field: str) -> int:
    """A questionnaire rating: a whole number from 1 to 5."""
    if isinstance(value, bool) or value is None:
        raise ValidationError(f"{field} must be a rating from 1 to 5.")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValidationError(f"{field} must be a rating from 1 to 5.") from None
    if not number.is_integer() or not 1 <= number <= 5:
        raise ValidationError(f"{field} must be a rating from 1 to 5.")
    return int(number)


def date_range(start: object, end: object) -> tuple[date | None, date | None]:
    """Optional start and end dates. Blank means unbounded."""
    start_day = parse_date(start, "From date") if start not in (None, "") else None
    end_day = parse_date(end, "To date") if end not in (None, "") else None
    if start_day and end_day and start_day > end_day:
        raise ValidationError("From date must not be later than To date.")
    return start_day, end_day


def month_range(year: int, month: int) -> tuple[date, date]:
    if not 1 <= month <= 12 or not 2000 <= year <= 2100:
        raise ValidationError("Choose a valid month.")
    first = date(year, month, 1)
    following = date(year + (month == 12), (month % 12) + 1, 1)
    return first, following - timedelta(days=1)


def iso_week_range(year: int, week: int) -> tuple[date, date]:
    try:
        monday = date.fromisocalendar(year, week, 1)
    except ValueError:
        raise ValidationError("Choose a valid week number.") from None
    return monday, monday + timedelta(days=6)


def safe_output_path(path: object, allowed_suffixes: tuple[str, ...]) -> Path:
    """Validate a user-chosen file path before writing to it."""
    text = clean_text(path, "File path", 1024, required=True)
    target = Path(text)
    if target.suffix.lower() not in allowed_suffixes:
        raise ValidationError(f"File must end with {' or '.join(allowed_suffixes)}.")
    if target.is_dir():
        raise ValidationError("Choose a file name, not a folder.")
    if not target.parent.exists():
        raise ValidationError("The chosen folder does not exist.")
    if target.is_symlink():
        raise ValidationError("Writing through a shortcut link is not allowed.")
    return target


def safe_input_path(path: object, allowed_suffixes: tuple[str, ...], max_bytes: int) -> Path:
    """Validate a user-chosen file before reading from it."""
    text = clean_text(path, "File path", 1024, required=True)
    source = Path(text)
    if source.suffix.lower() not in allowed_suffixes:
        raise ValidationError(f"File must end with {' or '.join(allowed_suffixes)}.")
    if not source.is_file():
        raise ValidationError("The selected file could not be found.")
    if source.stat().st_size > max_bytes:
        raise ValidationError("The selected file is too large.")
    return source
