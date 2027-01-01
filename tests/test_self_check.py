"""Runs the installation check in its own process, exactly as a user would."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_self_check_opens_every_screen_for_both_roles(tmp_path):
    result_file = tmp_path / "result.json"
    process = subprocess.run([sys.executable, "main.py", "--self-check", str(result_file)], cwd=ROOT, timeout=180)
    result = json.loads(result_file.read_text(encoding="utf-8"))
    assert process.returncode == 0, result.get("error")
    assert result["passed"]
    assert sum(item.startswith("Administrator") for item in result["screens_opened"]) == 13
    assert sum(item.startswith("Duty Clerk") for item in result["screens_opened"]) == 9
