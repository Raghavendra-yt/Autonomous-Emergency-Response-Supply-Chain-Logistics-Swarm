"""Repo hygiene and secret-scanning verification tests."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from scripts.check_no_secrets import scan_files

ROOT_DIR = Path(__file__).resolve().parent.parent


def test_check_no_secrets_script_passes() -> None:
    """Running scripts/check_no_secrets.py on the repository must exit 0."""
    proc = subprocess.run(
        [sys.executable, str(ROOT_DIR / "scripts" / "check_no_secrets.py")],
        cwd=ROOT_DIR,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_secret_scanner_flags_leaked_key(tmp_path: Path) -> None:
    """Scanner must flag synthetic Google API key strings and non-placeholder env values."""
    bad_file = tmp_path / "leaked.txt"
    synthetic_key = "AIza" + ("X" * 35)
    bad_file.write_text(f"GEMINI_API_KEY={synthetic_key}\n", encoding="utf-8")

    # Pass explicitly into scan_files by monkeypatching ROOT_DIR relative display
    import scripts.check_no_secrets as checker

    orig_root = checker.ROOT_DIR
    checker.ROOT_DIR = tmp_path
    try:
        violations = scan_files([bad_file])
    finally:
        checker.ROOT_DIR = orig_root

    assert len(violations) >= 1
