"""Combined response history from both sources: review, correct and delete."""
from __future__ import annotations

import customtkinter as ctk

from authentication.permissions import Permission
from modules import calculations as calc
from modules.wellbeing import SOURCE_PAPER
from ui import theme
from ui.base_screen import Screen
from ui.components import (
    ALL, Column, DataTable, DateField, Dialog, FilterBar, add_hint, card, entry, field, fmt_datetime, fmt_yes, label,
    option_menu, primary_button, rating_selector, secondary_button, set_entry, text_box, wrapping_label,
)


class CorrectionDialog(Dialog):
    def __init__(self, parent, screen, row: dict):
        super().__init__(parent, f"Correct paper entry for {row['personnel_code']}", width=500)
        self.screen = screen
        self.row = row
        timing = ctk.CTkFrame(self.content, fg_color="transparent")
        timing.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        block = field(timing, "Questionnaire date")
        block.pack(side="left", padx=(0, 12))
        self.date = DateField(block, row["submitted_at"][:10], width=150)
        self.date.pack()
        block = field(timing, "Time")
        block.pack(side="left")
        self.time = entry(block, "HH:MM", width=80)
        self.time.pack()
        set_entry(self.time, row["submitted_at"][11:16])

        self.selectors = {}
        questions = ctk.CTkFrame(self.content, fg_color="transparent")
        questions.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        questions.grid_columnconfigure(0, weight=1)
        for index, question in enumerate(screen.services.wellbeing.questions()):
            label(questions, question["question_text"], theme.F_BODY, anchor="w", wraplength=270, justify="left",
                  ).grid(row=index, column=0, sticky="w", pady=3)
            selector = rating_selector(questions)
            selector.grid(row=index, column=1, sticky="e", pady=3)
            selector.set(str(row[question["key"]]))
            self.selectors[question["key"]] = selector

        block = field(self.content, "Comments")
        block.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        self.comments = text_box(block, height=48)
        self.comments.pack(fill="x")
        self.comments.insert("1.0", row["comments"])

        block = field(self.content, "Reason for correction (required)")
        block.grid(row=3, column=0, sticky="ew")
        self.reason = entry(block, "For example: typed the wrong rating")
        self.reason.pack(fill="x")
        add_hint(block, "Your name, the reason and the old and new values are written to the audit log.", 480)

        self.save_button = primary_button(self.actions, "Save correction", self.save, width=140)
        self.save_button.pack(side="right")
        secondary_button(self.actions, "Cancel", self.close, width=90).pack(side="right", padx=(0, 8))

    def save(self) -> None:
        screen = self.screen
        ratings = {key: selector.get() or None for key, selector in self.selectors.items()}
        if self.attempt(lambda: screen.services.wellbeing.correct_paper(
                screen.session, self.row["id"], self.date.get(), self.time.get(), ratings,
                self.comments.get("1.0", "end").strip(), self.reason.get())):
            self.close()
            screen.refresh()
            screen.banner.show("success", "Correction saved and recorded in the audit log.")


class DeleteDialog(Dialog):
    def __init__(self, parent, screen, row: dict):
        super().__init__(parent, "Delete paper entry", width=420)
        self.screen = screen
        self.row = row
        self.banner.show("warning", f"This permanently removes the {fmt_datetime(row['submitted_at'])} entry for "
                                    f"{row['personnel_code']}.")
        block = field(self.content, "Reason for deletion (required)")
        block.grid(row=0, column=0, sticky="ew")
        self.reason = entry(block, "For example: entered for the wrong person")
        self.reason.pack(fill="x")
        self.delete_button = ctk.CTkButton(self.actions, text="Delete entry", command=self.delete, width=120,
                                           fg_color=theme.DANGER, hover_color=theme.DANGER_HOVER, text_color="#ffffff",
                                           font=theme.F_LABEL, height=theme.CONTROL_HEIGHT, corner_radius=theme.CORNER)
        self.delete_button.pack(side="right")
        secondary_button(self.actions, "Cancel", self.close, width=90).pack(side="right", padx=(0, 8))

    def delete(self) -> None:
        screen = self.screen
        if self.attempt(lambda: screen.services.wellbeing.delete_paper(screen.session, self.row["id"], self.reason.get())):
            self.close()
            screen.refresh()
            screen.banner.show("success", "Entry deleted and recorded in the audit log.")


