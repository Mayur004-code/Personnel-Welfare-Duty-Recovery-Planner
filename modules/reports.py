"""Report building and CSV/PDF export."""
from __future__ import annotations

import csv
import io
import json
import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape

from pypdf import PdfWriter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from authentication.permissions import Permission
from core import config, validation, branding
from core.errors import AppError, ValidationError
from modules import calculations as calc
from modules import charts
from modules.base import Service, now_stored
from modules.duty_management import DutyService
from modules.filters import ReportFilter
from modules.rest_analysis import DISCLAIMER, AnalysisService
from modules.wellbeing import SOURCE_GOOGLE, SOURCE_PAPER, WellbeingService

REPORT_DUTY = "Duty Records"
REPORT_WEEKLY = "Weekly Duty Summary"
REPORT_MONTHLY = "Monthly Duty Summary"
REPORT_REST = "Rest Intervals"
REPORT_WELLBEING = "Wellbeing Responses"
REPORT_COMBINED = "Combined Duty & Wellbeing Summary"
REPORT_PLANNED = "Planned vs Actual Duty"
REPORT_TYPES = (REPORT_COMBINED, REPORT_DUTY, REPORT_WEEKLY, REPORT_MONTHLY, REPORT_REST,
                REPORT_WELLBEING, REPORT_PLANNED)

_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_INK = colors.HexColor("#14233a")
_MUTED = colors.HexColor("#52514e")
_RULE = colors.HexColor("#d8dde6")
_ZEBRA = colors.HexColor("#f5f7fa")
_MIN_PDF_PASSWORD = 8


@dataclass
class ReportData:
    report_type: str
    title: str
    period_label: str
    data_source: str
    columns: list[str]
    rows: list[list[str]]
    notes: list[str] = field(default_factory=list)
    filters: dict = field(default_factory=dict)
    chart_data: dict = field(default_factory=dict)


def csv_safe(value: object) -> str:
    """Stop spreadsheet programs treating a cell as a formula (CSV injection)."""
    text = "" if value is None else str(value)
    if text.startswith(_CSV_FORMULA_PREFIXES):
        # Ordinary negative numbers are data, not formulas.
        if text.startswith("-") and text[1:].replace(".", "", 1).replace(":", "", 1).isdigit():
            return text
        return "'" + text
    return text


def _when(stored: str | None) -> str:
    return stored[:16].replace("T", " ") if stored else "-"


def _yes(flag: bool) -> str:
    return "Yes" if flag else "No"


def _signed_minutes(minutes: int | None) -> str:
    if minutes is None:
        return "-"
    sign = "+" if minutes > 0 else "-" if minutes < 0 else ""
    return f"{sign}{calc.format_minutes(abs(minutes))}"


