#!/usr/bin/env python3
from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path
import sys


if __package__ in {None, ""}:
    script_path = Path(__file__).resolve()
    scripts_index = script_path.parts.index("scripts")
    repo_root = Path(*script_path.parts[:scripts_index])
    sys.path.insert(0, str(repo_root))

from scripts.ci.lib.paths import RULES_CATALOG


MATRIX_PATH = Path("scripts/ci/migration/rule_parity_matrix.json")
CATALOG_PATH = RULES_CATALOG
LEGACY_REF = "7ba3329"


def _load_catalog() -> dict[str, dict]:
    payload = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    return {item["rule_id"]: item for item in payload}


def _run(command: list[str], cwd: Path) -> tuple[int, str]:
    proc = subprocess.run(command, capture_output=True, text=True, timeout=90, cwd=str(cwd))
    diag = (proc.stderr.strip() or proc.stdout.strip()).splitlines()
    return proc.returncode, (diag[0] if diag else "")


def main() -> int:
    matrix = json.loads(MATRIX_PATH.read_text(encoding="utf-8"))
    catalog_by_rule = _load_catalog()
    results: list[dict[str, object]] = []

    with tempfile.TemporaryDirectory(prefix="ci-parity-worktree-") as tmp:
        legacy_dir = Path(tmp) / "legacy"
        subprocess.run(["git", "worktree", "add", "--detach", str(legacy_dir), LEGACY_REF], check=True)
        try:
            for row in matrix:
                rule_id = row["rule_id"]
                legacy_module = row["legacy_module"]
                rec = catalog_by_rule[rule_id]

                new_cmd = list(rec["command"])
                legacy_cmd = list(new_cmd)
                if legacy_cmd and legacy_cmd[0] == "python" and len(legacy_cmd) > 1:
                    legacy_cmd[1] = legacy_module

                legacy_target = legacy_dir / legacy_module
                if not legacy_target.exists():
                    results.append(
                        {
                            "rule_id": rule_id,
                            "legacy_exit": None,
                            "new_exit": None,
                            "classification": "unavailable_legacy",
                            "details": f"legacy module missing: {legacy_module}",
                        }
                    )
                    continue

                legacy_exit, legacy_diag = _run(legacy_cmd, legacy_dir)
                new_exit, new_diag = _run(new_cmd, Path.cwd())
                same_exit = legacy_exit == new_exit
                same_diag = legacy_diag == new_diag
                equivalent = same_exit and (same_diag or (legacy_exit == 0 and new_exit == 0))
                classification = "equivalent" if equivalent else "different"
                results.append(
                    {
                        "rule_id": rule_id,
                        "legacy_exit": legacy_exit,
                        "new_exit": new_exit,
                        "legacy_diag": legacy_diag,
                        "new_diag": new_diag,
                        "classification": classification,
                    }
                )
        finally:
            subprocess.run(["git", "worktree", "remove", "--force", str(legacy_dir)], check=False)

    out = Path("artifacts/ci_rule_parity_results.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")

    diffs = [r for r in results if r.get("classification") in {"different", "unavailable_legacy"}]
    print(f"Parity compared for {len(results)} rules; differences={len(diffs)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
