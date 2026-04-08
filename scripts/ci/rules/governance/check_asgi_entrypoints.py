#!/usr/bin/env python3
"""Validate configured ASGI app targets resolve to importable objects and ban legacy targets."""

from __future__ import annotations

import importlib
import os
import re
from pathlib import Path
import sys

if __package__ in {None, ""}:
    script_path = Path(__file__).resolve()
    scripts_index = script_path.parts.index("scripts")
    repo_root = Path(*script_path.parts[:scripts_index])
    sys.path.insert(0, str(repo_root))


STRICT_TARGET_PATTERN = re.compile(r"([A-Za-z_][\w\.]*):([A-Za-z_][\w]*)")

DEPLOYMENT_MANIFESTS = [
    "Dockerfile",
    "docker-compose.prod.yaml",
    ".github/workflows/cd.yml",
]
EXPECTED_TARGET = "app.runtime.main:app"
FORBIDDEN_TARGET = "app.main:app"


def _validate_target(target: str) -> str | None:
    match = STRICT_TARGET_PATTERN.fullmatch(target)
    if not match:
        return f"Invalid ASGI target format: {target}"

    module_name, attr_name = match.groups()
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:  # noqa: BLE001
        return f"Unable to import module '{module_name}' from target '{target}': {exc}"

    if not hasattr(module, attr_name):
        return f"Module '{module_name}' does not expose attribute '{attr_name}' for target '{target}'"

    return None


def main() -> int:
    os.environ.setdefault("ENV", "local")
    failures: list[str] = []

    import_error = _validate_target(EXPECTED_TARGET)
    if import_error:
        failures.append(import_error)

    for manifest in DEPLOYMENT_MANIFESTS:
        path = Path(manifest)
        if not path.exists():
            failures.append(f"Missing deployment manifest: {manifest}")
            continue

        content = path.read_text(encoding="utf-8")
        if EXPECTED_TARGET not in content:
            failures.append(
                f"{manifest} does not reference expected ASGI target '{EXPECTED_TARGET}'"
            )
        if FORBIDDEN_TARGET in content:
            failures.append(
                f"{manifest} references forbidden legacy ASGI target '{FORBIDDEN_TARGET}'"
            )

    if failures:
        print("ASGI entrypoint guard failed:", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1

    print("ASGI entrypoint guard passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
