"""Report generation, CSV and PDF export, backup and restore, startup, demo data."""
from __future__ import annotations

import csv
from datetime import timedelta

import pytest

from core.errors import BackupError, PermissionDenied, ValidationError
from database import backup as backup_module
from database import schema
from database.db_manager import Database
from modules import reports as rpt
from modules.filters import ReportFilter, build_filter
from modules.services import build_services
from authentication.permissions import Permission
from tests.conftest import ADMIN_PASSWORD, CLERK_PASSWORD, RATINGS, recent

PASSPHRASE = "long-backup-passphrase"


@pytest.fixture
def data(services, clerk, person, thresholds):
    start = recent(5, 6)
    services.duty.add_record(clerk, person, start.date().isoformat(), "06:00", start.date().isoformat(), "20:00",
                             "General Duty")
    next_start = start + timedelta(hours=18)
    services.duty.add_record(clerk, person, next_start.date().isoformat(), next_start.strftime("%H:%M"),
                             next_start.date().isoformat(), "23:59", "Guard Duty")
    services.paper.submit(clerk, person, start.date().isoformat(), "20:30", RATINGS)
    services.duty.add_schedule(clerk, person, start.date().isoformat(), "06:00", start.date().isoformat(), "18:00",
                               "General Duty")
    return clerk


@pytest.mark.parametrize("report_type", rpt.REPORT_TYPES)
def test_every_report_builds_with_data_period_and_source(services, data, report_type):
    report = services.reports.build(data, report_type, ReportFilter())
    assert report.rows and report.columns and report.data_source
    assert report.period_label == "All recorded dates"
    assert len(report.rows[0]) == len(report.columns)
    assert any("medical" in note for note in report.notes)


@pytest.mark.parametrize("report_type", rpt.REPORT_TYPES)
def test_every_report_handles_no_data(services, clerk, report_type, tmp_path):
    report = services.reports.build(clerk, report_type, ReportFilter())
    assert report.rows == []
    assert services.reports.export_pdf(clerk, report, str(tmp_path / "empty.pdf")).exists()
    assert services.reports.export_csv(clerk, report, str(tmp_path / "empty.csv")).exists()


def test_report_filter_shown_in_period_label(services, data):
    filt = build_filter(start="2026-01-01", end="2026-01-31")
    report = services.reports.build(data, rpt.REPORT_DUTY, filt)
    assert report.period_label == "2026-01-01 to 2026-01-31" and report.rows == []


def test_unknown_report_rejected(services, clerk):
    with pytest.raises(ValidationError):
        services.reports.build(clerk, "No Such Report", ReportFilter())


def test_csv_export_contents_and_audit(services, data, tmp_path):
    report = services.reports.build(data, rpt.REPORT_DUTY, ReportFilter())
    path = services.reports.export_csv(data, report, str(tmp_path / "duty.csv"))
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    assert rows[0] == [rpt.REPORT_DUTY]
    assert rows[1] == ["Reporting period", "All recorded dates"]
    assert report.columns in rows
    assert any("14h 00m" in row for row in rows)
    assert services.db.scalar("SELECT action FROM audit_logs WHERE action = 'REPORT_EXPORTED'")
    assert services.reports.history(data)[0]["file_format"] == "CSV"


@pytest.mark.parametrize("value,expected", [
    ("=SUM(A1)", "'=SUM(A1)"), ("+1+1", "'+1+1"), ("@cmd", "'@cmd"), ("-1+1", "'-1+1"),
    ("-30", "-30"), ("Normal", "Normal"), (5, "5"), (None, ""),
])
def test_csv_formula_injection_neutralised(value, expected):
    assert rpt.csv_safe(value) == expected


def test_malicious_comment_cannot_become_csv_formula(services, clerk, person, tmp_path):
    moment = recent(2, 18)
    services.paper.submit(clerk, person, moment.date().isoformat(), "18:00", RATINGS, comments="ok")
    report = services.reports.build(clerk, rpt.REPORT_WELLBEING, ReportFilter())
    report.rows[0][0] = '=HYPERLINK("http://example.invalid")'
    path = services.reports.export_csv(clerk, report, str(tmp_path / "x.csv"))
    content = path.read_text(encoding="utf-8-sig")
    assert "'=HYPERLINK" in content


