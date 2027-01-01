"""Generate, view and export reports."""
from __future__ import annotations

import customtkinter as ctk

from authentication.permissions import Permission
from core import config
from modules import reports as report_module
from ui import theme
from ui.base_screen import Screen
from ui.components import (
    ChartPanel, Column, DataTable, Dialog, FilterBar, add_hint, ask_save_path, entry, field, fmt_datetime, label,
    option_menu, primary_button, secondary_button, tab_view, wrapping_label,
)


class PdfOptionsDialog(Dialog):
    """Asks for an optional password before choosing where to save the PDF."""

    def __init__(self, parent, screen):
        super().__init__(parent, "Export PDF", width=400)
        self.screen = screen
        block = field(self.content, "Password (optional)")
        block.grid(row=0, column=0, sticky="ew")
        self.password = entry(block, show="•")
        self.password.pack(fill="x")
        add_hint(block, "At least 8 characters. Anyone opening the file will need it. Reports hold personnel "
                        "data, so a password is recommended.", 380)
        self.export_button = primary_button(self.actions, "Choose location", self.export, width=130)
        self.export_button.pack(side="right")
        secondary_button(self.actions, "Cancel", self.close, width=90).pack(side="right", padx=(0, 8))

    def export(self) -> None:
        password = self.password.get()
        screen = self.screen
        report = screen.report
        self.grab_release()
        path = ask_save_path(title="Export PDF", defaultextension=".pdf", initialdir=str(config.exports_dir()),
                             initialfile=screen.services.reports.default_file_name(report, "pdf"),
                             filetypes=[("PDF files", "*.pdf")], parent=self)
        if not path:
            self.grab_set()
            return
        if self.attempt(lambda: screen.services.reports.export_pdf(screen.session, report, path, password)):
            self.close()
            screen.refresh_history()
            screen.banner.show("success", f"PDF report saved as {path.rsplit('/', 1)[-1]}.")
        else:
            self.grab_set()


class ReportsScreen(Screen):
    title = "Reports & Charts"
    subtitle = "Choose a report and filters, generate it, then export it if needed"

    def build(self) -> None:
        self.report = None
        self.filter_bar = FilterBar(self.body, self.app, self.generate, duty_types=True, source=True)
        self.filter_bar.apply_button.configure(text="Generate", width=92)
        self.filter_bar.pack(fill="x", pady=(0, 10))
        options = ctk.CTkFrame(self.filter_bar, fg_color="transparent")
        options.pack(fill="x", padx=12, pady=(0, 10))
        label(options, "Report", theme.F_LABEL, theme.INK_SECONDARY).pack(side="left", padx=(0, 8))
        self.report_menu = option_menu(options, list(report_module.REPORT_TYPES), width=300)
        self.report_menu.pack(side="left")
        self.csv_button = self.pdf_button = None
        if self.can(Permission.REPORTS_EXPORT):
            self.pdf_button = secondary_button(options, "Export PDF", self.export_pdf, width=100)
            self.pdf_button.pack(side="right")
            self.csv_button = secondary_button(options, "Export CSV", self.export_csv, width=100)
            self.csv_button.pack(side="right", padx=(0, 8))

        self.info = wrapping_label(self.body)
        self.info.pack(fill="x", pady=(0, 6))

        self.tabs = tab_view(self.body, ["Table", "Charts", "Export history"])
        self.tabs.pack(fill="both", expand=True)
        self.table_holder = self.tabs.tab("Table")
        self.table = None

        chart_tab = self.tabs.tab("Charts")
        chart_tab.grid_columnconfigure((0, 1), weight=1, uniform="chart")
        chart_tab.grid_rowconfigure(0, weight=1)
        self.chart_panels = [ChartPanel(chart_tab, "Chart", height=240, empty_text="No chart for this report and selection."),
                             ChartPanel(chart_tab, "Chart", height=240, empty_text="No second chart for this report.")]
        self.chart_panels[0].grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        self.chart_panels[1].grid(row=0, column=1, sticky="nsew", padx=(5, 0))

        self.history = DataTable(self.tabs.tab("Export history"), [
            Column("generated_at", "When", 130, fmt=fmt_datetime), Column("report_type", "Report", 240),
            Column("period_label", "Period", 180), Column("file_format", "Format", 70),
            Column("row_count", "Rows", 60, "center"), Column("username", "By", 100),
            Column("file_name", "File", 280, stretch=True),
        ], height=5, empty_text="No reports have been exported yet.")
        self.history.pack(fill="both", expand=True)
        self._set_export_state()

    def on_show(self) -> None:
        self.refresh_history()
        self.generate()

    def _set_export_state(self) -> None:
        state = "normal" if self.report else "disabled"
        if self.csv_button is not None:
            self.csv_button.configure(state=state)
            self.pdf_button.configure(state=state)

    def refresh_history(self) -> None:
        self.history.set_rows(self.safe(lambda: self.services.reports.history(self.session), default=[]))

    def generate(self) -> None:
        self.banner.hide()
        filt = self.safe(self.filter_bar.get_filter)
        if filt is None:
            return
        report = self.safe(lambda: self.services.reports.build(self.session, self.report_menu.get(), filt))
        self.report = report
        self._set_export_state()
        if report is None:
            return
        self.info.set_text(f"Reporting period: {report.period_label}.  Data source: {report.data_source}.  "
                                 f"{len(report.rows)} row(s).\n{' '.join(report.notes)}")
        self._show_table(report)
        figures = report_module.report_figures(report)
        for index, panel in enumerate(self.chart_panels):
            title, figure = figures[index] if index < len(figures) else ("Chart", None)
            panel.title_label.configure(text=title)
            panel.show(figure)

    def _show_table(self, report) -> None:
        """The columns differ per report, so the table is rebuilt."""
        if self.table is not None:
            self.table.destroy()
        columns = []
        for index, title in enumerate(report.columns):
            longest = max((len(str(row[index])) for row in report.rows[:300]), default=0)
            width = min(340, max(len(title) * 8 + 14, longest * 7 + 16))
            columns.append(Column(f"c{index}", title, width, stretch=index == len(report.columns) - 1))
        self.table = DataTable(self.table_holder, columns, height=5, empty_text="No records match the selected filters.")
        self.table.pack(fill="both", expand=True)
        self.table.set_rows([{f"c{index}": cell for index, cell in enumerate(row)} for row in report.rows])

    def export_csv(self) -> None:
        if not self.report:
            return
        path = ask_save_path(title="Export CSV", defaultextension=".csv", initialdir=str(config.exports_dir()),
                             initialfile=self.services.reports.default_file_name(self.report, "csv"),
                             filetypes=[("CSV files", "*.csv")])
        if path and self.safe(lambda: self.services.reports.export_csv(self.session, self.report, path)):
            self.refresh_history()
            self.banner.show("success", f"CSV report saved as {path.rsplit('/', 1)[-1]}. CSV files are not encrypted, "
                                        "so store them securely.")

    def export_pdf(self) -> None:
        if self.report:
            PdfOptionsDialog(self, self)
