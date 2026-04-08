#!/usr/bin/env python3
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REVISION_RE = re.compile(r'^revision\s*=\s*["\']([^"\']+)["\']', re.MULTILINE)
DOWN_RE = re.compile(r"^down_revision\s*=\s*(.+)$", re.MULTILINE)


def parse_down_revision(expr: str) -> list[str]:
    expr = expr.strip()
    if expr == "None":
        return []
    if expr.startswith(("'", '"')):
        return [expr.strip("'\" ")]
    if expr.startswith("("):
        return re.findall(r"['\"]([^'\"]+)['\"]", expr)
    raise ValueError(f"Unsupported down_revision expression: {expr}")


def load_graph(directory: Path) -> tuple[set[str], dict[str, list[str]]]:
    revisions: set[str] = set()
    edges: dict[str, list[str]] = {}

    for path in sorted(directory.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        revision_match = REVISION_RE.search(text)
        down_match = DOWN_RE.search(text)
        if not revision_match or not down_match:
            raise ValueError(f"Missing revision/down_revision in {path}")
        rev = revision_match.group(1)
        down = parse_down_revision(down_match.group(1))
        if rev in revisions:
            raise ValueError(f"Duplicate revision id {rev} in {path}")
        revisions.add(rev)
        edges[rev] = down
    return revisions, edges


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("directories", nargs="+", help="alembic versions directories")
    args = parser.parse_args()

    failed = False
    for directory_arg in args.directories:
        directory = Path(directory_arg)
        revisions, edges = load_graph(directory)
        missing = [
            (rev, parent)
            for rev, parents in edges.items()
            for parent in parents
            if parent not in revisions
        ]
        if missing:
            failed = True
            for rev, parent in missing:
                print(
                    f"[ERROR] {directory}: revision '{rev}' points to missing down_revision '{parent}'"
                )
        else:
            print(
                f"[OK] {directory}: {len(revisions)} revisions, no dangling down_revision references"
            )

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
