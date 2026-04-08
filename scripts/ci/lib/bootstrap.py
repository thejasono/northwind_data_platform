from __future__ import annotations

import sys
from pathlib import Path


def find_repo_root(start: Path) -> Path:
    """Return the nearest ancestor containing `.git`.

    Falls back to the filesystem root if `.git` is unavailable.
    """
    current = start.resolve()
    if current.is_file():
        current = current.parent
    while current != current.parent:
        if (current / ".git").exists():
            return current
        current = current.parent
    return start.resolve().parent if start.resolve().is_file() else start.resolve()


def ensure_repo_root_on_path(source_file: str | Path) -> Path:
    repo_root = find_repo_root(Path(source_file))
    repo_root_str = str(repo_root)
    if repo_root_str not in sys.path:
        sys.path.insert(0, repo_root_str)
    return repo_root
