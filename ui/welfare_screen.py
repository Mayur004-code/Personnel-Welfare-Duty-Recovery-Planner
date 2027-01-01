"""Welfare dashboard and review workflow using the application's shared widgets."""
from __future__ import annotations

import logging
import json
import tkinter as tk
import traceback
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import customtkinter as ctk

from authentication.permissions import Permission, check
from core.errors import AppError
from modules.calculations import format_minutes
from modules.services import build_services
from modules.settings import SETTING_DEFS
from modules.welfare_review import SETTING_KEYS, WelfareReviewService
from modules.welfare_rules import HIGH, INSUFFICIENT, LEVELS, LOW, MODERATE, NOTICE, STATUSES
from ui import theme
from ui.base_screen import Screen
from ui.components import (Column, DataTable, Dialog, StatTile, entry, field, fmt_datetime,
                           label, option_menu, primary_button, secondary_button, set_entry,
                           tab_view, text_box, wrapping_label)

log = logging.getLogger(__name__)
COLORS = {HIGH: '#b42323', MODERATE: '#ab5900', LOW: '#14622d', INSUFFICIENT: theme.INK_MUTED}


class ReviewActionTable(DataTable):
    """Keep real keyboard-accessible Review buttons aligned with visible rows."""
    def __init__(self, *args, **kwargs):
        self._row_buttons = {}
        self._button_timer = None
        super().__init__(*args, **kwargs)
        original_y = self.tree.cget('yscrollcommand')
        def yscroll(first, last):
            self.tree.tk.call(original_y, first, last)
            self._schedule_buttons()
        self.tree.configure(yscrollcommand=yscroll)
        self.tree.bind('<Configure>', lambda _e: self._schedule_buttons(), add='+')
        self.tree.bind('<ButtonRelease-1>', lambda _e: self._schedule_buttons(), add='+')

    def _schedule_buttons(self):
        if self._button_timer is None:
            self._button_timer = self.after_idle(self._position_buttons)

    def _set_horizontal(self, first, last):
        super()._set_horizontal(first, last)
        self._schedule_buttons()

    def set_rows(self, rows, empty_text=None):
        super().set_rows(rows, empty_text)
        self._schedule_buttons()

    def _sort_by(self, key):
        super()._sort_by(key)
        self._schedule_buttons()

    def _position_buttons(self):
        self._button_timer = None
        visible = set()
        for iid in self.tree.get_children():
            box = self.tree.bbox(iid, 'action')
            if not box:
                continue
            x, y, width, height = box
            if x < 0 or x + width > self.tree.winfo_width():
                continue
            visible.add(iid)
            if iid not in self._row_buttons:
                def activate(chosen=iid):
                    if chosen in self.rows:
                        self.tree.selection_set(chosen)
                        self.on_activate()
                self._row_buttons[iid] = tk.Button(self.tree, text=self.rows[iid]['action'], command=activate,
                    background=theme.ACCENT, foreground='white', activebackground=theme.ACCENT_HOVER,
                    activeforeground='white', relief='flat', borderwidth=0, cursor='hand2',
                    font=(theme.FONT_FAMILY, -int(12*theme.window_scale(self))))
            self._row_buttons[iid].place(x=x+3, y=y+3, width=max(30, width-6), height=max(18, height-6))
        for iid in set(self._row_buttons) - visible:
            self._row_buttons.pop(iid).destroy()

    def destroy(self):
        if self._button_timer is not None:
            self.after_cancel(self._button_timer)
        super().destroy()


