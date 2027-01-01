"""Main dashboard: headline figures, charts and recent activity."""
from __future__ import annotations

import customtkinter as ctk

from authentication.permissions import Permission
from modules import calculations as calc
from modules import charts
from modules.filters import ReportFilter
from ui import theme
from ui.branding import DashboardStatTile, WelcomeBanner
from ui.base_screen import Screen
from ui.components import ChartPanel, Column, DataTable, FilterBar, card, fmt_datetime, label


class DashboardScreen(Screen):
    title = "Welfare Command Centre"
    subtitle = "Personnel Welfare & Duty Recovery Monitoring"
    scrollable = True

    def build(self) -> None:
        self.welcome = WelcomeBanner(self.body, self.app)
        self.welcome.pack(fill="x", padx=10, pady=(0, 12))
        tiles = ctk.CTkFrame(self.body, fg_color="transparent")
        tiles.pack(fill="x", padx=10, pady=(0, 10))
        self.tiles = {}
        definitions = (("personnel", "Personnel"), ("duty_records", "Duty records"), ("responses", "Responses"),
                       ("online", "Online imported"), ("paper", "Paper entered"), ("average_duty", "Average duty"),
                       ("rest", "Average rest"))
        icons = ("\ue716", "\ue823", "\ue70f", "\ue895", "\ue8a5", "\ue787", "\ue916")
        for index, (key, title) in enumerate(definitions):
            tile = DashboardStatTile(tiles, title, icons[index])
            self.tiles[key] = tile
        self._tile_columns = 0

        def layout_tiles(event):
            columns = 7 if event.width / tiles._get_widget_scaling() >= 1120 else 4
            if columns == self._tile_columns:
                return
            self._tile_columns = columns
            for column in range(7):
                tiles.grid_columnconfigure(column, weight=1 if column < columns else 0,
                                           uniform="tile" if column < columns else "")
            for index, tile in enumerate(self.tiles.values()):
                tile.grid(row=index // columns, column=index % columns, sticky="nsew",
                          padx=(0 if index % columns == 0 else 8, 0), pady=(0, 8))
        tiles.bind("<Configure>", layout_tiles, add="+")

        self.filter_bar = FilterBar(self.body, self.app, self.refresh_charts, duty_types=True)
        self.filter_bar.pack(fill="x", padx=10, pady=(0, 10))

        grid = ctk.CTkFrame(self.body, fg_color="transparent")
        grid.pack(fill="x", padx=10)
        grid.grid_columnconfigure((0, 1), weight=1, uniform="chart")
        self.chart_hours = ChartPanel(grid, "Weekly duty hours", empty_text="No duty records for this selection.")
        self.chart_rest = ChartPanel(grid, "Rest intervals between duties", empty_text="At least two duties are needed to show rest intervals.")
        self.chart_wellbeing = ChartPanel(grid, "Wellbeing trend (weekly mean)", empty_text="No questionnaire responses for this selection.")
        self.chart_fatigue = ChartPanel(grid, "Fatigue and stress ratings (weekly mean)", empty_text="No questionnaire responses for this selection.")
        self.chart_source = ChartPanel(grid, "Online and paper responses per week", empty_text="No questionnaire responses for this selection.")
        self.chart_hours.grid(row=0, column=0, sticky="nsew", padx=(0, 5), pady=(0, 10))
        self.chart_rest.grid(row=0, column=1, sticky="nsew", padx=(5, 0), pady=(0, 10))
        self.chart_wellbeing.grid(row=1, column=0, sticky="nsew", padx=(0, 5), pady=(0, 10))
        self.chart_fatigue.grid(row=1, column=1, sticky="nsew", padx=(5, 0), pady=(0, 10))
        self.chart_source.grid(row=2, column=0, sticky="nsew", padx=(0, 5), pady=(0, 10))

        activity = card(grid)
        activity.grid(row=2, column=1, sticky="nsew", padx=(5, 0), pady=(0, 10))
        heading = "Recent activity" if self.can(Permission.AUDIT_VIEW) else "Your recent activity"
        label(activity, heading, theme.F_H3, anchor="w").pack(fill="x", padx=14, pady=(10, 2))
        self.activity_table = DataTable(activity, [
            Column("occurred_at", "When", 118, fmt=fmt_datetime),
            Column("actor_username", "User", 90),
            Column("action", "Action", 200, stretch=True),
            Column("outcome", "Result", 72),
        ], height=7, empty_text="No activity recorded yet.")
        self.activity_table.pack(fill="both", expand=True, padx=10, pady=(0, 10))

    def on_show(self) -> None:
        self.welcome.refresh()
        self._refresh_tiles()
        self.refresh_charts()
        self.activity_table.set_rows(self.safe(lambda: self.services.audit.recent_activity(self.session), default=[]))

    def _refresh_tiles(self) -> None:
        totals = self.safe(lambda: self.services.analysis.dashboard_totals(self.session))
        if totals is None:
            return
        self.totals = totals
        self.tiles["personnel"].set(totals["personnel"], "Active, registered")
        self.tiles["duty_records"].set(totals["duty_records"], f"{totals['long_duties']} long duties")
        self.tiles["responses"].set(totals["responses"], "Both sources")
        self.tiles["online"].set(totals["online"], "Google Form")
        self.tiles["paper"].set(totals["paper"], "Entered by clerks")
        self.tiles["average_duty"].set(calc.format_minutes(totals["average_duty_minutes"]), "Per duty")
        self.tiles["rest"].set(calc.format_minutes(totals["average_rest_minutes"]), f"{totals['short_rests']} short rests")

        thresholds = self.services.analysis.thresholds()
        if not totals["personnel"]:
            advice = ("No personnel records yet. Add personnel on the Personnel screen, or load fictional demo data "
                      "under Settings." if self.can(Permission.SETTINGS_MANAGE)
                      else "No personnel records are available to you yet. Please ask an Administrator to add them.")
            self.banner.show("info", advice)
        elif None in thresholds.values():
            self.banner.show("info", "Long-duty and short-rest indicators stay off until an Administrator enters "
                                     "authorized thresholds under Settings.")
        else:
            self.banner.hide()

    def refresh_charts(self) -> None:
        filt: ReportFilter | None = self.safe(self.filter_bar.get_filter)
        if filt is None:
            return
        if self.banner.kind == "error":
            self.banner.hide()
        analysis = self.services.analysis
        ratings = self.safe(lambda: analysis.weekly_ratings(self.session, filt), default=[])
        hours = self.safe(lambda: analysis.weekly_duty_hours(self.session, filt), default=[])
        sources = self.safe(lambda: analysis.weekly_sources(self.session, filt), default=[])
        rests = self.safe(lambda: analysis.rest_rows(self.session, filt), default=[])
        threshold = analysis.thresholds()["min_rest_threshold_hours"]
        self.chart_hours.show(charts.weekly_hours_chart(hours))
        self.chart_rest.show(charts.rest_distribution_chart([row["rest_minutes"] for row in rests], threshold))
        self.chart_wellbeing.show(charts.wellbeing_trend_chart(ratings))
        self.chart_fatigue.show(charts.fatigue_stress_chart(ratings))
        self.chart_source.show(charts.source_chart(sources))
