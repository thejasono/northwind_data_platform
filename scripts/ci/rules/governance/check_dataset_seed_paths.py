#!/usr/bin/env python3
"""Validate canonical seed dataset path usage and payload non-emptiness."""

from __future__ import annotations

from pathlib import Path
import re
import sys


CANONICAL_DATASET_FILE = Path("northwind.sql")
CANONICAL_CONTAINER_PATH = "/app/northwind.sql"
DISALLOWED_CONTAINER_PATHS = {
    "/app/files/northwind.sql",
    "/app/files/example_dataset.sql",
}
DISALLOWED_REPO_PATHS = {
    "files/northwind.sql",
    "files/example_dataset.sql",
}
CHECK_FILES = (
    Path("docker-compose.yaml"),
    Path("docker-compose.dev.yaml"),
    Path("docker-compose.tools.yaml"),
    Path("docker-compose.tools.dev.yaml"),
    Path("Makefile"),
    Path("README.md"),
    Path("docs/domains/operations/testing_matrix.md"),
)

PATH_TOKEN_RE = re.compile(r"(?:/app(?:/[A-Za-z0-9_.-]+)+\.(?:sql)|(?:files/)?[A-Za-z0-9_.-]+\.sql)")


def _line_matches(path: Path) -> list[tuple[int, str]]:
    matches: list[tuple[int, str]] = []
    text = path.read_text(encoding="utf-8")
    for line_no, line in enumerate(text.splitlines(), start=1):
        if "northwind.sql" in line or "example_dataset.sql" in line:
            matches.append((line_no, line))
    return matches


def main() -> int:
    errors: list[str] = []

    if not CANONICAL_DATASET_FILE.exists():
        errors.append(f"missing canonical dataset file: {CANONICAL_DATASET_FILE}")
    elif CANONICAL_DATASET_FILE.stat().st_size == 0:
        errors.append(f"canonical dataset file is empty: {CANONICAL_DATASET_FILE}")

    if Path("files/northwind.sql").exists():
        errors.append("duplicate dataset file must not exist: files/northwind.sql")

    configured_paths: set[str] = set()

    for path in CHECK_FILES:
        if not path.exists():
            continue
        for line_no, line in _line_matches(path):
            for token in PATH_TOKEN_RE.findall(line):
                if not token.endswith(".sql"):
                    continue
                configured_paths.add(token)
                if token in DISALLOWED_CONTAINER_PATHS or token in DISALLOWED_REPO_PATHS:
                    errors.append(f"{path}:{line_no} disallowed dataset path: {token}")

    allowed_tokens = {CANONICAL_CONTAINER_PATH, CANONICAL_DATASET_FILE.as_posix()}
    conflicting = sorted(p for p in configured_paths if p not in allowed_tokens)
    if conflicting:
        errors.append("conflicting dataset path references found: " + ", ".join(conflicting))

    if errors:
        print("Dataset seed path guard failed:")
        for error in errors:
            print(f" - {error}")
        return 1

    print("Dataset seed path guard passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