class WellbeingScreen(Screen):
    title = "Wellbeing History"
    subtitle = "Self-reported ratings from Google Forms and paper. Not a medical examination."

    def build(self) -> None:
        self.filter_bar = FilterBar(self.body, self.app, self.refresh, source=True)
        self.filter_bar.pack(fill="x", pady=(0, 10))
        extras = ctk.CTkFrame(self.filter_bar, fg_color="transparent")
        extras.pack(fill="x", padx=12, pady=(0, 10))
        label(extras, "Review", theme.F_LABEL, theme.INK_SECONDARY).pack(side="left", padx=(0, 8))
        self.review_menu = option_menu(extras, [ALL, "Pending", "Reviewed"], command=lambda _v: self.refresh(), width=120)
        self.review_menu.pack(side="left")
        self.duplicates_only = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(extras, text="Possible duplicates only", variable=self.duplicates_only, font=theme.F_BODY,
                        text_color=theme.INK, command=self.refresh, checkbox_width=18, checkbox_height=18,
                        corner_radius=4).pack(side="left", padx=14)

        holder = card(self.body)
        holder.pack(fill="both", expand=True)
        self.table = DataTable(holder, [
            Column("personnel_code", "Personnel ID", 94), Column("submitted_at", "Submitted", 118, fmt=fmt_datetime),
            Column("source", "Source", 88), Column("sleep", "Sleep", 50, "center"), Column("fatigue", "Fatigue", 58, "center"),
            Column("stress", "Stress", 52, "center"), Column("energy", "Energy", 56, "center"),
            Column("wellbeing", "Wellbeing", 70, "center"), Column("concern", "Concern (0-4)", 92, "center", fmt=lambda v: f"{v:.1f}"),
            Column("possible_duplicate", "Possible dup.", 88, fmt=fmt_yes), Column("review_status", "Review", 66),
            Column("corrected_by_name", "Corrected by", 88, stretch=True),
        ], height=5, selectmode="extended", on_select=self._selection_changed,
            empty_text="No responses match this selection.")
        self.table.pack(fill="both", expand=True, padx=8, pady=(8, 2))

        self.details = wrapping_label(holder)
        self.details.pack(fill="x", padx=14)

        actions = ctk.CTkFrame(holder, fg_color="transparent")
        actions.pack(fill="x", padx=8, pady=(4, 8))
        self.review_button = self.correct_button = self.delete_button = None
        if self.can(Permission.WELLBEING_REVIEW):
            self.review_button = primary_button(actions, "Mark reviewed", self.mark_reviewed, width=130)
            self.review_button.pack(side="left", padx=(0, 8))
        if self.can(Permission.WELLBEING_CORRECT):
            self.correct_button = secondary_button(actions, "Correct paper entry", self.open_correct, width=150)
            self.correct_button.pack(side="left", padx=(0, 8))
            self.delete_button = secondary_button(actions, "Delete paper entry", self.open_delete, width=140)
            self.delete_button.pack(side="left")
        self.count_label = label(actions, "", theme.F_SMALL, theme.INK_MUTED)
        self.count_label.pack(side="right")
        self._selection_changed()

    def on_show(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        filt = self.safe(self.filter_bar.get_filter)
        if filt is None:
            return
        review = "" if self.review_menu.get() == ALL else self.review_menu.get()
        rows = self.safe(lambda: self.services.wellbeing.list(self.session, filt, review, self.duplicates_only.get()), default=[])
        for row in rows:
            row["_tag"] = "flag" if row["possible_duplicate"] else None
        self.table.set_rows(rows)
        self.count_label.configure(text=f"{len(rows)} response(s). Average reported concern: "
                                        f"{sum(row['concern'] for row in rows) / len(rows):.1f}" if rows else "0 responses")

    def _selection_changed(self) -> None:
        chosen = self.table.selected_all()
        single_paper = len(chosen) == 1 and chosen[0]["source"] == SOURCE_PAPER
        if self.review_button is not None:
            self.review_button.configure(state="normal" if chosen else "disabled")
        if self.correct_button is not None:
            self.correct_button.configure(state="normal" if single_paper else "disabled")
            self.delete_button.configure(state="normal" if single_paper else "disabled")
        if len(chosen) == 1:
            row = chosen[0]
            parts = [f"Comments: {row['comments'] or 'none'}."]
            parts.append(f"Entered by {row['entered_by_name'] or 'system'}.")
            if row["corrected_by_name"]:
                parts.append(f"Corrected by {row['corrected_by_name']} on {fmt_datetime(row['corrected_at'])}: "
                             f"{row['correction_reason']}.")
            parts.append(f"Summary band: {self._band(row['concern'])}.")
            self.details.set_text(" ".join(parts))
        else:
            self.details.set_text("")

    def _band(self, score: float) -> str:
        settings = self.services.settings
        return calc.concern_band(score, settings.get("concern_moderate_from"), settings.get("concern_higher_from"))

    def mark_reviewed(self) -> None:
        chosen = self.table.selected_all()
        if chosen:
            count = self.safe(lambda: self.services.wellbeing.mark_reviewed(self.session, [row["id"] for row in chosen]))
            self.refresh()
            if count:
                self.banner.show("success", f"{count} response(s) marked as reviewed.")

    def open_correct(self) -> None:
        if row := self.table.selected():
            CorrectionDialog(self, self, row)

    def open_delete(self) -> None:
        if row := self.table.selected():
            DeleteDialog(self, self, row)
