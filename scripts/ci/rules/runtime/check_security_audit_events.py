#!/usr/bin/env python3
"""Static contract checker for emit_security_audit_event callsites.

What this catches:
- event_type outside app.observability.security_audit.EventType members.
- Missing required audit fields.
- Obvious secret/header literals logged as unredacted fields.

What this does not catch:
- Dynamic event_type values assembled at runtime.
- Sensitive values produced indirectly from variables.
"""
from __future__ import annotations

import ast
import os
from pathlib import Path
import sys



if __package__ in {None, ""}:
    script_path = Path(__file__).resolve()
    scripts_index = script_path.parts.index("scripts")
    repo_root = Path(*script_path.parts[:scripts_index])
    sys.path.insert(0, str(repo_root))

os.environ.setdefault("ENV", "local")

from app.observability.security_audit import REQUIRED_FIELDS, EventType  # noqa: E402

TARGET_FILES = [
    Path("app/core/dependencies.py"),
    Path("app/auth/store.py"),
]

FORBIDDEN_FIELD_NAMES = {
    "authorization",
    "x_api_key",
    "x-api-key",
    "api_key",
    "secret",
    "password",
    "token",
}
FORBIDDEN_LITERAL_FRAGMENTS = ("bearer ", "sk_live", "x-api-key", "authorization")


def _event_type_valid(node: ast.AST) -> bool:
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        if node.value.id == "EventType":
            return node.attr in EventType.__members__
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value in {member.value for member in EventType}
    return False


def _iter_emit_calls(tree: ast.AST):
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "emit_security_audit_event"
        ):
            yield node


def _is_redaction_call(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "redact_headers"
    )


def _literal_contains_secret(value: ast.AST) -> bool:
    if isinstance(value, ast.Constant) and isinstance(value.value, str):
        lowered = value.value.lower()
        return any(fragment in lowered for fragment in FORBIDDEN_LITERAL_FRAGMENTS)
    return False


def check_file(path: Path) -> list[str]:
    failures: list[str] = []
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    calls = list(_iter_emit_calls(tree))
    if not calls:
        failures.append(f"{path}: missing emit_security_audit_event(...) call sites")
        return failures

    for call in calls:
        line = call.lineno
        if not call.args:
            failures.append(f"{path}:{line}: missing event_type positional argument")
            continue

        if not _event_type_valid(call.args[0]):
            failures.append(
                f"{path}:{line}: invalid event_type; use EventType.<MEMBER> or literal in EventType values"
            )

        keyword_names = {kw.arg for kw in call.keywords if kw.arg is not None}
        missing = sorted(REQUIRED_FIELDS - keyword_names)
        if missing:
            failures.append(
                f"{path}:{line}: missing required fields: {', '.join(missing)}"
            )

        for kw in call.keywords:
            if kw.arg is None:
                continue
            lowered = kw.arg.lower()
            if lowered in FORBIDDEN_FIELD_NAMES or any(
                fragment in lowered for fragment in ("secret", "password", "token")
            ):
                failures.append(
                    f"{path}:{line}: forbidden sensitive field `{kw.arg}` in audit event payload"
                )
            if kw.arg == "transport_headers" and not _is_redaction_call(kw.value):
                failures.append(
                    f"{path}:{line}: transport_headers must be provided via redact_headers(...)"
                )
            if _literal_contains_secret(kw.value):
                failures.append(
                    f"{path}:{line}: suspicious literal value in `{kw.arg}`; redact or remove secret-like material"
                )

    return failures


def main() -> int:
    failures: list[str] = []
    for path in TARGET_FILES:
        if not path.exists():
            failures.append(f"missing target file: {path}")
            continue
        failures.extend(check_file(path))

    if failures:
        print("Security audit event contract check failed:", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1

    print("Security audit event contract check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
