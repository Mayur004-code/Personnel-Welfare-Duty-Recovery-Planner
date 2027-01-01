"""Encrypted database backup and restore."""
from __future__ import annotations

import customtkinter as ctk

from database.backup import MIN_PASSPHRASE_LENGTH
from ui import theme
from ui.base_screen import Screen
from ui.components import (
    Column, DataTable, add_hint, ask_open_path, ask_save_path, card, confirm, danger_button, entry, field, label,
    primary_button, secondary_button, set_entry,
)

BACKUP_FILETYPES = [("Welfare Planner backup", "*.pwpbak")]


class BackupScreen(Screen):
    title = "Backup & Restore"
    subtitle = "Backups are encrypted with a passphrase you choose. Without it they cannot be opened."

    def build(self) -> None:
        columns = ctk.CTkFrame(self.body, fg_color="transparent")
        columns.pack(fill="x", pady=(0, 10))
        columns.grid_columnconfigure((0, 1), weight=1, uniform="backup")

        # ---- create
        create = card(columns)
        create.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        label(create, "Create a backup", theme.F_H2, anchor="w").pack(fill="x", padx=16, pady=(12, 8))
        block = field(create, "Passphrase")
        block.pack(fill="x", padx=16, pady=(0, 8))
        self.create_pass = entry(block, show="•")
        self.create_pass.pack(fill="x")
        add_hint(block, f"At least {MIN_PASSPHRASE_LENGTH} characters. It cannot be recovered if forgotten.", 440)
        block = field(create, "Confirm passphrase")
        block.pack(fill="x", padx=16, pady=(0, 12))
        self.create_confirm = entry(block, show="•")
        self.create_confirm.pack(fill="x")
        row = ctk.CTkFrame(create, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(0, 14))
        self.backup_button = primary_button(row, "Back up to default folder", self.create_default, width=190)
        self.backup_button.pack(side="left")
        self.backup_as_button = secondary_button(row, "Save as...", self.create_as, width=90)
        self.backup_as_button.pack(side="left", padx=(8, 0))

        # ---- restore
        restore = card(columns)
        restore.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        label(restore, "Restore from a backup", theme.F_H2, anchor="w").pack(fill="x", padx=16, pady=(12, 8))
        block = field(restore, "Backup file")
        block.pack(fill="x", padx=16, pady=(0, 8))
        row = ctk.CTkFrame(block, fg_color="transparent")
        row.pack(fill="x")
        self.restore_path = entry(row, "Choose a file or select one from the list below")
        self.restore_path.pack(side="left", fill="x", expand=True)
        secondary_button(row, "Browse", self.browse, width=80).pack(side="left", padx=(6, 0))
        block = field(restore, "Passphrase")
        block.pack(fill="x", padx=16, pady=(0, 12))
        self.restore_pass = entry(block, show="•")
        self.restore_pass.pack(fill="x")
        add_hint(block, "Restoring replaces all current data. A safety copy is made first, and you will need to sign in again.", 440)
        row = ctk.CTkFrame(restore, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(0, 14))
        self.verify_button = secondary_button(row, "Check backup", self.verify, width=120)
        self.verify_button.pack(side="left")
        self.restore_button = danger_button(row, "Restore", self.restore, width=100)
        self.restore_button.pack(side="left", padx=(8, 0))

        # ---- existing
        existing = card(self.body)
        existing.pack(fill="both", expand=True)
        label(existing, "Backups in the default folder", theme.F_H3, anchor="w").pack(fill="x", padx=16, pady=(10, 2))
        self.table = DataTable(existing, [
            Column("name", "File", 420), Column("modified", "Created", 150),
            Column("size_kb", "Size", 90, "e", fmt=lambda v: f"{v:,.0f} KB", stretch=True),
        ], height=6, on_select=self._selection_changed, empty_text="No backups yet.")
        self.table.pack(fill="both", expand=True, padx=8, pady=(4, 8))

    def on_show(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        self.table.set_rows(self.safe(lambda: self.services.backup.existing_backups(self.session), default=[]))

    def _selection_changed(self) -> None:
        if row := self.table.selected():
            set_entry(self.restore_path, row["path"])

    def _passphrase_for_create(self) -> str | None:
        if self.create_pass.get() != self.create_confirm.get():
            self.banner.show("error", "The two passphrases do not match.")
            return None
        return self.create_pass.get()

    def _do_create(self, path: str) -> None:
        passphrase = self._passphrase_for_create()
        if passphrase is None:
            return
        result = self.safe(lambda: self.services.backup.create(self.session, path, passphrase))
        if result:
            self.banner.show("success", f"Encrypted backup saved as {result.name}.")
            set_entry(self.create_pass, "")
            set_entry(self.create_confirm, "")
            self.refresh()

    def create_default(self) -> None:
        self._do_create(str(self.services.backup.default_backup_path()))

    def create_as(self) -> None:
        default = self.services.backup.default_backup_path()
        path = ask_save_path(title="Save backup", defaultextension=".pwpbak", initialdir=str(default.parent),
                             initialfile=default.name, filetypes=BACKUP_FILETYPES)
        if path:
            self._do_create(path)

    def browse(self) -> None:
        path = ask_open_path(title="Choose backup file", filetypes=BACKUP_FILETYPES)
        if path:
            set_entry(self.restore_path, path)

    def verify(self) -> None:
        self.safe(lambda: self.services.backup.verify(self.session, self.restore_path.get(), self.restore_pass.get()),
                  "The backup opened correctly and passed its integrity check.")

    def restore(self) -> None:
        if not confirm("Restore backup", "Replace ALL current data with this backup? You will be signed out afterwards."):
            return
        safety = self.safe(lambda: self.services.backup.restore(self.session, self.restore_path.get(), self.restore_pass.get()))
        if safety:
            self.app.force_relogin(f"Backup restored. The previous data was saved as {safety.name}. Please sign in.")