class ReportService(Service):
    def __init__(self, db, audit, duty: DutyService, wellbeing: WellbeingService, analysis: AnalysisService):
        super().__init__(db, audit)
        self.duty = duty
        self.wellbeing = wellbeing
        self.analysis = analysis

    # -------------------------------------------------------------------- building
    def build(self, session, report_type: str, filt: ReportFilter) -> ReportData:
        self._require(session, Permission.REPORTS_VIEW)
        builders = {
            REPORT_DUTY: self._duty_report,
            REPORT_WEEKLY: lambda s, f: self._period_report(s, f, "week", REPORT_WEEKLY),
            REPORT_MONTHLY: lambda s, f: self._period_report(s, f, "month", REPORT_MONTHLY),
            REPORT_REST: self._rest_report,
            REPORT_WELLBEING: self._wellbeing_report,
            REPORT_COMBINED: self._combined_report,
            REPORT_PLANNED: self._planned_report,
        }
        if report_type not in builders:
            raise ValidationError("Choose a report type.")
        report = builders[report_type](session, filt)
        report.period_label = filt.period_label()
        report.filters = filt.as_dict()
        thresholds = self.analysis.thresholds()
        if thresholds["long_duty_threshold_hours"] is None or thresholds["min_rest_threshold_hours"] is None:
            if report_type != REPORT_WELLBEING:
                report.notes.append("One or more duty thresholds are not configured, so those indicators are off.")
        report.notes.append(DISCLAIMER)
        return report

    def _duty_chart(self, session, filt) -> dict:
        return {"weekly_hours": self.analysis.weekly_duty_hours(session, filt, max_weeks=26)}

    def _duty_report(self, session, filt) -> ReportData:
        records = self.duty.list_records(session, filt, limit=None)
        rows = [[
            item["personnel_code"], item["unit"], item["duty_type"], _when(item["start_at"]), _when(item["end_at"]),
            calc.format_minutes(item["minutes"]), calc.format_minutes(item["rest_before_minutes"]),
            _yes(item["is_long"]), _yes(item["is_short_rest"]), item["duty_area"],
        ] for item in records]
        return ReportData(
            REPORT_DUTY, REPORT_DUTY, "", "Actual duty records entered by Duty Clerks",
            ["Personnel ID", "Unit", "Duty type", "Start", "End", "Duration", "Rest before",
             "Long duty", "Short rest", "Area"],
            rows, chart_data=self._duty_chart(session, filt),
        )

    def _period_report(self, session, filt, granularity: str, title: str) -> ReportData:
        rows = [[
            item["period"], item["duties"], item["personnel"], calc.format_minutes(item["total_minutes"]),
            calc.format_minutes(item["average_minutes"]), item["long_duties"], item["short_rests"],
        ] for item in self.duty.period_summary(session, filt, granularity)]
        return ReportData(
            title, title, "", "Actual duty records. A duty counts in the period in which it started.",
            ["Period", "Duties", "Personnel", "Total duty", "Average duty", "Long duties", "Short rests"],
            rows, chart_data=self._duty_chart(session, filt),
        )

    def _rest_report(self, session, filt) -> ReportData:
        items = self.analysis.rest_rows(session, filt)
        rows = [[
            item["personnel_code"], item["unit"], _when(item["next_start"]), item["next_duty_type"],
            calc.format_minutes(item["rest_minutes"]), _yes(item["is_short_rest"]),
        ] for item in items]
        return ReportData(
            REPORT_REST, REPORT_REST, "", "Calculated from actual duty records",
            ["Personnel ID", "Unit", "Next duty starts", "Next duty type", "Rest interval", "Short rest"],
            rows,
            chart_data={
                "rest_values": [item["rest_minutes"] for item in items],
                "rest_threshold": self.analysis.thresholds()["min_rest_threshold_hours"],
            },
        )

    def _source_label(self, responses: list[dict]) -> str:
        online = sum(item["source"] == SOURCE_GOOGLE for item in responses)
        paper = sum(item["source"] == SOURCE_PAPER for item in responses)
        return f"Google Form: {online} response(s); Paper: {paper} response(s)"

    def _wellbeing_chart(self, session, filt) -> dict:
        return {"ratings": self.analysis.weekly_ratings(session, filt, max_weeks=26)}

    def _wellbeing_report(self, session, filt) -> ReportData:
        responses = self.wellbeing.list(session, filt, limit=None)
        rows = [[
            item["personnel_code"], _when(item["submitted_at"]), item["source"], item["sleep"], item["fatigue"],
            item["stress"], item["energy"], item["wellbeing"], _yes(bool(item["possible_duplicate"])),
            item["review_status"],
        ] for item in responses]
        return ReportData(
            REPORT_WELLBEING, REPORT_WELLBEING, "", self._source_label(responses),
            ["Personnel ID", "Submitted", "Source", "Sleep", "Fatigue", "Stress", "Energy", "Wellbeing",
             "Possible duplicate", "Review"],
            rows, chart_data=self._wellbeing_chart(session, filt),
        )

    def _combined_report(self, session, filt) -> ReportData:
        rows = [[
            item["personnel_code"], item["unit"], item["duties"], calc.format_minutes(item["total_minutes"]),
            item["long_duties"], calc.format_minutes(item["average_rest_minutes"]), item["short_rests"],
            item["responses"], item["high_fatigue"], item["band"], "; ".join(item["indicators"]) or "None",
        ] for item in self.analysis.personnel_summary(session, filt)]
        responses = self.wellbeing.list(session, filt, limit=None)
        return ReportData(
            REPORT_COMBINED, REPORT_COMBINED, "", "Actual duty records. " + self._source_label(responses),
            ["Personnel ID", "Unit", "Duties", "Total duty", "Long duties", "Average rest", "Short rests",
             "Responses", "High fatigue", "Reported concern", "Indicators"],
            rows,
            chart_data={**self._duty_chart(session, filt), **self._wellbeing_chart(session, filt)},
        )

    def _planned_report(self, session, filt) -> ReportData:
        rows = [[
            item["personnel_code"], item["duty_type"], _when(item["start_at"]), _when(item["end_at"]),
            item["status"], calc.format_minutes(item["planned_minutes"]), calc.format_minutes(item["actual_minutes"]),
            _signed_minutes(item["difference_minutes"]),
        ] for item in self.duty.planned_vs_actual(session, filt)]
        return ReportData(
            REPORT_PLANNED, REPORT_PLANNED, "", "Duty schedules compared with linked actual duty records",
            ["Personnel ID", "Duty type", "Planned start", "Planned end", "Status", "Planned", "Actual", "Difference"],
            rows,
        )

    # --------------------------------------------------------------------- exports
    def default_file_name(self, report: ReportData, extension: str) -> str:
        slug = "".join(ch if ch.isalnum() else "_" for ch in report.report_type).strip("_").lower()
        stamp = now_stored().replace("-", "").replace(":", "").replace("T", "_")
        return f"{slug}_{stamp}.{extension}"

    def export_csv(self, session, report: ReportData, path: str) -> Path:
        self._require(session, Permission.REPORTS_EXPORT)
        target = validation.safe_output_path(path, (".csv",))
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer)
        writer.writerow([csv_safe(report.title)])
        writer.writerow(["Reporting period", csv_safe(report.period_label)])
        writer.writerow(["Data source", csv_safe(report.data_source)])
        writer.writerow(["Generated", now_stored().replace("T", " "), "By", session.username])
        for note in report.notes:
            writer.writerow(["Note", csv_safe(note)])
        writer.writerow([])
        writer.writerow([csv_safe(column) for column in report.columns])
        writer.writerows([[csv_safe(cell) for cell in row] for row in report.rows])
        self._write_file(target, buffer.getvalue().encode("utf-8-sig"))
        self._log_export(session, report, target, "CSV")
        return target

    def export_pdf(self, session, report: ReportData, path: str, password: str = "") -> Path:
        """Write a PDF report. A password, if given, encrypts the file."""
        self._require(session, Permission.REPORTS_EXPORT)
        target = validation.safe_output_path(path, (".pdf",))
        if password and len(password) < _MIN_PDF_PASSWORD:
            raise ValidationError(f"The PDF password must be at least {_MIN_PDF_PASSWORD} characters.")
        buffer = io.BytesIO()
        document = SimpleDocTemplate(
            buffer, pagesize=landscape(A4), leftMargin=14 * mm, rightMargin=14 * mm,
            topMargin=14 * mm, bottomMargin=16 * mm, title=report.title, author=config.APP_SHORT_NAME,
        )
        document.build(self._pdf_story(session, report, document.width),
                       onFirstPage=_pdf_footer, onLaterPages=_pdf_footer)
        payload = _encrypt_pdf(buffer.getvalue(), password) if password else buffer.getvalue()
        self._write_file(target, payload)
        self._log_export(session, report, target, "PDF", protected=bool(password))
        return target

    def _pdf_story(self, session, report: ReportData, width: float) -> list:
        styles = _pdf_styles()
        logo = branding.logo(128)
        logo_data = io.BytesIO()
        logo.save(logo_data, format="PNG")
        heading_style = ParagraphStyle("BrandHeader", fontName="Helvetica-Bold", fontSize=10,
                                       leading=13, textColor=colors.HexColor(branding.GREEN))
        header = Table([[Image(io.BytesIO(logo_data.getvalue()), width=12 * mm,
                               height=12 * mm * logo.height / logo.width),
                         Paragraph(escape(config.APP_NAME), heading_style)]],
                       colWidths=[16 * mm, width - 16 * mm], hAlign="LEFT")
        header.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                                   ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                   ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
                                   ("LINEBELOW", (0, 0), (-1, -1), .6, colors.HexColor(branding.GOLD))]))
        story: list = [
            header, Spacer(1, 8),
            Paragraph(escape(report.title), styles["title"]),
            Paragraph(f"<b>Reporting period:</b> {escape(report.period_label)}", styles["meta"]),
            Paragraph(f"<b>Data source:</b> {escape(report.data_source)}", styles["meta"]),
            Paragraph(f"<b>Generated:</b> {now_stored().replace('T', ' ')} by {escape(session.username)}",
                      styles["meta"]),
        ]
        selected = [f"{label}: {report.filters[key]}" for key, label in
                    (("personnel_code", "Personnel ID"), ("duty_type", "Duty type"), ("source", "Source"))
                    if report.filters.get(key)]
        if selected:
            story.append(Paragraph(f"<b>Filters:</b> {escape('; '.join(selected))}", styles["meta"]))
        story.append(Spacer(1, 6))

        figures = report_figures(report)
        if figures:
            image_width = min(width / len(figures) - 12, 125 * mm)
            cells = [[Paragraph(f"<b>{escape(title)}</b>", styles["meta"]),
                      Image(io.BytesIO(_figure_png(figure)), width=image_width, height=image_width * 0.5)]
                     for title, figure in figures]
            story.append(Table([cells], hAlign="LEFT"))
            story.append(Spacer(1, 6))

        if report.rows:
            story.append(_pdf_table(report, width, styles))
        else:
            story.append(Paragraph("No records match the selected filters.", styles["meta"]))
        story.append(Spacer(1, 8))
        story += [Paragraph(escape(note), styles["note"]) for note in report.notes]
        return story

    def export_blank_questionnaire(self, session, path: str, wellbeing_questions: list[dict], language: str = 'English') -> Path:
        """Printable paper questionnaire using the currently configured wording."""
        self._require(session, Permission.REPORTS_VIEW)
        target = validation.safe_output_path(path, (".pdf",))
        from modules.paper_language import HINDI, validate_language
        validate_language(language)
        if language == HINDI:
            from modules.paper_form_pdf import hindi_blank_questionnaire
            self._write_file(target, hindi_blank_questionnaire(wellbeing_questions))
            self.audit.record(session, "BLANK_QUESTIONNAIRE_EXPORTED", "report", target.name)
            return target
        styles = _pdf_styles()
        buffer = io.BytesIO()
        document = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                                     topMargin=18 * mm, bottomMargin=18 * mm,
                                     title="Wellbeing Questionnaire", author=config.APP_SHORT_NAME)
        story: list = [
            Paragraph("Wellbeing Questionnaire (Paper)", styles["title"]),
            Paragraph("Complete at the end of your shift and hand this form to the Duty Clerk. Circle one "
                      "rating for each question. This is not a medical examination.", styles["body"]),
            Spacer(1, 10),
            Table(
                [["Personnel ID:", "", "Date (YYYY-MM-DD):", "", "Time (HH:MM):", ""]],
                colWidths=[24 * mm, 36 * mm, 34 * mm, 28 * mm, 26 * mm, 26 * mm],
                style=TableStyle([
                    ("FONTSIZE", (0, 0), (-1, -1), 9),
                    ("LINEBELOW", (1, 0), (1, 0), 0.6, _INK),
                    ("LINEBELOW", (3, 0), (3, 0), 0.6, _INK),
                    ("LINEBELOW", (5, 0), (5, 0), 0.6, _INK),
                ]),
            ),
            Spacer(1, 14),
        ]
        for number, question in enumerate(wellbeing_questions, start=1):
            story.append(Paragraph(f"<b>{number}. {escape(question['question_text'])}</b>", styles["body"]))
            story.append(Spacer(1, 4))
            story.append(Table(
                [[f"1 = {question['low_label']}", "1", "2", "3", "4", "5", f"5 = {question['high_label']}"]],
                colWidths=[42 * mm, 12 * mm, 12 * mm, 12 * mm, 12 * mm, 12 * mm, 42 * mm],
                style=TableStyle([
                    ("FONTSIZE", (0, 0), (-1, -1), 9),
                    ("ALIGN", (0, 0), (0, 0), "LEFT"),
                    ("LEFTPADDING", (0, 0), (0, 0), 0),
                    ("ALIGN", (1, 0), (5, 0), "CENTER"),
                    ("BOX", (1, 0), (5, 0), 0.6, _RULE),
                    ("INNERGRID", (1, 0), (5, 0), 0.6, _RULE),
                    ("ALIGN", (6, 0), (6, 0), "RIGHT"),
                ]),
            ))
            story.append(Spacer(1, 12))
        story += [
            Paragraph("<b>Comments (optional).</b> Do not write locations, routes or operational details.",
                      styles["body"]),
            Spacer(1, 6),
            Table([[""], [""], [""]], colWidths=[174 * mm], rowHeights=[9 * mm] * 3,
                  style=TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.6, _RULE)])),
            Spacer(1, 14),
            Paragraph("<b>For Duty Clerk use.</b> Entered by: ____________________  Date: ______________",
                      styles["body"]),
        ]
        document.build(story)
        self._write_file(target, buffer.getvalue())
        self.audit.record(session, "BLANK_QUESTIONNAIRE_EXPORTED", "report", target.name)
        return target

    @staticmethod
    def _write_file(target: Path, payload: bytes) -> None:
        temp_path = target.with_name(f"{target.name}.{secrets.token_hex(4)}.part")
        try:
            temp_path.write_bytes(payload)
            os.replace(temp_path, target)
        except OSError:
            raise AppError(
                "The file could not be saved. It may be open in another program, or the folder may be read-only."
            ) from None
        finally:
            temp_path.unlink(missing_ok=True)

    def _log_export(self, session, report: ReportData, target: Path, file_format: str, protected: bool = False) -> None:
        with self.db.transaction():
            self.db.execute(
                "INSERT INTO reports (report_type, period_label, filters_json, file_format, file_name, row_count, "
                "generated_by, generated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (report.report_type, report.period_label, json.dumps(report.filters), file_format, target.name,
                 len(report.rows), session.user_id, now_stored()),
            )
            self.audit.record(session, "REPORT_EXPORTED", "report", target.name,
                              details=f"{report.report_type}, {file_format}, {len(report.rows)} row(s), "
                                      f"period {report.period_label}, password protected: {_yes(protected)}")

    def history(self, session, limit: int = 100) -> list[dict]:
        self._require(session, Permission.REPORTS_VIEW)
        rows = self.db.query(
            "SELECT r.*, u.username FROM reports r LEFT JOIN users u ON u.id = r.generated_by "
            "ORDER BY r.id DESC LIMIT ?", (limit,))
        return [dict(row) for row in rows]


