"""Actual database preparation behind a non-modal splash in the existing Tk root."""
from __future__ import annotations

import logging
from queue import Empty, Queue
from threading import Thread
from tkinter import messagebox

import customtkinter as ctk
from core import branding as brand, config
from database.db_manager import Database
from modules.services import build_services
from ui import theme
from ui.branding import logo_label
from ui.components import label

log = logging.getLogger(__name__)


class StartupView(ctk.CTkFrame):
    def __init__(self, parent, database_path):
        super().__init__(parent, fg_color=brand.GREEN, corner_radius=0)
        self.app = parent
        self.database_path = database_path
        self._poll_job = None
        self._results = Queue()
        inner = ctk.CTkFrame(self, fg_color="transparent")
        inner.place(relx=.5, rely=.5, anchor="center", relwidth=.85)
        logo_label(inner, 160).pack(pady=(0, 12))
        label(inner, config.APP_NAME, theme.F_TITLE, brand.WHITE, wraplength=620).pack(fill="x")
        label(inner, brand.TAGLINE, theme.F_H2, brand.KHAKI).pack(pady=(8, 18))
        self.progress = ctk.CTkProgressBar(inner, width=240, height=3, mode="indeterminate",
                                          fg_color=brand.OLIVE, progress_color=brand.GOLD)
        self.progress.pack()
        self.progress.start()
        label(inner, "Opening your local workspace…", theme.F_SMALL, brand.OFF_WHITE).pack(pady=10)
        self._start_job = self.after_idle(self._start)

    def _start(self):
        self._start_job = None
        # The worker opens AND closes its own connection. It never calls Tk, and
        # no sqlite connection crosses the thread boundary. Heavy migration/backup
        # work finishes here before the UI thread opens its ordinary service set.
        results, path = self._results, self.database_path

        def prepare():
            try:
                db = Database(path)
                db.close()
            except Exception:
                log.exception("Startup database preparation failed")
                results.put(False)
            else:
                results.put(True)

        Thread(target=prepare, name="startup-database", daemon=True).start()
        self._poll_job = self.after(30, self._poll)

    def _poll(self):
        self._poll_job = None
        try:
            ready = self._results.get_nowait()
        except Empty:
            self._poll_job = self.after(30, self._poll)
            return
        if ready:
            try:
                self.app.services = build_services(self.database_path)
            except Exception:
                log.exception("Startup services could not be opened")
                ready = False
        if not ready:
            self.app.startup_error = True
            messagebox.showerror(config.APP_NAME, "The local workspace could not be opened. "
                                 "Details were written to the application log.", parent=self.app)
            self.app.on_close()
            return
        self.app.show_login()

    def destroy(self):
        if self._start_job is not None:
            self.after_cancel(self._start_job)
            self._start_job = None
        if self._poll_job is not None:
            self.after_cancel(self._poll_job)
            self._poll_job = None
        self.progress.stop()
        super().destroy()
