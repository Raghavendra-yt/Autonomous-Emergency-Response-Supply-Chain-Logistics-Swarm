"""Scan git-tracked (and non-ignored working tree) files for accidental secrets."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent

PLACEHOLDER_VALUES = {
    "",
    "your_gemini_api_key_here",
    "your-api-key",
    "changeme",
    "none",
    "null",
    "paste_your_copied_key_here",
}

KEY_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Google API Key (AIza...)", re.compile(r"AIza[0-9A-Za-z_\-]{35}")),
    ("Google AI Studio Key (AQ...)", re.compile(r"\bAQ\.[0-9A-Za-z_\-]{20,}")),
    (
        "Private Key Header",
        re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |PRIVATE )?KEY-----"),
    ),
]

ENV_ASSIGN_PATTERN = re.compile(
    r"^[ \t]*(?:GEMINI_API_KEY|ADMIN_API_KEY)[ \t]*=[ \t]*['\"]?([^'\"\s#]*)['\"]?"
)


def list_tracked_files() -> list[Path]:
    """Return all files tracked by git, falling back to safe repo scan if needed."""
    try:
        proc = subprocess.run(
            ["git", "ls-files"],
            cwd=ROOT_DIR,
            capture_output=True,
            text=True,
            check=True,
        )
        files = [
            ROOT_DIR / line.strip()
            for line in proc.stdout.splitlines()
            if line.strip()
        ]
        # Also include untracked non-ignored files except .env / .env.*
        proc_untracked = subprocess.run(
            ["git", "ls-files", "--others", "--exclude-standard"],
            cwd=ROOT_DIR,
            capture_output=True,
            text=True,
            check=True,
        )
        for line in proc_untracked.stdout.splitlines():
            p = ROOT_DIR / line.strip()
            if line.strip() and p not in files:
                files.append(p)
        return files
    except Exception:
        return [
            p
            for p in ROOT_DIR.rglob("*")
            if p.is_file()
            and ".git" not in p.parts
            and ".venv" not in p.parts
            and "node_modules" not in p.parts
            and p.name != ".env"
            and not (p.name.startswith(".env.") and p.name != ".env.example")
        ]


def scan_files(files: list[Path]) -> list[str]:
    """Return a list of violation descriptions found across files."""
    violations: list[str] = []
    for path in files:
        if not path.exists() or not path.is_file():
            continue
        if path.name == ".env" or (
            path.name.startswith(".env.") and path.name != ".env.example"
        ):
            violations.append(f"Secret env file should not be tracked: {path.relative_to(ROOT_DIR)}")
            continue
        if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".ico", ".woff", ".woff2", ".svg"}:
            continue
        # Skip self-test fixtures only? No — keep test patterns crafted without matching real lengths
        try:
            content = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue

        rel = path.relative_to(ROOT_DIR)
        for lineno, line in enumerate(content.splitlines(), start=1):
            for label, pattern in KEY_PATTERNS:
                if pattern.search(line):
                    violations.append(f"{rel}:{lineno}: matched {label}")

            m = ENV_ASSIGN_PATTERN.match(line)
            if m:
                val = m.group(1).strip()
                if val.lower() not in PLACEHOLDER_VALUES and not val.startswith("${"):
                    violations.append(
                        f"{rel}:{lineno}: non-placeholder secret assignment for {line.split('=')[0].strip()}"
                    )
    return violations


def main() -> int:
    files = list_tracked_files()
    violations = scan_files(files)
    if violations:
        print("SECRET SCAN FAILED:")
        for v in violations:
            print(f"  - {v}")
        return 1
    print(f"Secret scan clean across {len(files)} tracked/non-ignored file(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
