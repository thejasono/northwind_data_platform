#!/usr/bin/env python3
"""Fail CI when repository-wide high-confidence secret patterns are detected."""

from __future__ import annotations

import re
from pathlib import Path
import sys


if __package__ in {None, ""}:
    script_path = Path(__file__).resolve()
    scripts_index = script_path.parts.index("scripts")
    repo_root = Path(*script_path.parts[:scripts_index])
    sys.path.insert(0, str(repo_root))

from scripts.ci.lib.paths import REPOSITORY_SECRET_ALLOWLIST


EXCLUDED_DIR_NAMES = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "dbt_packages",
    "dbt_internal_packages",
    "target",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
}

SKIP_PATH_PATTERNS = (
    "secrets/*.example.json",
    "secrets/*.example.yml",
    "secrets/*.example.yaml",
    "secrets/*.example.env",
    "secrets/*.example.txt",
    "*.example.json",
    "*.example.yml",
    "*.example.yaml",
    "*.example.env",
    "*.example.txt",
    "scripts/ci/gates.py gate_repo_hygiene",
    "scripts/ci/rules/governance/check_repository_secrets.py",
    "*.docx",
    "requirements.lock",
    "testing-plan-artifacts/*/tls_handshake.txt",
    "testing-plan-artifacts-production/*/tls_handshake.txt",
)

ALLOWLIST_FILE = REPOSITORY_SECRET_ALLOWLIST

TOKEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("GitHub personal access token", re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{30,}\b")),
    (
        "GitHub fine-grained token",
        re.compile(r"\bgithub_pat_[A-Za-z0-9_]{80,}\b"),
    ),
    ("AWS access key id", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")),
    ("Slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{20,}\b")),
    ("Stripe live key", re.compile(r"\bsk_live_[A-Za-z0-9]{20,}\b")),
)

PEM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "PEM private key block",
        re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----"),
    ),
    (
        "PEM certificate block",
        re.compile(r"-----BEGIN CERTIFICATE-----"),
    ),
)


def should_skip(path: Path) -> bool:
    return any(path.match(pattern) for pattern in SKIP_PATH_PATTERNS)


def iter_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if any(part in EXCLUDED_DIR_NAMES for part in path.parts):
            continue
        if should_skip(path):
            continue
        files.append(path)
    return sorted(files)


def load_allowlist(path: Path) -> set[str]:
    if not path.exists():
        return set()

    entries: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        item = line.strip()
        if not item or item.startswith("#"):
            continue
        entries.add(item)
    return entries


def scan_file(path: Path) -> list[str]:
    violations: list[str] = []
    try:
        content = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return violations
    except PermissionError:
        return violations

    for line_no, line in enumerate(content.splitlines(), start=1):
        for description, pattern in PEM_PATTERNS + TOKEN_PATTERNS:
            if pattern.search(line):
                violations.append(f"{path}:{line_no} {description}")
    return violations


def main() -> int:
    allowlist_entries = load_allowlist(ALLOWLIST_FILE)
    allowlist_hits: list[str] = []
    violations: list[str] = []

    for path in iter_files(Path(".")):
        for finding in scan_file(path):
            if finding in allowlist_entries:
                allowlist_hits.append(finding)
            else:
                violations.append(finding)

    if violations:
        print("Repository secret scan failed:")
        if allowlist_hits:
            print("Allowlist hits (ignored):")
            for item in allowlist_hits:
                print(f" - {item}")
            print("True violations:")
        for violation in violations:
            print(f" - {violation}")
        return 1

    if allowlist_hits:
        print("Repository secret scan passed with allowlist hits:")
        for item in allowlist_hits:
            print(f" - {item}")
        return 0

    print("Repository secret scan passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
