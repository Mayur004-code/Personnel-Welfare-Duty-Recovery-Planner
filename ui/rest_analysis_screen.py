"""Combined duty, rest and wellbeing analysis with neutral language."""
from __future__ import annotations

from modules import calculations as calc
from modules import charts
from modules.rest_analysis import DISCLAIMER
from ui import theme
from ui.base_screen import Screen
from ui.components import ChartPanel, Column, DataTable, FilterBar, fmt_datetime, fmt_yes, tab_view, wrapping_label


class RestAnalysisScreen(Screen):
    title = "Rest Interval Analysis"
    subtitle = "Duty and rest patterns alongside self-reported wellbeing"

    def build(self) -> None:
        self.filter_bar = FilterBar(self.body, self.app, self.refresh, duty_types=True)
        self.filter_bar.pack(fill="x", pady=(0, 10))
        self.tabs = tab_view(self.body, ["Personnel summary", "Rest intervals", "Charts"])
        self.tabs.pack(fill="both", expand=True)

        self.summary = DataTable(self.tabs.tab("Personnel summary"), [
            Column("personnel_code", "Personnel ID", 96), Column("unit", "Unit", 96),
            Column("duties", "Duties", 56, "center"), Column("total_minutes", "Total duty", 80, fmt=calc.format_minutes),
            Column("long_duties", "Long", 46, "center"),
            Column("average_rest_minutes", "Avg rest", 72, fmt=calc.format_minutes),
            Column("shortest_rest_minutes", "Shortest", 72, fmt=calc.format_minutes),
            Column("short_rests", "Short", 46, "center"), Column("responses", "Responses", 76, "center"),
            Column("high_fatigue", "High fatigue", 84, "center"), Column("band", "Reported concern", 195),
            Column("indicator_count", "Indicators", 72, "center", stretch=True),
        ], height=5, on_select=self._show_indicators, empty_text="No duty records or responses for this selection.")
        self.summary.pack(fill="both", expand=True)
        self.indicator_text = wrapping_label(self.tabs.tab("Personnel summary"), "Select a person to see their indicators.")
        self.indicator_text.pack(fill="x", pady=(6, 0))

        self.rest_table = DataTable(self.tabs.tab("Rest intervals"), [
            Column("personnel_code", "Personnel ID", 120), Column("unit", "Unit", 130),
            Column("next_start", "Next duty starts", 150, fmt=fmt_datetime), Column("next_duty_type", "Next duty type", 170),
            Column("rest_minutes", "Rest interval", 120, fmt=calc.format_minutes),
            Column("is_short_rest", "Short rest", 100, fmt=fmt_yes, stretch=True),
        ], height=5, empty_text="At least two duties are needed to calculate a rest interval.")
        self.rest_table.pack(fill="both", expand=True)

        chart_tab = self.tabs.tab("Charts")
        chart_tab.grid_columnconfigure((0, 1), weight=1, uniform="chart")
        chart_tab.grid_rowconfigure(0, weight=1)
        self.chart_rest = ChartPanel(chart_tab, "Rest intervals between duties", height=240)
        self.chart_rest.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        self.chart_fatigue = ChartPanel(chart_tab, "Fatigue and stress ratings (weekly mean)", height=240)
        self.chart_fatigue.grid(row=0, column=1, sticky="nsew", padx=(5, 0))

        wrapping_label(self.body, DISCLAIMER, color=theme.INK_MUTED).pack(fill="x", pady=(8, 0))

    def on_show(self) -> None:
        self.refresh()

    def _show_indicators(self) -> None:
        row = self.summary.selected()
        if row:
            self.indicator_text.set_text(
                f"{row['personnel_code']} indicators: {'; '.join(row['indicators']) or 'None'}.")
        else:
            self.indicator_text.set_text("Select a person to see their indicators.")

    def refresh(self) -> None:
        filt = self.safe(self.filter_bar.get_filter)
        if filt is None:
            return
        analysis = self.services.analysis
        thresholds = analysis.thresholds()
        if None in thresholds.values():
            self.banner.show("info", "Thresholds are not configured, so long-duty and short-rest counts stay at zero. "
                                     "An Administrator can enter authorized values under Settings.")
        else:
            self.banner.show("info", f"Thresholds in use: long duty at {thresholds['long_duty_threshold_hours']:g} h or more; "
                                     f"short rest under {thresholds['min_rest_threshold_hours']:g} h. Set by an Administrator.")
        summary = self.safe(lambda: analysis.personnel_summary(self.session, filt), default=[])
        for row in summary:
            row["indicator_count"] = len(row["indicators"])
            row["_tag"] = "flag" if row["indicators"] else None
        self.summary.set_rows(summary)
        rests = self.safe(lambda: analysis.rest_rows(self.session, filt), default=[])
        for row in rests:
            row["_tag"] = "flag" if row["is_short_rest"] else None
        self.rest_table.set_rows(rests)
        ratings = self.safe(lambda: analysis.weekly_ratings(self.session, filt), default=[])
        self.chart_rest.show(charts.rest_distribution_chart([row["rest_minutes"] for row in rests],
                                                            thresholds["min_rest_threshold_hours"]))
        self.chart_fatigue.show(charts.fatigue_stress_chart(ratings))
