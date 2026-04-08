#!/usr/bin/env python3
"""Enforce tracked `.env` policy with strict/lenient modes."""

from __future__ import annotations

import os
import subprocess
import sys


def _is_lenient_mode() -> bool:
    raw = os.getenv("ALLOW_TRACKED_DOTENV", "")
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def main() -> int:
    result = subprocess.run(
        ["git", "ls-files", "--error-unmatch", ".env"],
        capture_output=True,
        text=True,
        check=False,
    )

    if result.returncode == 0:
        if _is_lenient_mode():
            print("WARN: `.env` is tracked by git (lenient mode: ALLOW_TRACKED_DOTENV=true).")
            return 0
        print("FAIL: `.env` is tracked by git (strict mode).")
        return 1

    print("OK: `.env` is not tracked by git.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
