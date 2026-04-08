#!/usr/bin/env python3
"""Fail CI if tenant-sensitive code bypasses tenant guard helpers."""
from __future__ import annotations

import ast
import sys
from pathlib import Path


if __package__ in {None, ""}:
    script_path = Path(__file__).resolve()
    scripts_index = script_path.parts.index("scripts")
    repo_root = Path(*script_path.parts[:scripts_index])
    sys.path.insert(0, str(repo_root))

from scripts.ci.lib.paths import TENANT_GUARD_EXCEPTIONS
from scripts.ci.lib.reporting import report_failures


TARGET_DIRS = [Path("app/api/routes"), Path("app/db/repositories")]
EXCEPTIONS_FILE = TENANT_GUARD_EXCEPTIONS
REQUIRED_GUARDS = {
    "enforce_scoped_customer_access",
    "enforce_global_customer_derived_read_access",
}
TENANT_PARAM_HINTS = {"customer", "tenant", "auth_context", "principal"}
TENANT_CALL_HINTS = {
    "create_order",
    "list_orders",
    "update_order",
    "delete_order",
    "fetch_orders",
    "get_orders",
    "list_inventory_levels",
    "fetch_inventory_levels",
    "execute",
    "executemany",
    "fetchone",
    "fetchall",
    "cursor",
}


def _call_name(node: ast.Call) -> str | None:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def _node_mentions_tenant(node: ast.AST) -> bool:
    for child in ast.walk(node):
        if isinstance(child, ast.Name) and any(
            hint in child.id.lower() for hint in TENANT_PARAM_HINTS
        ):
            return True
        if isinstance(child, ast.Constant) and isinstance(child.value, str):
            lowered = child.value.lower()
            if "customer" in lowered or "tenant" in lowered:
                return True
    return False


def _is_tenant_sensitive(fn: ast.FunctionDef) -> bool:
    names = [arg.arg.lower() for arg in fn.args.args]
    if any(any(hint in name for hint in TENANT_PARAM_HINTS) for name in names):
        return True
    for node in ast.walk(fn):
        if isinstance(node, ast.Call):
            call_name = _call_name(node)
            if call_name and call_name.lower() in TENANT_CALL_HINTS:
                return True
            if _node_mentions_tenant(node):
                return True
    return False


def _has_direct_data_access(fn: ast.FunctionDef) -> bool:
    for node in ast.walk(fn):
        if isinstance(node, ast.Call):
            name = _call_name(node)
            if name and name.lower() in {
                "execute",
                "executemany",
                "fetchone",
                "fetchall",
                "cursor",
            }:
                return True
    return False


def _should_enforce(path: Path, fn: ast.FunctionDef) -> bool:
    file_name = path.name
    if file_name == "customer_scope.py":
        return False
    path_text = path.as_posix()
    if "app/api/routes" in path_text:
        return _has_direct_data_access(fn)
    return True


def _build_helper_guard_map(tree: ast.Module) -> dict[str, bool]:
    helper_map: dict[str, bool] = {}
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef):
            continue
        helper_map[node.name] = any(
            isinstance(call, ast.Call) and (_call_name(call) in REQUIRED_GUARDS)
            for call in ast.walk(node)
        )

    changed = True
    while changed:
        changed = False
        for node in tree.body:
            if not isinstance(node, ast.FunctionDef):
                continue
            if helper_map.get(node.name):
                continue
            for call in ast.walk(node):
                if not isinstance(call, ast.Call):
                    continue
                name = _call_name(call)
                if name and helper_map.get(name):
                    helper_map[node.name] = True
                    changed = True
                    break
    return helper_map


def _load_exceptions(path: Path) -> dict[str, tuple[str, str]]:
    if not path.exists():
        raise FileNotFoundError(f"missing tenant exception allowlist: {path}")

    rules: dict[str, tuple[str, str]] = {}
    for index, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [part.strip() for part in line.split("|", 2)]
        if len(parts) != 3 or not all(parts):
            raise ValueError(
                f"invalid exception format at {path}:{index}; expected '<file>::<function>|<reason>|<owner>'"
            )
        key, reason, owner = parts
        rules[key] = (reason, owner)
    return rules


def _scan_file(path: Path, allowed: dict[str, tuple[str, str]]) -> list[str]:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    helper_guard_map = _build_helper_guard_map(tree)
    failures: list[str] = []

    for node in tree.body:
        if not isinstance(node, ast.FunctionDef):
            continue
        if node.name.startswith("_"):
            continue
        if not _is_tenant_sensitive(node):
            continue
        if not _should_enforce(path, node):
            continue

        key = f"{path.as_posix()}::{node.name}"
        if key in allowed:
            continue

        guarded = helper_guard_map.get(node.name, False)
        if not guarded:
            failures.append(key)
    return failures


def main() -> int:
    try:
        allowlist = _load_exceptions(EXCEPTIONS_FILE)
    except (FileNotFoundError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    failures: list[str] = []
    for target in TARGET_DIRS:
        for path in sorted(target.glob("*.py")):
            failures.extend(_scan_file(path, allowlist))

    formatted_failures = [f"missing tenant guard in {failure}" for failure in failures]
    return report_failures(
        "Tenant guardrail check",
        formatted_failures,
        "Tenant guardrail check passed.",
    )


if __name__ == "__main__":
    raise SystemExit(main())
