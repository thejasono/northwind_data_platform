#!/usr/bin/env python3
from __future__ import annotations

from pathlib import Path

TARGET_DIRS = [Path("scripts/ci"), Path("scripts/ops"), Path("scripts/security")]
EXPECTED_SHEBANG = "#!/usr/bin/env bash"


def main() -> int:
    violations: list[str] = []
    for base in TARGET_DIRS:
        for script in sorted(base.glob("*.sh")):
            lines = script.read_text(encoding="utf-8").splitlines()
            if not lines or lines[0].strip() != EXPECTED_SHEBANG:
                violations.append(f"{script}: first line must be '{EXPECTED_SHEBANG}'")
            content = "\n".join(lines)
            if "source \"${SCRIPT_DIR}/../lib/shell/common.sh\"" not in content:
                violations.append(f"{script}: must source scripts/lib/shell/common.sh")
            if "set -euo pipefail" not in content:
                violations.append(f"{script}: must enable strict mode with 'set -euo pipefail'")

    if violations:
        print("Shell policy violations detected:")
        for violation in violations:
            print(f" - {violation}")
        return 1

    print("Shell policy check passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
