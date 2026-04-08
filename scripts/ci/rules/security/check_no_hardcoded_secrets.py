#!/usr/bin/env python3
"""CI secret-hygiene guard for infra config files.

Purpose:
- Block merges when compose/manifest files include plaintext secret-like values.
- Catch inline DSN credentials (user:password@host) that bypass env-based injection.

How it works:
- Scans a bounded set of YAML paths (compose + manifest conventions).
- Uses regex checks for secret-like keys and credential-bearing DSN patterns.
- Allows safe indirection patterns (e.g. ``${DB_PASSWORD}``) and explicit placeholders.

Operational contract:
- Emits deterministic ``path:line`` violation messages.
- Returns non-zero if any violation is found so CI fails fast.
- Returns zero when no risky patterns are detected.

This is intentionally heuristic, not a full YAML parser; the goal is high-signal,
low-overhead protection against common credential-leak mistakes.
"""

from __future__ import annotations

import re
from pathlib import Path

# File globs scanned from repository root.
# Includes docker-compose variants and kubernetes-style manifest names/paths.
FILE_PATTERNS = (
    "docker-compose*.yml",
    "docker-compose*.yaml",
    "*manifest*.yml",
    "*manifest*.yaml",
    "manifests/**/*.yml",
    "manifests/**/*.yaml",
)

# Matches lines like:
#   DB_PASSWORD: actual-password
#   API_KEY: "abcd"
# Capturing groups:
#   1) key name containing secret-like token (PASSWORD/SECRET/TOKEN/API_KEY/PRIVATE_KEY)
#   2) raw assigned value text on the right side of ':'
SECRET_ASSIGNMENT = re.compile(
    r"""^\s*([A-Z0-9_]*(?:PASSWORD|SECRET|TOKEN|API_KEY|PRIVATE_KEY)[A-Z0-9_]*)\s*:\s*(.+?)\s*$"""
)

# Matches DSN/URL credentials embedded inline, for example:
#   postgresql://user:plainpassword@host/db
#   redis://user:secret@redis:6379/0
# This enforces secret indirection (env-var interpolation) instead of plaintext.
INLINE_DSN = re.compile(r"\b(?:postgres(?:ql)?|mysql|redis|amqp)://[^\s:@]+:([^\s@]+)@")

# Literal values intentionally allowed:
# - "<injected-secret>" placeholder marker
# - empty string (some manifests rely on runtime injection)
ALLOWLIST_LITERALS = {"<injected-secret>", ""}


def should_skip_value(raw: str) -> bool:
    """Return True when a right-hand-side value should not be flagged.

    Rules:
    - ${...} values are env interpolation and therefore expected/safe for this check.
    - allowlisted literals are intentionally ignored.
    """
    value = raw.strip().strip("\"'")
    if value.startswith("${"):
        return True
    if value in ALLOWLIST_LITERALS:
        return True
    return False


def candidate_files() -> list[Path]:
    """Collect all files matching FILE_PATTERNS, deduplicate, and sort."""
    root = Path(".")
    files: set[Path] = set()
    for pattern in FILE_PATTERNS:
        files.update(root.glob(pattern))
    return sorted(f for f in files if f.is_file())


def main() -> int:
    """Scan target files and emit deterministic violation messages for CI."""
    violations: list[str] = []

    # Iterate files and inspect line-by-line so output includes exact line numbers.
    for path in candidate_files():
        for line_no, line in enumerate(path.read_text().splitlines(), start=1):
            assignment = SECRET_ASSIGNMENT.match(line)
            if assignment:
                key, raw_value = assignment.groups()
                if not should_skip_value(raw_value):
                    violations.append(
                        f"{path}:{line_no} hardcoded secret-like value for {key}"
                    )

            # If DSN has inline credentials and is not env-templated, flag it.
            if INLINE_DSN.search(line) and "${" not in line:
                violations.append(
                    f"{path}:{line_no} inline DSN credentials must use env vars"
                )

    if violations:
        print("Hardcoded secret checks failed:")
        for violation in violations:
            print(f" - {violation}")
        return 1

    print("No hardcoded secret patterns found in compose/manifest files.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
