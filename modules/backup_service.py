"""Permission checks and audit logging around database backup and restore."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from authentication.permissions import Permission
from core import config, validation
from core.errors import BackupError
from database import backup
from modules.base import Service

BACKUP_SUFFIX = ".pwpbak"


class BackupService(Service):
    def default_backup_path(self) -> Path:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        return config.backups_dir() / f"welfare_backup_{stamp}{BACKUP_SUFFIX}"

    def create(self, session, destination: str, passphrase: str) -> Path:
        self._require(session, Permission.BACKUP_MANAGE)
        target = validation.safe_output_path(destination, (BACKUP_SUFFIX,))
        try:
            backup.create_backup(self.db, target, passphrase)
        except OSError:
            self.audit.record(session, "BACKUP_CREATED", "backup", target.name, "FAILURE")
            raise BackupError("The backup file could not be written to that location.") from None
        self.audit.record(session, "BACKUP_CREATED", "backup", target.name)
        return target

    def verify(self, session, source: str, passphrase: str) -> None:
        self._require(session, Permission.BACKUP_MANAGE)
        path = validation.safe_input_path(source, (BACKUP_SUFFIX,), backup.MAX_BACKUP_BYTES)
        try:
            backup.verify_backup(path, passphrase)
        except BackupError:
            self.audit.record(session, "BACKUP_VERIFIED", "backup", path.name, "FAILURE")
            raise
        self.audit.record(session, "BACKUP_VERIFIED", "backup", path.name)

    def restore(self, session, source: str, passphrase: str) -> Path:
        """Replace the database. Returns the safety copy of the data that was replaced."""
        self._require(session, Permission.BACKUP_MANAGE)
        path = validation.safe_input_path(source, (BACKUP_SUFFIX,), backup.MAX_BACKUP_BYTES)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safety_copy = config.backups_dir() / f"before_restore_{stamp}{BACKUP_SUFFIX}"
        try:
            backup.restore_backup(self.db, path, passphrase, safety_copy)
        except BackupError:
            self.audit.record(session, "BACKUP_RESTORED", "backup", path.name, "FAILURE")
            raise
        except OSError:
            self.audit.record(session, "BACKUP_RESTORED", "backup", path.name, "FAILURE")
            raise BackupError("The backup could not be restored. The existing data was not changed.") from None
        # Written into the restored database, so the trail shows the restore took place.
        self.audit.record(session, "BACKUP_RESTORED", "backup", path.name,
                          details=f"previous data saved as {safety_copy.name}")
        return safety_copy

    def existing_backups(self, session) -> list[dict]:
        self._require(session, Permission.BACKUP_MANAGE)
        files = sorted(config.backups_dir().glob(f"*{BACKUP_SUFFIX}"),
                       key=lambda item: item.stat().st_mtime, reverse=True)
        return [{
            "path": str(item),
            "name": item.name,
            "size_kb": item.stat().st_size / 1024,
            "modified": datetime.fromtimestamp(item.stat().st_mtime).strftime("%Y-%m-%d %H:%M"),
        } for item in files]
