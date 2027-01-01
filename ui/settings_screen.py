"""Application settings: security, thresholds, lists, questionnaire wording, demo data."""
from __future__ import annotations

import customtkinter as ctk

from core import config
from modules.settings import SETTING_DEFS
from ui import theme
from ui.base_screen import Screen
from ui.components import (
    add_hint, confirm, entry, field, label, primary_button, secondary_button, set_entry, tab_view, text_box,
)

GROUPS = {
    "Security": ("session_timeout_minutes", "max_failed_logins", "lockout_minutes"),
    "Duty thresholds": ("long_duty_threshold_hours", "min_rest_threshold_hours", "repeat_indicator_count"),
    "Wellbeing analysis": ("high_fatigue_rating", "concern_moderate_from", "concern_higher_from"),
    "Lists": ("duty_types", "approved_duty_areas"),
}
GROUP_NOTES = {
    "Duty thresholds": "This application does not define official duty rules. Enter only values approved by your "
                       "authority. Leave blank to keep the indicators switched off.",
    "Wellbeing analysis": "These values only group self-reported ratings into summary bands. They are not clinical "
                          "measures. Defaults are illustrative, and should be reviewed before real use.",
}


class SettingsScreen(Screen):
    title = "Application Settings"
    subtitle = "Security, thresholds, lists and questionnaire wording"

    def build(self) -> None:
        self.inputs: dict[str, object] = {}
        self.question_inputs: dict[str, tuple] = {}
        names = [*GROUPS, "Questionnaire", "Demo data"]
        self.tabs = tab_view(self.body, names)
        self.tabs.pack(fill="both", expand=True)
        self.save_buttons = {}
        for name, keys in GROUPS.items():
            self._build_group(self.tabs.tab(name), name, keys)
        self._build_questions(self.tabs.tab("Questionnaire"))
        self._build_demo(self.tabs.tab("Demo data"))

    def _build_group(self, parent, name: str, keys: tuple) -> None:
        holder = ctk.CTkFrame(parent, fg_color="transparent")
        holder.pack(fill="both", expand=True, padx=8, pady=4)
        if name in GROUP_NOTES:
            label(holder, GROUP_NOTES[name], theme.F_BODY, theme.INK_SECONDARY, anchor="w", justify="left",
                  wraplength=860).pack(fill="x", pady=(0, 12))
        for key in keys:
            definition = SETTING_DEFS[key]
            block = field(holder, definition.label)
            block.pack(fill="x", pady=(0, 12), anchor="w")
            if definition.kind == "list":
                widget = text_box(block, height=110, width=420)
                widget.pack(anchor="w")
            else:
                widget = entry(block, width=180)
                widget.pack(anchor="w")
            if definition.help:
                add_hint(block, definition.help, 760)
            self.inputs[key] = widget
        button = primary_button(holder, "Save changes", lambda n=name: self.save_group(n), width=130)
        button.pack(anchor="w", pady=(4, 0))
        self.save_buttons[name] = button

    def _build_questions(self, parent) -> None:
        scroll = ctk.CTkScrollableFrame(parent, fg_color=theme.CARD, corner_radius=0)
        scroll.pack(fill="both", expand=True)
        scroll.grid_columnconfigure(0, weight=1)
        label(scroll, "Wording shown on the paper form and on this application's entry screen. Update the Google "
                      "Form and the column names on the sync screen as well, to keep them matched.",
              theme.F_BODY, theme.INK_SECONDARY, anchor="w", justify="left", wraplength=860,
              ).grid(row=0, column=0, columnspan=3, sticky="ew", padx=4, pady=(0, 8))
        for row, question in enumerate(self.services.wellbeing.questions(), start=1):
            first = field(scroll, f"Question {row}")
            first.grid(row=row, column=0, sticky="ew", padx=(4, 8), pady=(0, 8))
            text = entry(first)
            text.pack(fill="x")
            low_block = field(scroll, "Rating 1 means")
            low_block.grid(row=row, column=1, padx=(0, 8), pady=(0, 8))
            low = entry(low_block, width=130)
            low.pack()
            high_block = field(scroll, "Rating 5 means")
            high_block.grid(row=row, column=2, padx=(0, 4), pady=(0, 8))
            high = entry(high_block, width=130)
            high.pack()
            self.question_inputs[question["key"]] = (text, low, high)
        self.save_questions_button = primary_button(parent, "Save wording", self.save_questions, width=130)
        self.save_questions_button.pack(anchor="w", padx=4, pady=(6, 0))

    def _build_demo(self, parent) -> None:
        holder = ctk.CTkFrame(parent, fg_color="transparent")
        holder.pack(fill="both", expand=True, padx=8, pady=8)
        label(holder, "Fictional demonstration data", theme.F_H3, anchor="w").pack(fill="x")
        label(holder, "Adds fictional personnel, duty schedules and records, and wellbeing responses from both sources. "
                      "It also sets example thresholds (12 hours long duty, 8 hours minimum rest) if none are set. These "
                      "are demonstration values, not official rules. Available only while no personnel exist.",
              theme.F_BODY, theme.INK_SECONDARY, anchor="w", justify="left", wraplength=860).pack(fill="x", pady=(2, 10))
        self.demo_button = secondary_button(holder, "Load fictional demo data", self.load_demo, width=200)
        self.demo_button.pack(anchor="w")
        label(holder, "Data folder", theme.F_H3, anchor="w").pack(fill="x", pady=(22, 0))
        label(holder, str(config.data_dir()), theme.F_SMALL, theme.INK_SECONDARY, anchor="w", justify="left",
              wraplength=860).pack(fill="x")
        label(holder, config.PROTOTYPE_NOTICE, theme.F_SMALL, theme.INK_MUTED, anchor="w", justify="left",
              wraplength=860).pack(fill="x", pady=(16, 0))

    # ----------------------------------------------------------------------- loading
    def on_show(self) -> None:
        settings = self.services.settings
        for key, widget in self.inputs.items():
            value = settings.get(key)
            if SETTING_DEFS[key].kind == "list":
                widget.delete("1.0", "end")
                widget.insert("1.0", "\n".join(value))
            else:
                set_entry(widget, "" if value is None else f"{value:g}" if isinstance(value, float) else value)
        for question in self.services.wellbeing.questions():
            text, low, high = self.question_inputs[question["key"]]
            set_entry(text, question["question_text"])
            set_entry(low, question["low_label"])
            set_entry(high, question["high_label"])
        self.demo_button.configure(state="normal" if self.services.demo.can_load() else "disabled")

    # ------------------------------------------------------------------------ saving
    def save_group(self, name: str) -> None:
        values = {}
        for key in GROUPS[name]:
            widget = self.inputs[key]
            values[key] = widget.get("1.0", "end") if SETTING_DEFS[key].kind == "list" else widget.get()
        changed = self.safe(lambda: self.services.settings.update(self.session, values))
        if changed is None:
            return
        self.banner.show("success" if changed else "info", "Settings saved." if changed else "Nothing had changed.")
        if changed:
            self.app.invalidate_screens(keep="settings")
            if "session_timeout_minutes" in changed:
                self.session.timeout_seconds = self.services.settings.get("session_timeout_minutes") * 60
        self.on_show()

    def save_questions(self) -> None:
        def apply() -> bool:
            for key, (text, low, high) in self.question_inputs.items():
                self.services.wellbeing.update_question(self.session, key, text.get(), low.get(), high.get())
            return True

        self.safe(apply, "Questionnaire wording saved.")

    def load_demo(self) -> None:
        if not confirm("Load demo data", "Add fictional demonstration data to this empty database?"):
            return
        counts = self.safe(lambda: self.services.demo.load(self.session))
        if counts:
            self.app.invalidate_screens(keep="settings")
            self.on_show()
            self.banner.show("success", f"Demo data loaded: {counts['personnel']} personnel, {counts['duty_records']} duty "
                                        f"records, {counts['schedules']} schedules, {counts['responses']} responses.")