class WelfareScreen(Screen):
    title = 'Welfare Review Alerts'
    subtitle = 'Recorded duty patterns and voluntary wellbeing responses for administrative review'

    def build(self):
        self._closing = False
        self._review_dialog = None
        self._review_loading = False
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='welfare')
        self._future = None
        self._completion_timer = None
        self._watch_timer = None
        self._last_marker = None
        self._data = None
        tiles = ctk.CTkFrame(self.body, fg_color='transparent')
        tiles.pack(fill='x', pady=(0, 10))
        self.tiles = {}
        for col, (key, title) in enumerate((('total', 'Total Personnel'), ('attention', 'Needs Attention'),
                ('high', 'High Priority'), ('pending', 'Pending Reviews'), ('resolved', 'Resolved Reviews'))):
            tiles.grid_columnconfigure(col, weight=1, uniform='cards')
            tile = StatTile(tiles, title)
            tile.grid(row=0, column=col, sticky='ew', padx=(0 if col == 0 else 6, 0))
            self.tiles[key] = tile
        self.period_label = wrapping_label(self.body)
        self.period_label.pack(fill='x', pady=(0, 6))
        controls = ctk.CTkFrame(self.body, fg_color='transparent')
        controls.pack(fill='x', pady=(0, 6))
        self.search = entry(controls, 'Search personnel ID or name', width=250)
        self.search.pack(side='left', fill='x', expand=True, padx=(0, 8))
        self.search.bind('<KeyRelease>', lambda _e: self.apply_filters())
        self.show_all = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(controls, text='Show All Personnel', variable=self.show_all,
                        command=self.apply_filters, font=theme.F_BODY, width=170).pack(side='left', padx=8)
        self.refresh_button = secondary_button(controls, 'Refresh', self.refresh, width=85)
        self.refresh_button.pack(side='left', padx=(8, 0))
        self.progress = ctk.CTkProgressBar(controls, mode='indeterminate', width=80,
                                         progress_color=theme.ACCENT)
        if self.can(Permission.SETTINGS_MANAGE):
            self.settings_button = secondary_button(controls, 'Alert Settings', self.open_settings, width=120)
            self.settings_button.pack(side='left', padx=(6, 0))
        filters = ctk.CTkFrame(self.body, fg_color='transparent')
        filters.pack(fill='x', pady=(0, 8))
        self.level = option_menu(filters, ['All Personnel', *LEVELS], command=lambda _v: self.apply_filters(), width=195)
        self.level.pack(side='left', padx=(0, 8))
        self.status = option_menu(filters, ['All Review Statuses', *STATUSES], command=lambda _v: self.apply_filters(), width=175)
        self.status.pack(side='left', padx=(0, 8))
        self.unit = option_menu(filters, ['All Units'], command=lambda _v: self.apply_filters(), width=175)
        self.unit.pack(side='left')
        self.review_button = primary_button(filters, 'Review Selected', self.open_review, width=140, state='disabled')
        self.review_button.pack(side='right', padx=(8, 0))
        footer = ctk.CTkFrame(self.body, fg_color='transparent')
        footer.pack(side='bottom', fill='x')
        self.result_label = wrapping_label(footer, 'Loading records…')
        self.result_label.pack(fill='x', pady=(4, 0))
        wrapping_label(footer, NOTICE).pack(fill='x', pady=(4, 0))
        self.table = ReviewActionTable(self.body, [Column('personnel_code', 'Personnel ID', 115),
            Column('display_name', 'Name', 155), Column('unit', 'Unit', 115),
            Column('attention_level', 'Attention Level', 155), Column('reason', 'Reason', 330),
            Column('status', 'Review Status', 110), Column('last_reviewed_at', 'Last Reviewed', 145, fmt=fmt_datetime),
            Column('action', 'Action', 80)], on_select=self._selection, on_activate=self.open_review,
            empty_text='No current attention cases. Select Show All Personnel to see recent data coverage.')
        self.table.pack(fill='both', expand=True)
        for level, color in COLORS.items():
            self.table.tree.tag_configure(level, foreground=color)
        self.table.tree.bind('<ButtonRelease-1>', self._action_click, add='+')

    def _selection(self):
        enabled = self.table.selected() is not None and self._future is None and not self._review_loading
        self.review_button.configure(state='normal' if enabled else 'disabled')

    def _action_click(self, event):
        if self.table.tree.identify_region(event.x, event.y) == 'cell' and self.table.tree.identify_column(event.x) == '#8':
            iid = self.table.tree.identify_row(event.y)
            if iid:
                self.table.tree.selection_set(iid)
                self.open_review()

    def _marker(self):
        return (self.services.welfare.revision(self.session), date.today(),
                self.services.db.scalar('SELECT COALESCE(SUM(version),0) FROM welfare_review_cases'))

    def on_show(self):
        if self._watch_timer is None:
            self._watch_timer = self.after(1500, self._watch)
        if self._last_marker != self._marker():
            self.refresh()

    def _watch(self):
        self._watch_timer = None
        if self.app.active_key == 'welfare' and self.session and self.session.is_live():
            if self._future is None and self._marker() != self._last_marker:
                self.refresh()
        self._watch_timer = self.after(1500, self._watch)

    @staticmethod
    def _log_failure(error):
        # Keep technical stack frames, not exception messages/locals that may
        # contain questionnaire text, review notes, identifiers or SQL values.
        frames = ' > '.join(f'{Path(frame.filename).name}:{frame.lineno} in {frame.name}'
                            for frame in traceback.extract_tb(error.__traceback__))
        log.error('Welfare UI operation failed (%s); traceback: %s', type(error).__name__, frames)

    def run_job(self, action, on_done, on_error=None, *, message='Updating welfare records…'):
        """SQLite stays on its owning thread; no Tk calls occur on the worker."""
        if self._closing or self._future is not None:
            return False
        session, db_path = self.session, self.services.db.path
        self.refresh_button.configure(state='disabled')
        self.result_label.set_text(message)
        self.progress.pack(side='left', padx=8, before=self.refresh_button)
        self.progress.start()

        def work():
            services = build_services(db_path)
            try:
                return action(services, session)
            finally:
                services.db.close()

        self._future = self._executor.submit(work)
        self._selection()

        def poll():
            self._completion_timer = None
            if not self._future.done():
                self._completion_timer = self.after(80, poll)
                return
            future = self._future
            try:
                if self.session is not session or not session.is_live():
                    return
                result = future.result()
                # Keep the job marked busy until its UI completion handler has
                # finished too; constructor callbacks must not open another job.
                on_done(result)
            except AppError as error:
                if on_error:
                    on_error(error)
                else:
                    self.show_app_error(error)
                self.result_label.set_text('Could not update. Use Refresh to retry.')
            except Exception as error:
                self._log_failure(error)
                message = 'Welfare records could not be updated. See the application log and retry Refresh.'
                if on_error:
                    on_error(message)
                else:
                    self.banner.show('error', message)
                self.result_label.set_text('Update failed.')
            finally:
                self._future = None
                if not self._closing:
                    self.refresh_button.configure(state='normal')
                    self.progress.stop()
                    self.progress.pack_forget()
                    self._selection()
        self._completion_timer = self.after(80, poll)
        return True

    def refresh(self):
        self.run_job(lambda s, session: s.welfare.refresh(session), self._loaded)

    def _loaded(self, data):
        check(self.session, Permission.WELFARE_VIEW)
        self._data = data
        self._last_marker = (data['input_revision'], date.today(), data['case_revision'])
        for key, tile in self.tiles.items():
            tile.set(data['counts'][key], 'Open cases' if key == 'pending' else '')
        settings = data['thresholds']
        self.period_label.set_text(f"Period: {data['period_start']} to {data['period_end']} • "
            f"Long duty ≥ {settings['long_duty_threshold_hours']:g}h; short rest < {settings['min_rest_threshold_hours']:g}h. "
            'Current indicators remain visible after a review is resolved.')
        units = ['All Units', *sorted({r['unit'] for r in data['rows'] if r['unit']})]
        previous = self.unit.get()
        self.unit.configure(values=units)
        self.unit.set(previous if previous in units else 'All Units')
        self.apply_filters()

    def apply_filters(self):
        if self._data is None:
            return
        level = self.level.get()
        rows = WelfareReviewService.filter_rows(self._data['rows'], self.search.get(),
            level if level in LEVELS else '', self.status.get() if self.status.get() in STATUSES else '',
            '' if self.unit.get() == 'All Units' else self.unit.get(),
            self.show_all.get() or level in (LOW, INSUFFICIENT))
        selected = self.table.selected()
        selected_id = selected['personnel_id'] if selected else None
        self.table.set_rows([dict(r, _tag=r['attention_level']) for r in rows])
        for iid, row in self.table.rows.items():
            if row['personnel_id'] == selected_id:
                self.table.tree.selection_set(iid)
                break
        self.result_label.set_text(f'{len(rows)} personnel shown. Click Review in a row, or select a row and use Review Selected.')

    def open_review(self):
        if self._closing:
            return
        if self._review_dialog is not None and self._review_dialog.winfo_exists():
            self._review_dialog.present()
            return
        if self._review_loading:
            return
        row = self.table.selected()
        if row is None:
            self.banner.show('info', 'Select a personnel record before opening a welfare review.')
            return
        if self._future is not None:
            self.banner.show('info', 'Welfare data is still loading. Please try Review Selected when it finishes.')
            return
        self._review_loading = True
        def work(s, session):
            current = s.welfare.details(session, row['personnel_code'])
            return dict(row=current, history=s.welfare.history(session, current['case_id']) if current['case_id'] else [],
                reviewers=s.welfare.reviewers(session) if session.has(Permission.WELFARE_REVIEW) else [])
        def loaded(payload):
            self._review_dialog = ReviewDialog(self, payload)
            self._review_loading = False
            self.result_label.set_text('Welfare review details loaded.')
        def failed(error):
            self._review_loading = False
            self.banner.show('error', 'Could not open the welfare review. Please try Review Selected again. '
                             'If the problem continues, check the application log.')
        self.run_job(work, loaded, failed, message='Loading welfare review details…')

    def open_settings(self):
        AlertSettingsDialog(self)

    def destroy(self):
        self._closing = True
        if self._review_dialog is not None:
            self._review_dialog.destroy()
        for timer in (self._completion_timer, self._watch_timer):
            if timer is not None:
                self.after_cancel(timer)
        self.progress.stop()
        self._executor.shutdown(wait=False, cancel_futures=True)
        super().destroy()


