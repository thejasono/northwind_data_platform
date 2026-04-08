from __future__ import annotations

import ast
import json
import shutil
import subprocess
import sys
from pathlib import Path

from scripts.ci.lib.output import GateResult, RuleResult, to_json_payload

REPO_ROOT = Path(__file__).resolve().parents[2]

EXPECTED_GATES = [
    "gate_api_quality",
    "gate_data_migrations",
    "gate_governance_release",
    "gate_operations_performance",
    "gate_repo_hygiene",
    "gate_runtime_contracts",
    "gate_security_baseline",
]

REQUIRED_RULE_KEYS = {"rule_id", "gate", "command"}
ALLOWED_RULE_KEYS = REQUIRED_RULE_KEYS | {"mandatory", "deprecated", "description"}
EXPECTED_GATE_OUTPUT_KEYS = {
    "exit_code",
    "finished_at",
    "gate",
    "ok",
    "rules",
    "started_at",
}
EXPECTED_RULE_OUTPUT_KEYS = {
    "command",
    "deprecated",
    "duration_ms",
    "exit_code",
    "mandatory",
    "message",
    "rule_id",
    "status",
}


def test_gate_names_contract_is_frozen() -> None:
    tree = ast.parse((REPO_ROOT / "scripts/ci/rule_catalog.py").read_text(encoding="utf-8"))
    allowed_gates_node = next(
        node for node in tree.body if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", "") == "ALLOWED_GATES"
    )
    assert isinstance(allowed_gates_node.value, ast.Tuple)
    allowed_gates = [elt.value for elt in allowed_gates_node.value.elts if isinstance(elt, ast.Constant)]
    assert sorted(allowed_gates) == EXPECTED_GATES

    rules = json.loads((REPO_ROOT / "scripts/ci/catalog/rules_catalog.json").read_text(encoding="utf-8"))
    observed_gates = sorted({rule["gate"] for rule in rules})
    assert observed_gates == EXPECTED_GATES


def test_cli_contract_requires_gate_or_all() -> None:
    tree = ast.parse((REPO_ROOT / "scripts/ci/gates.py").read_text(encoding="utf-8"))
    add_argument_calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "add_argument"
    ]
    gate_calls = [
        call
        for call in add_argument_calls
        if call.args and isinstance(call.args[0], ast.Constant) and call.args[0].value == "gate"
    ]
    assert len(gate_calls) == 1
    gate_call = gate_calls[0]

    choices_kw = next((kw for kw in gate_call.keywords if kw.arg == "choices"), None)
    assert choices_kw is not None
    assert isinstance(choices_kw.value, ast.BinOp)
    assert isinstance(choices_kw.value.op, ast.Add)
    assert isinstance(choices_kw.value.left, ast.Name)
    assert choices_kw.value.left.id == "GATES"
    assert isinstance(choices_kw.value.right, ast.List)
    assert [elt.value for elt in choices_kw.value.right.elts if isinstance(elt, ast.Constant)] == ["all"]


def test_rules_catalog_schema_contract_is_frozen() -> None:
    rules = json.loads((REPO_ROOT / "scripts/ci/catalog/rules_catalog.json").read_text(encoding="utf-8"))
    assert isinstance(rules, list)
    for rule in rules:
        assert REQUIRED_RULE_KEYS.issubset(rule.keys())
        assert set(rule).issubset(ALLOWED_RULE_KEYS)


def test_gate_output_schema_contract_is_frozen() -> None:
    payload = json.loads(
        to_json_payload(
            GateResult(
                gate="gate_repo_hygiene",
                ok=True,
                started_at="2026-01-01T00:00:00+00:00",
                finished_at="2026-01-01T00:00:01+00:00",
                rules=[
                    RuleResult(
                        rule_id="sample_rule",
                        status="pass",
                        mandatory=True,
                        deprecated=False,
                        exit_code=0,
                        duration_ms=10,
                        message="",
                        command=["python", "scripts/ci/rules/check_sample.py"],
                    )
                ],
            )
        )
    )
    assert set(payload.keys()) == EXPECTED_GATE_OUTPUT_KEYS
    assert isinstance(payload["rules"], list)
    assert payload["rules"], "rules output must not be empty for schema check"
    assert set(payload["rules"][0].keys()) == EXPECTED_RULE_OUTPUT_KEYS


