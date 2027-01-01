"""Fast entry of printed questionnaires by the Duty Clerk."""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from datetime import datetime

import customtkinter as ctk

from authentication.permissions import Permission
from core.errors import AppError, PossibleDuplicate
from core import config
from modules.filters import ReportFilter
from modules.paper_language import ENGLISH, HINDI, LANGUAGES, TEXT, hindi_font_family, localized_questions, validate_language
from ui import theme
from ui.base_screen import Screen
from ui.components import (
    Column, DataTable, DateField, PersonnelPicker, add_hint, ask_save_path, card, confirm, entry, field, fmt_datetime,
    label, option_menu, primary_button, rating_selector, secondary_button, set_entry, text_box,
)


class PaperPersonnelPicker(PersonnelPicker):
    """Localize only this form's picker messages; other screens keep their wording."""
    def __init__(self, parent, app, screen, **kwargs):
        self.screen = screen
        super().__init__(parent, app, **kwargs)

    def _lookup(self):
        super()._lookup()
        if self.screen.language == HINDI:
            if not self.get():
                text = self.screen._text('picker_hint')
            elif self.found:
                text = '✓ ' + (' · '.join(p for p in (self.found['rank'], self.found['unit']) if p)
                               or self.screen._text('found'))
            elif 'inactive' in self.status.cget('text'):
                text = self.screen._text('inactive')
            else:
                text = self.screen._text('not_found')
            self.status.configure(text=text, font=self.screen._font(theme.F_SMALL))


