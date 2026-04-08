from __future__ import annotations

import sys
from typing import Sequence


def report_failures(check_name: str, failures: Sequence[str], success_message: str) -> int:
    if failures:
        print(f"{check_name} failed:", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1

    print(success_message)
    return 0