def test_pdf_export_creates_real_pdf(services, data, tmp_path):
    report = services.reports.build(data, rpt.REPORT_COMBINED, ReportFilter())
    path = services.reports.export_pdf(data, report, str(tmp_path / "combined.pdf"))
    content = path.read_bytes()
    assert content.startswith(b"%PDF") and len(content) > 5000
    assert b"/Encrypt" not in content


def test_pdf_with_special_characters(services, clerk, person, tmp_path):
    moment = recent(2, 18)
    services.paper.submit(clerk, person, moment.date().isoformat(), "18:00", RATINGS)
    report = services.reports.build(clerk, rpt.REPORT_WELLBEING, ReportFilter())
    report.rows[0][0] = "<b>&</b> <unclosed"
    assert services.reports.export_pdf(clerk, report, str(tmp_path / "s.pdf")).exists()


def test_pdf_password_encrypts_file(services, data, tmp_path):
    report = services.reports.build(data, rpt.REPORT_DUTY, ReportFilter())
    path = services.reports.export_pdf(data, report, str(tmp_path / "secure.pdf"), password="Report-Pass-1")
    raw = path.read_bytes()
    assert b"/Encrypt" in raw and b"P-1001" not in raw

    # Standard AES-256, readable by two independent PDF engines, and only with the password.
    import pypdf
    reader = pypdf.PdfReader(str(path))
    assert reader.is_encrypted and reader.trailer["/Encrypt"]["/V"] == 5
    assert not reader.decrypt("wrong-password")
    assert reader.decrypt("Report-Pass-1")
    assert "P-1001" in reader.pages[0].extract_text()

    pdfium = pytest.importorskip("pypdfium2")  # The engine used by Chrome and Edge.
    for bad_password in (None, "wrong-password"):
        with pytest.raises(pdfium.PdfiumError):
            pdfium.PdfDocument(str(path), password=bad_password)
    opened = pdfium.PdfDocument(str(path), password="Report-Pass-1")
    assert "P-1001" in opened[0].get_textpage().get_text_range()
    opened.close()

    with pytest.raises(ValidationError):
        services.reports.export_pdf(data, report, str(tmp_path / "x.pdf"), password="short")


def test_export_refused_when_permission_revoked(services, admin, clerk, tmp_path):
    services.users.set_permissions(admin, clerk.user_id, {Permission.REPORTS_EXPORT: False})
    limited = services.auth.login("clerk1", CLERK_PASSWORD)
    report = services.reports.build(limited, rpt.REPORT_DUTY, ReportFilter())
    with pytest.raises(PermissionDenied):
        services.reports.export_csv(limited, report, str(tmp_path / "x.csv"))
    assert not (tmp_path / "x.csv").exists()


@pytest.mark.parametrize("name", ["report.exe", "report", "report.csv.bat"])
def test_export_rejects_unsafe_file_names(services, data, tmp_path, name):
    report = services.reports.build(data, rpt.REPORT_DUTY, ReportFilter())
    with pytest.raises(ValidationError):
        services.reports.export_csv(data, report, str(tmp_path / name))


def test_export_rejects_missing_folder(services, data, tmp_path):
    report = services.reports.build(data, rpt.REPORT_DUTY, ReportFilter())
    with pytest.raises(ValidationError):
        services.reports.export_csv(data, report, str(tmp_path / "absent" / "x.csv"))


def test_blank_questionnaire_uses_configured_wording(services, admin, clerk, tmp_path):
    path = services.reports.export_blank_questionnaire(clerk, str(tmp_path / "form.pdf"), services.wellbeing.questions())
    assert path.read_bytes().startswith(b"%PDF")