class PaperEntryScreen(Screen):
    title = "Paper Questionnaire Entry"
    subtitle = "Enter completed paper forms. The source is saved as Paper."

    def build(self) -> None:
        self.language = ENGLISH
        self.hindi_font = hindi_font_family(tkfont.families(self))
        self._field_labels = {}
        self.question_labels = {}
        self.scale_labels = {}
        self.selectors: dict[str, ctk.CTkSegmentedButton] = {}
        self.body.grid_columnconfigure(0, weight=3, uniform="paper")
        self.body.grid_columnconfigure(1, weight=2, uniform="paper")
        self.body.grid_rowconfigure(0, weight=1)

        form = card(self.body)
        form.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        inner = ctk.CTkScrollableFrame(form, fg_color=theme.CARD, corner_radius=0)
        inner.pack(fill="both", expand=True, padx=4, pady=4)

        language_row = ctk.CTkFrame(inner, fg_color='transparent')
        language_row.pack(fill='x', padx=12, pady=(8, 0))
        label(language_row, 'Language / भाषा', (self.hindi_font, 13, 'bold'), anchor='w').pack(side='left', padx=(0, 10))
        self.language_menu = option_menu(language_row, list(LANGUAGES), command=self.set_language, width=180)
        self.language_menu.configure(font=(self.hindi_font, 14), dropdown_font=(self.hindi_font, 14))
        self.language_menu.pack(side='left')
        self.language_menu.set(ENGLISH)

        top = ctk.CTkFrame(inner, fg_color="transparent")
        top.pack(fill="x", padx=12, pady=(8, 8))
        block = self._field(top, 'personnel')
        block.pack(side="left", padx=(0, 12), anchor="n")
        self.person = PaperPersonnelPicker(block, self.app, self, width=250)
        self.person.pack()
        block = self._field(top, 'date')
        block.pack(side="left", padx=(0, 12), anchor="n")
        self.date = DateField(block, width=150)
        self.date.pack()
        block = self._field(top, 'time')
        block.pack(side="left", anchor="n")
        self.time = entry(block, "HH:MM", width=80)
        self.time.pack()

        self.instructions = label(inner, self._text('instructions'), theme.F_SMALL, theme.INK_SECONDARY,
                                  anchor='w', justify='left', wraplength=500)
        self.instructions.pack(fill='x', padx=12, pady=(0, 6))
        self.translation_notice = label(inner, '', theme.F_SMALL, theme.INK_SECONDARY,
                                        anchor='w', justify='left', wraplength=500, height=1)
        self.translation_notice.pack(fill='x', padx=12)
        self.question_frame = ctk.CTkFrame(inner, fg_color="transparent")
        self.question_frame.pack(fill="x", padx=12)
        self.question_frame.grid_columnconfigure(0, weight=1)

        block = self._field(inner, 'comments')
        block.pack(fill="x", padx=12, pady=(4, 6))
        self.comments = text_box(block, height=60)
        self.comments.pack(fill="x")
        self.privacy_hint = add_hint(block, self._text('privacy'), 500)
        inner.bind('<Configure>', lambda e: self._wrap_instructions(e.width), add='+')

        actions = ctk.CTkFrame(form, fg_color="transparent")
        actions.pack(fill="x", padx=16, pady=(4, 12))
        self.save_button = primary_button(actions, "Save response", self.save, width=140)
        self.save_button.pack(side="left")
        self.clear_button = secondary_button(actions, "Clear form", self.clear_form, width=100)
        self.clear_button.pack(side="left", padx=(8, 0))
        self.blank_button = secondary_button(actions, "Print blank form (PDF)", self.export_blank, width=170)
        self.blank_button.pack(side="right")

        side = card(self.body)
        side.grid(row=0, column=1, sticky="nsew")
        label(side, "Recently saved paper entries", theme.F_H3, anchor="w").pack(fill="x", padx=14, pady=(12, 2))
        label(side, "To correct an entry, use Wellbeing History.", theme.F_SMALL, theme.INK_MUTED, anchor="w").pack(fill="x", padx=14)
        self.recent = DataTable(side, [
            Column("personnel_code", "Personnel ID", 100), Column("submitted_at", "Date and time", 125, fmt=fmt_datetime),
            Column("entered_by_name", "Entered by", 90, stretch=True),
        ], height=12, empty_text="No paper entries yet.")
        self.recent.pack(fill="both", expand=True, padx=10, pady=(6, 10))
        self.correct_button = secondary_button(side, "Open Wellbeing History", lambda: self.app.navigate("wellbeing"))
        self.correct_button.pack(fill="x", padx=14, pady=(0, 12))
        if not self.can(Permission.WELLBEING_VIEW):
            self.correct_button.pack_forget()

        self._key_binding = self.app.bind("<KeyPress>", self._on_key, add="+")

    def destroy(self) -> None:
        self.app.unbind("<KeyPress>", self._key_binding)
        super().destroy()

    def on_show(self) -> None:
        self._build_questions()
        self.date.set(self.date.get() or datetime.now().date())
        if not self.time.get():
            set_entry(self.time, datetime.now().strftime("%H:%M"))
        self._refresh_recent()

    def _text(self, key):
        return TEXT[self.language][key]

    def _font(self, original):
        if self.language == ENGLISH:
            return original
        return (self.hindi_font, max(14, original[1]), *original[2:])

    def _field(self, parent, key):
        block = field(parent, self._text(key))
        self._field_labels[key] = next(w for w in block.winfo_children() if isinstance(w, ctk.CTkLabel))
        return block

    def _wrap_instructions(self, pixels):
        width = max(180, int(pixels / theme.window_scale(self))-28)
        self.instructions.configure(wraplength=width)
        self.translation_notice.configure(wraplength=width)
        self.privacy_hint.configure(wraplength=width)

    def set_language(self, language):
        """Change display text in place; all input widgets and values survive."""
        self.language = validate_language(language)
        self.language_menu.set(language)
        for key, widget in self._field_labels.items():
            widget.configure(text=self._text(key), font=self._font(theme.F_LABEL))
        self.instructions.configure(text=self._text('instructions'), font=self._font(theme.F_SMALL))
        self.privacy_hint.configure(text=self._text('privacy'), font=self._font(theme.F_SMALL))
        for key, widget in (('save', self.save_button), ('clear', self.clear_button), ('print', self.blank_button)):
            widget.configure(text=self._text(key), font=self._font(theme.F_LABEL))
        self.comments.configure(font=self._font(theme.F_BODY))
        self.person.status.configure(font=self._font(theme.F_SMALL))
        self.person._lookup()
        self._translate_questions()

    def _translate_questions(self):
        questions = localized_questions(self.services.wellbeing.questions(), self.language)
        for number, question in enumerate(questions, 1):
            key = question['key']
            if key in self.question_labels:
                self.question_labels[key].configure(text=f"{number}. {question['question_text']}",
                                                      font=self._font(theme.F_H3))
                self.scale_labels[key].configure(text=f"1 = {question['low_label']}    5 = {question['high_label']}",
                                                   font=self._font(theme.F_SMALL))
        missing = self.language == HINDI and any(not q['translation_available'] for q in questions)
        self.translation_notice.configure(text=self._text('custom_notice') if missing else '',
                                           font=self._font(theme.F_SMALL))

    def _build_questions(self) -> None:
        """Rebuilt on each visit so wording changes in Settings appear straight away."""
        questions = self.services.wellbeing.questions()
        previous = {key: selector.get() for key, selector in self.selectors.items()}
        for child in self.question_frame.winfo_children():
            child.destroy()
        self.selectors = {}
        self.question_labels = {}
        self.scale_labels = {}
        for row, question in enumerate(questions):
            block = ctk.CTkFrame(self.question_frame, fg_color=theme.PAGE, corner_radius=theme.CORNER)
            block.grid(row=row, column=0, sticky="ew", pady=(0, 6))
            block.grid_columnconfigure(0, weight=1)
            question_label = label(block, f"{row + 1}. {question['question_text']}", theme.F_H3,
                                   anchor='w', justify='left', wraplength=480)
            question_label.grid(row=0, column=0, columnspan=2, sticky='ew', padx=12, pady=(8, 0))
            scale_label = label(block, f"1 = {question['low_label']}    5 = {question['high_label']}",
                                theme.F_SMALL, theme.INK_SECONDARY, anchor='w', justify='left', wraplength=190)
            scale_label.grid(row=1, column=0, sticky='w', padx=12, pady=(0, 8))
            self.question_labels[question['key']] = question_label
            self.scale_labels[question['key']] = scale_label
            selector = rating_selector(block)
            selector.grid(row=1, column=1, sticky="e", padx=12, pady=8)
            selector.set(previous.get(question["key"], ""))
            self.selectors[question["key"]] = selector
            def wrap(event, title=question_label, scale=scale_label):
                width = int(event.width / theme.window_scale(self))
                title.configure(wraplength=max(160, width-28))
                scale.configure(wraplength=max(110, width-280))
            block.bind('<Configure>', wrap)
        self._translate_questions()

    def _refresh_recent(self) -> None:
        if not self.can(Permission.WELLBEING_VIEW):
            return
        rows = self.safe(lambda: self.services.wellbeing.list(self.session, ReportFilter(source="Paper"), limit=20), default=[])
        self.recent.set_rows(rows)

    def _on_key(self, event) -> None:
        """Number keys answer the next unanswered question while no text box has focus."""
        if not self.winfo_ismapped() or event.char not in ("1", "2", "3", "4", "5"):
            return
        focused = self.focus_get()
        if isinstance(focused, (tk.Entry, tk.Text)):
            return
        for selector in self.selectors.values():
            if not selector.get():
                selector.set(event.char)
                return

    def clear_form(self) -> None:
        self.person.clear()
        for selector in self.selectors.values():
            selector.set("")
        self.comments.delete("1.0", "end")
        set_entry(self.time, datetime.now().strftime("%H:%M"))
        self.banner.hide()

    def _ratings(self) -> dict:
        return {key: selector.get() or None for key, selector in self.selectors.items()}

    def save(self, confirm_same_day: bool = False) -> None:
        code = self.person.get()
        try:
            self.services.paper.submit(self.session, code, self.date.get(), self.time.get(), self._ratings(),
                                       self.comments.get("1.0", "end").strip(), confirm_same_day=confirm_same_day)
        except PossibleDuplicate as warning:
            if confirm(self._text('duplicate'), str(warning)):
                self.save(confirm_same_day=True)
            else:
                self.banner.show("warning", self._text('not_saved'))
            return
        except AppError as error:
            self.show_app_error(error)
            return
        self.clear_form()
        self.banner.show("success", self._text('saved').format(code=code))
        self._refresh_recent()
        self.person.combo.focus_set()

    def export_blank(self) -> None:
        path = ask_save_path(title=self._text('export_title'), defaultextension=".pdf",
                             initialdir=str(config.exports_dir()),
                             initialfile='wellbeing_questionnaire_hindi.pdf' if self.language == HINDI else 'wellbeing_questionnaire.pdf',
                             filetypes=[("PDF files", "*.pdf")])
        if path:
            self.safe(lambda: self.services.reports.export_blank_questionnaire(
                self.session, path, self.services.wellbeing.questions(), language=self.language), self._text('exported'))
