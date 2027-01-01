"""Rotating application log.

The log records technical events for troubleshooting only. Personnel data, ratings
and credentials must never be written here; the audit log in the database is the
record of who did what.
"""
from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler

from core import config

_PATH_PATTERN = re.compile(r"[A-Za-z]:\\[^\s'\"]+|/(?:home|Users|tmp)/[^\s'\"]+")


class _RedactPaths(logging.Filter):
    """Masks file-system paths so logs shared for support do not expose them."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = _PATH_PATTERN.sub("<path>", str(record.msg))
        return True


def configure_logging() -> None:
    root = logging.getLogger()
    if any(isinstance(handler, RotatingFileHandler) for handler in root.handlers):
        return
    handler = RotatingFileHandler(
        config.logs_dir() / "app.log", maxBytes=512_000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(_RedactPaths())
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    # Third-party libraries can log request URLs and tokens at lower levels.
    for noisy in ("googleapiclient", "google", "urllib3", "matplotlib", "PIL"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