# ------------------------------------------------------------------------------ backup
def test_backup_is_encrypted_and_restores(services, admin, person, tmp_path):
    path = services.backup.create(admin, str(tmp_path / "b.pwpbak"), PASSPHRASE)
    raw = path.read_bytes()
    assert raw.startswith(backup_module.MAGIC)
    assert b"P-1001" not in raw and b"SQLite format" not in raw and b"argon2" not in raw

    services.personnel.create(admin, "P-2000", "After Backup")
    safety = services.backup.restore(admin, str(path), PASSPHRASE)
    codes = {row["personnel_code"] for row in services.personnel.list(admin)}
    assert "P-1001" in codes and "P-2000" not in codes
    assert safety.exists() and safety.read_bytes().startswith(backup_module.MAGIC)

    # The safety copy really does hold the replaced data.
    services.backup.restore(admin, str(safety), PASSPHRASE)
    assert "P-2000" in {row["personnel_code"] for row in services.personnel.list(admin)}


def test_restore_is_recorded_in_audit_log(services, admin, tmp_path):
    path = services.backup.create(admin, str(tmp_path / "b.pwpbak"), PASSPHRASE)
    services.backup.restore(admin, str(path), PASSPHRASE)
    assert services.db.scalar("SELECT outcome FROM audit_logs WHERE action = 'BACKUP_RESTORED'") == "SUCCESS"


def test_wrong_passphrase_leaves_data_untouched(services, admin, person, tmp_path):
    path = services.backup.create(admin, str(tmp_path / "b.pwpbak"), PASSPHRASE)
    with pytest.raises(BackupError, match="passphrase"):
        services.backup.restore(admin, str(path), "wrong-passphrase-here")
    assert services.personnel.list(admin)


def test_tampered_backup_rejected(services, admin, person, tmp_path):
    path = services.backup.create(admin, str(tmp_path / "b.pwpbak"), PASSPHRASE)
    raw = bytearray(path.read_bytes())
    raw[-20] ^= 0xFF
    path.write_bytes(bytes(raw))
    with pytest.raises(BackupError):
        services.backup.verify(admin, str(path), PASSPHRASE)


def test_non_backup_file_rejected(services, admin, tmp_path):
    path = tmp_path / "fake.pwpbak"
    path.write_bytes(b"this is not a backup")
    with pytest.raises(BackupError, match="not a valid"):
        services.backup.restore(admin, str(path), PASSPHRASE)


def test_backup_of_wrong_database_rejected(services, admin, tmp_path):
    """A correctly encrypted file that holds some other database must not be restored."""
    import sqlite3
    other = tmp_path / "other.db"
    conn = sqlite3.connect(other)
    conn.execute("CREATE TABLE unrelated (x)")
    conn.commit()
    conn.close()

    class Holder:
        conn = sqlite3.connect(other)
        path = other
    path = tmp_path / "wrong.pwpbak"
    backup_module.create_backup(Holder, path, PASSPHRASE)
    Holder.conn.close()
    with pytest.raises(BackupError, match="required table"):
        services.backup.restore(admin, str(path), PASSPHRASE)
    assert services.db.scalar("SELECT COUNT(*) FROM users") >= 1


def test_short_passphrase_rejected(services, admin, tmp_path):
    with pytest.raises(ValidationError):
        services.backup.create(admin, str(tmp_path / "b.pwpbak"), "short")


def test_existing_backups_listed(services, admin):
    services.backup.create(admin, str(services.backup.default_backup_path()), PASSPHRASE)
    assert len(services.backup.existing_backups(admin)) == 1