# ------------------------------------------------------------------------ PDF helpers
def _encrypt_pdf(pdf_bytes: bytes, password: str) -> bytes:
    """Apply standard AES-256 PDF encryption.

    ReportLab's own 256-bit option writes a non-standard key entry that some readers
    reject, so encryption is applied afterwards with pypdf.
    """
    writer = PdfWriter(clone_from=io.BytesIO(pdf_bytes))
    writer.encrypt(user_password=password, algorithm="AES-256")
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def _pdf_styles() -> dict[str, ParagraphStyle]:
    return {
        "title": ParagraphStyle("title", fontName="Helvetica-Bold", fontSize=16, leading=20, textColor=_INK, spaceAfter=6),
        "meta": ParagraphStyle("meta", fontName="Helvetica", fontSize=9, leading=12, textColor=_MUTED),
        "body": ParagraphStyle("body", fontName="Helvetica", fontSize=10, leading=14, textColor=_INK),
        "note": ParagraphStyle("note", fontName="Helvetica-Oblique", fontSize=8, leading=10.5, textColor=_MUTED, spaceAfter=3),
        "cell": ParagraphStyle("cell", fontName="Helvetica", fontSize=7.5, leading=9.5, textColor=_INK),
        "head": ParagraphStyle("head", fontName="Helvetica-Bold", fontSize=7.5, leading=9.5, textColor=colors.white),
    }


