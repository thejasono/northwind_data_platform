from __future__ import annotations

import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from .output import RuleResult


@dataclass(frozen=True)
class RuleSpec:
    rule_id: str
    gate: str
    command: list[str]
    mandatory: bool = True
    deprecated: bool = False
    description: str = ""


def _resolve_command(command: list[str]) -> list[str]:
    cmd = command.copy()
    if cmd and cmd[0] == "python":
        cmd[0] = sys.executable
    return cmd


def run_rule(spec: RuleSpec) -> RuleResult:
    started = time.perf_counter()
    env = dict(os.environ)
    repo_root = str(Path(__file__).resolve().parents[3])
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = repo_root if not existing else f"{repo_root}{os.pathsep}{existing}"
    completed = subprocess.run(
        _resolve_command(spec.command),
        capture_output=True,
        text=True,
        env=env,
    )
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    message = (completed.stdout or "") + (completed.stderr or "")
    message = message.strip()
    status = "pass" if completed.returncode == 0 else "fail"
    return RuleResult(
        rule_id=spec.rule_id,
        status=status,
        mandatory=spec.mandatory,
        deprecated=spec.deprecated,
        exit_code=completed.returncode,
        duration_ms=elapsed_ms,
        message=message,
        command=spec.command,
    )