class ReviewDialog(Dialog):
    # CTk's Windows title-bar helper withdraws the window and calls update().
    # Nested styling callbacks can overwrite its restore state with 'withdrawn'.
    # Use the native light title bar for this review window; keep CTk widgets/theme.
    _deactivate_windows_window_header_manipulation = True

    def __init__(self, screen, payload):
        self.screen = screen
        self._review_closed = False
        self._busy = False
        self._show_timer = None
        try:
            super().__init__(screen.app, 'Welfare Review Details', width=820,
                             modal=False, resizable=True, auto_activate=False)
            # Reserve the footer before the expanding content at laptop sizes.
            self.actions.pack_configure(side='bottom', before=self.content)
            self._build_widgets(payload)
            self._render(payload)
            self._place_window()
            self._show_timer = self.after_idle(self.present)
        except Exception:
            self.destroy()
            raise

    def _build_widgets(self, payload):
        self.identity = wrapping_label(self.content, font=theme.F_H3, color=theme.INK)
        self.identity.pack(fill='x', pady=(0, 4))
        self.tabs = tab_view(self.content, ['Evidence & Summary', 'Review Management', 'Review History'])
        self.tabs.pack(fill='both', expand=True)
        self.summary = ctk.CTkScrollableFrame(self.tabs.tab('Evidence & Summary'), fg_color=theme.CARD, height=360)
        self.summary.pack(fill='both', expand=True)
        manage = ctk.CTkScrollableFrame(self.tabs.tab('Review Management'), fg_color=theme.CARD, height=360)
        manage.pack(fill='both', expand=True)
        self.status_line = wrapping_label(manage)
        self.status_line.pack(fill='x', pady=(0, 6))
        self.status_menu = option_menu(manage, list(STATUSES), width=180)
        self.status_menu.pack(anchor='w', pady=4)
        self.reviewer_ids = {'Unassigned': None, **{u['username']: u['id'] for u in payload['reviewers']}}
        label(manage, 'Assigned reviewer', theme.F_LABEL, anchor='w').pack(fill='x', pady=(6, 0))
        self.reviewer_menu = option_menu(manage, list(self.reviewer_ids), width=240)
        self.reviewer_menu.pack(anchor='w', pady=4)
        wrapping_label(manage, 'Review notes: describe the follow-up. Resolution requires at least 15 characters and three words.').pack(fill='x', pady=(8, 4))
        self.notes = text_box(manage, height=130)
        self.notes.pack(fill='both', expand=True)
        self.save_button = primary_button(manage, 'Update Review Status', self.save, width=190)
        self.save_button.pack(anchor='w', pady=8)
        history_tab = self.tabs.tab('Review History')
        self.history_table = DataTable(history_tab, [Column('occurred_at', 'Date', 145, fmt=fmt_datetime),
            Column('reviewer_username', 'Reviewer', 100), Column('previous_status', 'Old Status', 100),
            Column('new_status', 'New Status', 100), Column('event_type', 'Event', 90), Column('notes', 'Notes', 320)],
            height=7, on_select=self._history_selected, empty_text='No saved review events for this person.')
        self.history_table.pack(fill='both', expand=True)
        self.history_notes = text_box(history_tab, height=90)
        self.history_notes.pack(fill='x', pady=(6, 0))
        self.close_button = secondary_button(self.actions, 'Close', self.close, width=90)
        self.close_button.pack(side='right')
        self.manage_button = primary_button(self.actions, 'Update Review Status',
            lambda: self.tabs.set('Review Management'), width=190)
        self.manage_button.pack(side='right', padx=8)
        self.reload_button = secondary_button(self.actions, 'Refresh Details', self.reload, width=140)
        self.reload_button.pack(side='left')

    def _place_window(self):
        scale = theme.window_scale(self)
        screen_w, screen_h = self.winfo_screenwidth(), self.winfo_screenheight()
        width = min(920, int(screen_w/scale)-48)
        height = min(680, int(screen_h/scale)-100)
        pixel_w, pixel_h = int(width*scale), int(height*scale)
        x = max(8, min(self.owner.winfo_rootx()+(self.owner.winfo_width()-pixel_w)//2, screen_w-pixel_w-12))
        y = max(8, min(self.owner.winfo_rooty()+(self.owner.winfo_height()-pixel_h)//3, screen_h-pixel_h-60))
        self.geometry(f'{width}x{height}+{x}+{y}')

    def present(self):
        self._show_timer = None
        if self._review_closed:
            return
        self.deiconify()
        self.lift()
        self.focus_set()

    def _set_busy(self, busy):
        self._busy = busy
        if self._review_closed:
            return
        self.reload_button.configure(state='disabled' if busy else 'normal')
        permitted = bool(self.row['case_id']) and self.screen.can(Permission.WELFARE_REVIEW)
        self.save_button.configure(state='normal' if permitted and not busy else 'disabled')

    def destroy(self):
        if self._review_closed:
            return
        self._review_closed = True
        if self._show_timer is not None:
            self.after_cancel(self._show_timer)
        if self.screen._review_dialog is self:
            self.screen._review_dialog = None
        # Dialog.destroy releases a grab if an unexpected child ever acquired one.
        super().destroy()

    def _render(self, payload):
        self.row = payload['row']
        row = self.row
        self.identity.set_text(f"{row['personnel_code']} • {row['display_name']} • {row['attention_level']}")
        for child in self.summary.winfo_children():
            child.destroy()
        label(self.summary, row['attention_level'], theme.F_H2, COLORS[row['attention_level']],
              anchor='w').pack(fill='x', padx=8, pady=(6, 0))

        def section(title, text):
            label(self.summary, title, theme.F_H3, anchor='w').pack(fill='x', pady=(12, 2), padx=8)
            wrapping_label(self.summary, text, color=theme.INK_SECONDARY).pack(fill='x', padx=8)

        section('Personnel Information', f"{row['personnel_code']} • {row['display_name']}\nRank: {row['rank'] or '—'} • Unit: {row['unit'] or '—'}")
        section('Duty Summary', f"Period: {row['period_start']} to {row['period_end']}\n"
                f"Total duty: {format_minutes(row['total_duty_minutes'])} across {row['duty_count']} records\n"
                f"Long duties: {row['long_duties']} • Short-rest intervals: {row['short_rests']}\n"
                f"Average rest: {format_minutes(row['average_rest_minutes'])}")
        latest = row['latest_response']
        if latest:
            section('Latest Voluntary Questionnaire', f"{fmt_datetime(latest['submitted_at'])} ({latest['source']})\n"
                f"Sleep {latest['sleep']}/5 • Fatigue {latest['fatigue']}/5 • Stress {latest['stress']}/5\n"
                f"Energy {latest['energy']}/5 • Overall wellbeing {latest['wellbeing']}/5\n"
                f"Comments: {latest['comments'] or '—'}")
        else:
            section('Voluntary Wellbeing Summary', 'No response in this period. Missing voluntary responses do not indicate distress.')
        trend_parts = [f"{key.title()}: {value:+.2f}" if value is not None else f"{key.title()}: insufficient responses"
                       for key, value in row['trends'].items()]
        section('Historical Trends', 'Later-half mean minus earlier-half mean (requires 4 responses):\n' +
                '\n'.join(trend_parts) + '\nHigher sleep/energy/wellbeing is better; higher fatigue/stress indicates greater reported concern.')
        section('Why This Personnel Was Flagged', row['attention_level'] + '\n' + row['reason'] + '\n' +
                '\n'.join(e['reason'] for e in row['indicators']))
        section('Calculation', row['explanation'])
        section('Recent Ratings', '\n'.join(f"#{r['id']} {fmt_datetime(r['submitted_at'])} ({r['source']}): "
                f"sleep {r['sleep']}, fatigue {r['fatigue']}, stress {r['stress']}, energy {r['energy']}, wellbeing {r['wellbeing']}"
                for r in reversed(row['responses'])) or 'No recent voluntary responses.')
        section('Use of This Information', NOTICE)
        self.status_line.set_text(f"Case: {row['case_id'] or 'No attention case'} • Current status: {row['status']}\n"
                                  f"Last reviewed: {fmt_datetime(row['last_reviewed_at'])}")
        self.status_menu.set(row['status'] if row['status'] in STATUSES else 'Pending')
        self.reviewer_menu.set(next((name for name, uid in self.reviewer_ids.items() if uid == row['assigned_reviewer_id']), 'Unassigned'))
        permitted = bool(row['case_id']) and self.screen.can(Permission.WELFARE_REVIEW)
        self.save_button.configure(state='normal' if permitted else 'disabled')
        self.manage_button.configure(state='normal' if permitted else 'disabled')
        self.status_menu.configure(state='normal' if permitted else 'disabled')
        self.reviewer_menu.configure(state='normal' if permitted else 'disabled')
        self.history_table.set_rows(payload['history'])

    def _history_selected(self):
        row = self.history_table.selected()
        self.history_notes.configure(state='normal')
        self.history_notes.delete('1.0', 'end')
        if row:
            evidence = json.loads(row['evidence_json'])
            self.history_notes.insert('1.0', row['notes'] + '\n\nEvidence at this event: ' +
                evidence.get('attention_level', '') + '\n' + '\n'.join(e['reason'] for e in evidence.get('indicators', [])))
        self.history_notes.configure(state='disabled')

    def reload(self):
        if self._busy or self._review_closed:
            return
        code = self.row['personnel_code']
        def work(s, session):
            row = s.welfare.details(session, code)
            return dict(row=row, history=s.welfare.history(session, row['case_id']) if row['case_id'] else [])
        def done(payload):
            if not self._review_closed:
                self._render(payload)
                self._set_busy(False)
                self.banner.show('success', 'Review details refreshed.')
        def failed(error):
            self._set_busy(False)
            if not self._review_closed:
                self.show_error(error)
        if self.screen.run_job(work, done, failed, message='Refreshing welfare review details…'):
            self._set_busy(True)
            self.banner.show('info', 'Refreshing review details…')

    def save(self):
        if self._busy or self._review_closed:
            return
        row = self.row
        status, notes = self.status_menu.get(), self.notes.get('1.0', 'end')
        reviewer_id = self.reviewer_ids[self.reviewer_menu.get()]
        def work(s, session):
            s.welfare.update_status(session, row['case_id'], status, notes,
                                    expected_version=row['version'], assigned_reviewer_id=reviewer_id)
            current = s.welfare.details(session, row['personnel_code'])
            return dict(row=current, history=s.welfare.history(session, row['case_id']), dashboard=s.welfare.refresh(session))
        def done(payload):
            self.screen._loaded(payload['dashboard'])
            if not self._review_closed:
                self._render(payload)
                self.notes.delete('1.0', 'end')
                self._set_busy(False)
                self.banner.show('success', 'Review status and audit history saved.')
        def failed(error):
            self._set_busy(False)
            if not self._review_closed:
                self.show_error(error)
        if self.screen.run_job(work, done, failed, message='Saving welfare review status…'):
            self._set_busy(True)
            self.banner.show('info', 'Saving review status and history…')


class AlertSettingsDialog(Dialog):
    def __init__(self, screen):
        check(screen.session, Permission.SETTINGS_MANAGE)
        self.screen = screen
        super().__init__(screen.app, 'Welfare Alert Settings', width=690)
        wrapping_label(self.content, 'Existing duty thresholds and fatigue/repeat settings are shared with Rest Analysis. '
                       'Blank duty/rest thresholds use 12h/8h here only; Rest Analysis keeps its existing behavior.').pack(fill='x')
        scroll = ctk.CTkScrollableFrame(self.content, fg_color=theme.CARD, height=340)
        scroll.pack(fill='both', expand=True, pady=8)
        self.inputs = {}
        for key in SETTING_KEYS:
            definition = SETTING_DEFS[key]
            block = field(scroll, definition.label)
            block.pack(fill='x', pady=(2, 8))
            widget = entry(block, width=150)
            widget.pack(anchor='w')
            set_entry(widget, screen.services.settings.get(key))
            wrapping_label(block, definition.help).pack(fill='x')
            self.inputs[key] = widget
        secondary_button(self.actions, 'Cancel', self.close, width=90).pack(side='right')
        primary_button(self.actions, 'Save Alert Settings', self.save, width=160).pack(side='right', padx=8)

    def save(self):
        def apply():
            self.screen.services.settings.update(self.screen.session, {k: w.get() for k, w in self.inputs.items()})
        if self.attempt(apply):
            self.close()
            self.screen.refresh()
            self.screen.banner.show('success', 'Alert settings saved. Welfare indicators are updating.')
