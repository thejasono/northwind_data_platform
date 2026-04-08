from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass
class RuleResult:
    rule_id: str
    status: str
    mandatory: bool
    deprecated: bool
    exit_code: int
    duration_ms: int
    message: str = ""
    command: list[str] = field(default_factory=list)


@dataclass
class GateResult:
    gate: str
    ok: bool
    started_at: str
    finished_at: str
    rules: list[RuleResult]

    @property
    def exit_code(self) -> int:
        return 0 if self.ok else 1


def now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def to_json_payload(result: GateResult) -> str:
    return json.dumps(
        {
            "gate": result.gate,
            "ok": result.ok,
            "started_at": result.started_at,
            "finished_at": result.finished_at,
            "exit_code": result.exit_code,
            "rules": [asdict(r) for r in result.rules],
        },
        indent=2,
        sort_keys=True,
    )


def print_gate_result(result: GateResult) -> None:
    print(to_json_payload(result))
