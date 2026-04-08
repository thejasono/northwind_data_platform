#!/usr/bin/env python3
"""Ensure protected write routes require idempotency_for_write unless exempted."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path


if __package__ in {None, ""}:
    script_path = Path(__file__).resolve()
    scripts_index = script_path.parts.index("scripts")
    repo_root = Path(*script_path.parts[:scripts_index])
    sys.path.insert(0, str(repo_root))

from scripts.ci.lib.paths import POLICY_EXEMPTIONS


EXEMPTIONS_FILE = POLICY_EXEMPTIONS
PROTECTED_PREFIX = "/api/v1/"
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _load_exemptions(path: Path) -> dict[str, dict[str, str]]:
    if not path.exists():
        raise FileNotFoundError(f"missing policy exemptions file: {path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    exemptions = payload.get("idempotency_write_exemptions", [])
    parsed: dict[str, dict[str, str]] = {}
    for item in exemptions:
        route = item.get("route", "")
        if not route:
            continue
        parsed[route] = {
            "reason": item.get("reason", ""),
            "owner": item.get("owner", ""),
        }
    return parsed


def iter_routes():
    os.environ.setdefault("ENV", "local")
    from app.runtime.main import app

    return app.routes


def _has_idempotency_dependency(route) -> bool:
    dependant = getattr(route, "dependant", None)
    if dependant is None:
        return False
    for dep in getattr(dependant, "dependencies", []):
        if getattr(dep.call, "__name__", "") == "idempotency_for_write":
            return True
    return False


def main() -> int:
    try:
        exemptions = _load_exemptions(EXEMPTIONS_FILE)
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    failures: list[str] = []
    for route in iter_routes():
        path = getattr(route, "path", "")
        methods = set(getattr(route, "methods", set())) - {"HEAD", "OPTIONS"}
        if not path.startswith(PROTECTED_PREFIX):
            continue
        for method in sorted(methods):
            if method not in WRITE_METHODS:
                continue
            route_key = f"{method} {path}"
            if route_key in exemptions:
                data = exemptions[route_key]
                if not data.get("reason") or not data.get("owner"):
                    failures.append(f"{route_key}: exemption missing reason/owner")
                continue
            if not _has_idempotency_dependency(route):
                failures.append(
                    f"{route_key}: missing idempotency_for_write dependency"
                )

    if failures:
        print("Write idempotency policy check failed:", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1

    print("Write idempotency policy check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
