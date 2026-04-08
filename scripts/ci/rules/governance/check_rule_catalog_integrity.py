#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path
import sys


if __package__ in {None, ""}:
    script_path = Path(__file__).resolve()
    scripts_index = script_path.parts.index("scripts")
    repo_root = Path(*script_path.parts[:scripts_index])
    sys.path.insert(0, str(repo_root))

from scripts.ci.lib.paths import RULES_CATALOG


ALLOWED_GATES = {
    "gate_repo_hygiene",
    "gate_data_migrations",
    "gate_security_baseline",
    "gate_runtime_contracts",
    "gate_operations_performance",
    "gate_api_quality",
    "gate_governance_release",
}
ALLOWED_PARITY_STATUSES = {"equivalent", "intentional_stricter", "intentional_relaxation"}


def _is_executable_command(command: list[str]) -> bool:
    if not command:
        return False
    if command[0] == "python" and len(command) >= 2:
        return Path(command[1]).exists()
    if Path(command[0]).exists():
        return True
    return shutil.which(command[0]) is not None


def _validate_matrix(matrix: object) -> set[str]:
    if not isinstance(matrix, list):
        raise SystemExit("parity matrix root must be an array")

    matrix_rule_ids: set[str] = set()
    for row in matrix:
        if not isinstance(row, dict):
            raise SystemExit("parity matrix entries must be objects")
        rule_id = row.get("rule_id")
        new_module = row.get("new_module")
        parity_status = row.get("parity_status")
        if not isinstance(rule_id, str) or not rule_id:
            raise SystemExit("parity matrix entry missing valid rule_id")
        if not isinstance(new_module, str) or not new_module:
            raise SystemExit(f"parity matrix entry {rule_id} missing new_module")
        if not Path(new_module).exists():
            raise SystemExit(f"parity matrix entry {rule_id} points to missing module: {new_module}")
        if parity_status not in ALLOWED_PARITY_STATUSES:
            raise SystemExit(f"parity matrix entry {rule_id} has invalid parity_status: {parity_status}")
        if parity_status != "equivalent":
            owner = row.get("owner")
            disposition = row.get("disposition")
            reason = row.get("reason")
            if not isinstance(owner, str) or not owner.strip():
                raise SystemExit(f"parity matrix entry {rule_id} requires non-empty owner for non-equivalent status")
            if not isinstance(disposition, str) or not disposition.strip():
                raise SystemExit(f"parity matrix entry {rule_id} requires non-empty disposition for non-equivalent status")
            if not isinstance(reason, str) or not reason.strip():
                raise SystemExit(f"parity matrix entry {rule_id} requires non-empty reason for non-equivalent status")
        matrix_rule_ids.add(rule_id)

    return matrix_rule_ids


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog", default=str(RULES_CATALOG))
    parser.add_argument("--matrix", default="scripts/ci/migration/rule_parity_matrix.json")
    args = parser.parse_args(argv)

    catalog_path = Path(args.catalog)
    matrix_path = Path(args.matrix)

    payload = json.loads(catalog_path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise SystemExit("rules catalog root must be an array")

    seen_ids: set[str] = set()
    used_python_targets: set[Path] = set()
    duplicate_guard_found = False
    duplicate_guard_mandatory = False
    for i, item in enumerate(payload, start=1):
        if not isinstance(item, dict):
            raise SystemExit(f"entry #{i} must be an object")
        rule_id = item.get("rule_id")
        gate = item.get("gate")
        command = item.get("command")
        if not isinstance(rule_id, str) or not rule_id.strip():
            raise SystemExit(f"entry #{i} has invalid rule_id")
        if rule_id in seen_ids:
            raise SystemExit(f"duplicate rule_id: {rule_id}")
        seen_ids.add(rule_id)
        if gate not in ALLOWED_GATES:
            raise SystemExit(f"rule {rule_id} has invalid gate: {gate}")
        if not isinstance(command, list) or not command or not all(isinstance(p, str) for p in command):
            raise SystemExit(f"rule {rule_id} has invalid command; expected non-empty string array")
        if not _is_executable_command(command):
            raise SystemExit(f"rule {rule_id} command target is not executable/present: {command}")
        if command[0] == "python" and len(command) >= 2:
            used_python_targets.add(Path(command[1]))
        if rule_id == "no_duplicate_helpers":
            duplicate_guard_found = True
            duplicate_guard_mandatory = bool(item.get("mandatory", True))

    if not duplicate_guard_found:
        raise SystemExit("missing required no_duplicate_helpers rule")
    if not duplicate_guard_mandatory:
        raise SystemExit("no_duplicate_helpers must be mandatory")

    matrix = json.loads(matrix_path.read_text(encoding="utf-8"))
    matrix_rule_ids = _validate_matrix(matrix)

    missing_in_matrix = sorted(seen_ids - matrix_rule_ids)
    if missing_in_matrix:
        raise SystemExit(f"parity matrix missing rule_ids: {', '.join(missing_in_matrix)}")

    checker_files = {
        path for path in Path("scripts/ci/rules").glob("**/*.py") if path.name != "__init__.py" and "_shared" not in path.parts
    }
    orphaned = sorted(str(path) for path in checker_files - used_python_targets)
    if orphaned:
        raise SystemExit("orphaned checker modules found (not referenced by catalog): " + ", ".join(orphaned))

    print(f"Rule catalog integrity check passed ({len(payload)} rules)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