def _pdf_table(report: ReportData, width: float, styles) -> Table:
    data = [[Paragraph(escape(column), styles["head"]) for column in report.columns]]
    for row in report.rows:
        data.append([Paragraph(escape(str(cell)), styles["cell"]) for cell in row])
    # Every column fits its longest heading word, so headings never break mid-word. The remaining
    # width follows content length, capped so one long column cannot dominate.
    floors, weights = [], []
    for index, column in enumerate(report.columns):
        floors.append(max(stringWidth(word, "Helvetica-Bold", 7.5) for word in column.split()) + 10)
        longest = max((len(str(row[index])) for row in report.rows[:300]), default=0)
        weights.append(min(max(longest, 4), 40))
    spare = max(0, width - sum(floors))
    total = sum(weights)
    table = Table(data, colWidths=[floor + spare * weight / total for floor, weight in zip(floors, weights)],
                  repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), _INK),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, _ZEBRA]),
        ("LINEBELOW", (0, 0), (-1, -1), 0.25, _RULE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    return table


def _pdf_footer(canvas, document) -> None:
    canvas.saveState()
    canvas.setFont("Helvetica", 7.5)
    canvas.setFillColor(_MUTED)
    canvas.drawString(document.leftMargin, 9 * mm,
                      "CONFIDENTIAL - handle as personnel data. Academic prototype using fictional data.")
    canvas.drawRightString(document.pagesize[0] - document.rightMargin, 9 * mm, f"Page {canvas.getPageNumber()}")
    canvas.restoreState()


def _figure_png(figure) -> bytes:
    buffer = io.BytesIO()
    figure.savefig(buffer, format="png", dpi=160)
    return buffer.getvalue()


def report_figures(report: ReportData) -> list[tuple]:
    """Up to two (title, figure) pairs that illustrate a report, for screens and PDFs alike."""
    data = report.chart_data
    candidates = []
    if "weekly_hours" in data:
        candidates.append(("Weekly duty hours", charts.weekly_hours_chart(data["weekly_hours"])))
    if "rest_values" in data:
        candidates.append(("Rest intervals between duties",
                           charts.rest_distribution_chart(data["rest_values"], data.get("rest_threshold"))))
    if "ratings" in data:
        candidates.append(("Wellbeing trend (weekly mean)", charts.wellbeing_trend_chart(data["ratings"])))
        candidates.append(("Fatigue and stress ratings (weekly mean)", charts.fatigue_stress_chart(data["ratings"])))
    return [pair for pair in candidates if pair[1] is not None][:2]
