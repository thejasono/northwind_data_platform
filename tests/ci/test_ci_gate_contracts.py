from __future__ import annotations

import json
from pathlib import Path

from tests.helpers.ci_checker import load_catalog, run_gate_cli


EXPECTED_GATES = {
    "gate_api_quality",
    "gate_data_migrations",
    "gate_governance_release",
    "gate_operations_performance",
    "gate_repo_hygiene",
    "gate_runtime_contracts",
    "gate_security_baseline",
}


def test_cli_accepts_single_gate_and_emits_payload_shape() -> None:
    result = run_gate_cli("gate_repo_hygiene")
    assert result.returncode in {0, 1}
    payload = json.loads(result.stdout)
    assert payload["gate"] == "gate_repo_hygiene"
    assert set(payload) == {"exit_code", "finished_at", "gate", "ok", "rules", "started_at"}


def test_cli_all_runs_every_gate() -> None:
    result = run_gate_cli("all")
    assert result.returncode in {0, 1}
    decoder = json.JSONDecoder()
    idx = 0
    raw = result.stdout
    chunks: list[dict[str, object]] = []
    while idx < len(raw):
        while idx < len(raw) and raw[idx].isspace():
            idx += 1
        if idx >= len(raw):
            break
        payload, next_idx = decoder.raw_decode(raw, idx)
        chunks.append(payload)
        idx = next_idx
    observed = {str(item["gate"]) for item in chunks}
    assert observed == EXPECTED_GATES


def test_catalog_validation_failure_modes(tmp_path) -> None:
    bad = tmp_path / "rules_catalog.json"
    bad.write_text(json.dumps([{"rule_id": "x", "gate": "bad", "command": ["python", "x.py"]}]), encoding="utf-8")

    from scripts.ci.rule_catalog import load_rules

    try:
        load_rules(path=bad)
    except ValueError as exc:
        assert "invalid gate" in str(exc)
    else:
        raise AssertionError("expected invalid gate ValueError")


def test_parity_fixtures_exist_for_all_gates() -> None:
    gates = sorted({str(row["gate"]) for row in load_catalog()})
    for gate in gates:
        assert Path(f"tests/fixtures/ci_parity/{gate}_pass.json").exists()
        assert Path(f"tests/fixtures/ci_parity/{gate}_fail.json").exists()