# ----------------------------------------------------------------------------- startup
def test_startup_creates_full_schema_on_empty_database(tmp_path):
    built = build_services(tmp_path / "new.db")
    tables = {row[0] for row in built.db.query("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert set(schema.REQUIRED_TABLES) <= tables
    assert built.db.scalar("PRAGMA user_version") == schema.SCHEMA_VERSION
    assert built.db.scalar("PRAGMA foreign_keys") == 1
    assert len(built.wellbeing.questions()) == 5
    assert built.auth.needs_first_run_setup()
    built.db.close()


def test_reopening_preserves_data(tmp_path):
    path = tmp_path / "again.db"
    built = build_services(path)
    built.auth.create_first_administrator("admin", "Admin", ADMIN_PASSWORD)
    built.db.close()
    again = Database(path)
    assert again.scalar("SELECT COUNT(*) FROM users") == 1
    again.close()


def test_transaction_rolls_back_on_error(services):
    with pytest.raises(RuntimeError):
        with services.db.transaction():
            services.db.execute("INSERT INTO settings (key, value, updated_at) VALUES ('x', '1', 'now')")
            raise RuntimeError("boom")
    assert services.db.scalar("SELECT COUNT(*) FROM settings WHERE key = 'x'") == 0


def test_foreign_keys_are_enforced(services):
    import sqlite3
    with pytest.raises(sqlite3.IntegrityError):
        services.db.execute(
            "INSERT INTO duty_records (personnel_id, duty_type, start_at, end_at, created_at, updated_at) "
            "VALUES (999, 't', '2026-01-01T08:00:00', '2026-01-01T09:00:00', 'x', 'x')")


def test_database_constraint_rejects_end_before_start(services, admin, person):
    import sqlite3
    with pytest.raises(sqlite3.IntegrityError):
        services.db.execute(
            "INSERT INTO duty_records (personnel_id, duty_type, start_at, end_at, created_at, updated_at) "
            "VALUES (1, 't', '2026-01-01T09:00:00', '2026-01-01T08:00:00', 'x', 'x')")


def test_dashboard_on_empty_database(services, admin):
    totals = services.analysis.dashboard_totals(admin)
    assert totals["personnel"] == 0 and totals["average_duty_minutes"] is None


# --------------------------------------------------------------------------- demo data
def test_demo_data_loads_once_with_no_real_names(services, admin):
    counts = services.demo.load(admin)
    assert counts["personnel"] == 12 and counts["duty_records"] > 0 and counts["responses"] > 0
    names = {row["display_name"] for row in services.personnel.list(admin)}
    assert all(name.startswith("Demo Person") for name in names)
    with pytest.raises(ValidationError):
        services.demo.load(admin)


def test_demo_data_produces_all_indicators_and_charts(services, admin):
    from modules import charts
    services.demo.load(admin)
    totals = services.analysis.dashboard_totals(admin)
    assert totals["online"] and totals["paper"] and totals["long_duties"] and totals["short_rests"]
    filt = ReportFilter()
    summary = services.analysis.personnel_summary(admin, filt)
    assert any("Repeated long duty periods" in row["indicators"] for row in summary)
    assert any("Repeated fatigue indicators" in row["indicators"] for row in summary)
    figures = [
        charts.weekly_hours_chart(services.analysis.weekly_duty_hours(admin, filt)),
        charts.rest_distribution_chart(totals["rest_values"], 8),
        charts.wellbeing_trend_chart(services.analysis.weekly_ratings(admin, filt)),
        charts.fatigue_stress_chart(services.analysis.weekly_ratings(admin, filt)),
        charts.source_chart(services.analysis.weekly_sources(admin, filt)),
    ]
    assert all(figure is not None and figure.hover_points for figure in figures)


def test_charts_return_none_without_data():
    from modules import charts
    assert charts.weekly_hours_chart([]) is None
    assert charts.rest_distribution_chart([]) is None
    assert charts.wellbeing_trend_chart([]) is None
    assert charts.fatigue_stress_chart([]) is None
    assert charts.source_chart([]) is None


def test_personnel_csv_import(services, admin, tmp_path):
    path = tmp_path / "people.csv"
    path.write_text("personnel_id,name,rank,unit\nP-3001,Fictional A,Constable,Alpha Unit\n"
                    "P-3001,Fictional A,Constable,Alpha Unit\nbad id!,X,Y,Z\n", encoding="utf-8")
    result = services.personnel.import_csv(admin, str(path))
    assert result.added == 1 and result.skipped == 1 and len(result.errors) == 1
    assert result.errors[0].startswith("Row 4:")
