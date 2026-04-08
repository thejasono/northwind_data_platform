from __future__ import annotations

import json
from pathlib import Path

try:
    from .lib.rules import RuleSpec
    from .lib.paths import RULES_CATALOG
except ImportError:  # script execution path
    from lib.rules import RuleSpec
    from lib.paths import RULES_CATALOG

ALLOWED_GATES: tuple[str, ...] = (
    "gate_repo_hygiene",
    "gate_data_migrations",
    "gate_security_baseline",
    "gate_runtime_contracts",
    "gate_operations_performance",
    "gate_api_quality",
    "gate_governance_release",
)

CATALOG_PATH = RULES_CATALOG


def _validate_record(record: object, index: int) -> dict[str, object]:
    if not isinstance(record, dict):
        raise ValueError(f"catalog entry #{index} must be an object")
    return record


def load_rules(path: Path = CATALOG_PATH) -> list[RuleSpec]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("rules catalog root must be a JSON array")

    rules: list[RuleSpec] = []
    seen_ids: set[str] = set()

    for i, item in enumerate(raw, start=1):
        rec = _validate_record(item, i)
        rule_id = rec.get("rule_id")
        gate = rec.get("gate")
        command = rec.get("command")

        if not isinstance(rule_id, str) or not rule_id.strip():
            raise ValueError(f"catalog entry #{i} has invalid rule_id")
        if rule_id in seen_ids:
            raise ValueError(f"duplicate rule_id detected: {rule_id}")
        seen_ids.add(rule_id)

        if not isinstance(gate, str) or gate not in ALLOWED_GATES:
            raise ValueError(f"rule {rule_id} has invalid gate: {gate}")

        if not isinstance(command, list) or not command:
            raise ValueError(f"rule {rule_id} command must be a non-empty array")
        if not all(isinstance(part, str) for part in command):
            raise ValueError(f"rule {rule_id} command entries must be strings")

        rules.append(
            RuleSpec(
                rule_id=rule_id,
                gate=gate,
                command=command,
                mandatory=bool(rec.get("mandatory", True)),
                deprecated=bool(rec.get("deprecated", False)),
                description=str(rec.get("description", "")),
            )
        )

    return rules


RULES: list[RuleSpec] = load_rules()
BY_ID = {r.rule_id: r for r in RULES}
BY_GATE: dict[str, list[RuleSpec]] = {}
for rule in RULES:
    BY_GATE.setdefault(rule.gate, []).append(rule)

GATES = sorted(BY_GATE)
