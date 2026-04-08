from __future__ import annotations

import re
from pathlib import Path

REVISION_RE = re.compile(r'^revision\s*=\s*["\']([^"\']+)["\']', re.MULTILINE)


def test_alembic_revision_ids_fit_version_num_column() -> None:
    versions_dir = Path("migrations/versions")
    violations: list[str] = []

    for path in sorted(versions_dir.glob("*.py")):
        match = REVISION_RE.search(path.read_text(encoding="utf-8"))
        assert match is not None, f"Missing revision value in {path}"
        revision = match.group(1)
        if len(revision) > 32:
            violations.append(f"{path.name}: {revision} ({len(revision)} chars)")

    assert not violations, "Revision IDs longer than 32 chars: " + "; ".join(violations)