def test_non_equivalent_parity_rows_require_owner_disposition_reason() -> None:
    matrix = json.loads((REPO_ROOT / "scripts/ci/migration/rule_parity_matrix.json").read_text(encoding="utf-8"))
    non_equivalent = [row for row in matrix if row.get("parity_status") != "equivalent"]
    assert non_equivalent, "expected at least one non-equivalent row"
    for row in non_equivalent:
        assert str(row.get("owner", "")).strip()
        assert str(row.get("disposition", "")).strip()
        assert str(row.get("reason", "")).strip()


def test_rule_catalog_integrity_fails_when_non_equivalent_disposition_missing(tmp_path) -> None:
    catalog_path = REPO_ROOT / "scripts/ci/catalog/rules_catalog.json"
    matrix = json.loads((REPO_ROOT / "scripts/ci/migration/rule_parity_matrix.json").read_text(encoding="utf-8"))
    for row in matrix:
        if row.get("parity_status") != "equivalent":
            row.pop("disposition", None)
            break
    bad_matrix = tmp_path / "bad_matrix.json"
    bad_matrix.write_text(json.dumps(matrix), encoding="utf-8")

    result = subprocess.run(
        [
            sys.executable,
            "scripts/ci/rules/governance/check_rule_catalog_integrity.py",
            "--catalog",
            str(catalog_path),
            "--matrix",
            str(bad_matrix),
        ],
        capture_output=True,
        text=True,
        check=False,
        cwd=str(REPO_ROOT),
    )
    assert result.returncode == 1
    assert "requires non-empty disposition" in result.stderr


def test_rule_catalog_integrity_accepts_resolvable_executable_command(tmp_path) -> None:
    executable = shutil.which("bash") or shutil.which("sh")
    assert executable, "expected a shell executable to exist on PATH for this test"

    catalog = json.loads((REPO_ROOT / "scripts/ci/catalog/rules_catalog.json").read_text(encoding="utf-8"))
    matrix = json.loads((REPO_ROOT / "scripts/ci/migration/rule_parity_matrix.json").read_text(encoding="utf-8"))
    catalog.append(
        {
            "rule_id": "bootstrap_exec_resolution",
            "gate": "gate_repo_hygiene",
            "command": [Path(executable).name, "-c", "echo ok"],
            "mandatory": False,
            "deprecated": False,
            "description": "bootstrap executable resolution regression",
        }
    )
    matrix.append(
        {
            "rule_id": "bootstrap_exec_resolution",
            "legacy_module": "legacy.placeholder",
            "new_module": "scripts/ci/rules/governance/check_no_duplicate_helpers.py",
            "parity_status": "equivalent",
        }
    )
    catalog_path = tmp_path / "rules_catalog.json"
    matrix_path = tmp_path / "rule_parity_matrix.json"
    catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
    matrix_path.write_text(json.dumps(matrix), encoding="utf-8")

    result = subprocess.run(
        [
            sys.executable,
            "scripts/ci/rules/governance/check_rule_catalog_integrity.py",
            "--catalog",
            str(catalog_path),
            "--matrix",
            str(matrix_path),
        ],
        capture_output=True,
        text=True,
        check=False,
        cwd=str(REPO_ROOT),
    )
    assert result.returncode == 0


def test_rule_catalog_integrity_rejects_missing_executable_command(tmp_path) -> None:
    catalog = json.loads((REPO_ROOT / "scripts/ci/catalog/rules_catalog.json").read_text(encoding="utf-8"))
    matrix = json.loads((REPO_ROOT / "scripts/ci/migration/rule_parity_matrix.json").read_text(encoding="utf-8"))
    catalog.append(
        {
            "rule_id": "bootstrap_exec_resolution",
            "gate": "gate_repo_hygiene",
            "command": ["definitely_missing_executable_012345"],
            "mandatory": False,
            "deprecated": False,
            "description": "bootstrap executable resolution regression",
        }
    )
    matrix.append(
        {
            "rule_id": "bootstrap_exec_resolution",
            "legacy_module": "legacy.placeholder",
            "new_module": "scripts/ci/rules/governance/check_no_duplicate_helpers.py",
            "parity_status": "equivalent",
        }
    )
    catalog_path = tmp_path / "rules_catalog.json"
    matrix_path = tmp_path / "rule_parity_matrix.json"
    catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
    matrix_path.write_text(json.dumps(matrix), encoding="utf-8")

    result = subprocess.run(
        [
            sys.executable,
            "scripts/ci/rules/governance/check_rule_catalog_integrity.py",
            "--catalog",
            str(catalog_path),
            "--matrix",
            str(matrix_path),
        ],
        capture_output=True,
        text=True,
        check=False,
        cwd=str(REPO_ROOT),
    )
    assert result.returncode == 1
    assert "command target is not executable/present" in result.stderr
