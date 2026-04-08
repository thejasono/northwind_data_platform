from __future__ import annotations

import argparse
import os
import subprocess
from copy import deepcopy

try:
    from .lib.output import GateResult, now_utc_iso, print_gate_result
    from .lib.rules import run_rule
    from .rule_catalog import BY_GATE, GATES
except ImportError:  # script execution path
    from lib.output import GateResult, now_utc_iso, print_gate_result
    from lib.rules import run_rule
    from rule_catalog import BY_GATE, GATES


def _ensure_openapi_artifact(specs: list) -> None:
    requires_openapi = any("artifacts/openapi-current.json" in spec.command for spec in specs)
    output = "artifacts/openapi-current.json"
    if not requires_openapi:
        return
    if os.path.exists(output):
        return
    command = [
        os.environ.get("PYTHON", "python"),
        "scripts/ci/generate_runtime_openapi.py",
        "--output",
        output,
    ]
    try:
        subprocess.run(
            command,
            check=True,
            capture_output=True,
            text=True,
        )
    except subprocess.CalledProcessError as exc:
        stdout = (exc.stdout or "").strip()
        stderr = (exc.stderr or "").strip()
        details = []
        if stdout:
            details.append(f"stdout:\n{stdout}")
        if stderr:
            details.append(f"stderr:\n{stderr}")
        summary = "\n".join(details) if details else "no stdout/stderr captured"
        raise RuntimeError(f"OpenAPI artifact bootstrap failed.\n{summary}") from exc

    if not os.path.exists(output):
        raise RuntimeError(
            "OpenAPI artifact bootstrap completed without generating artifacts/openapi-current.json"
        )


def _run_gate(gate: str) -> int:
    specs = deepcopy(BY_GATE[gate])
    for spec in specs:
        if "--expected-commit-sha" in spec.command:
            idx = spec.command.index("--expected-commit-sha") + 1
            if idx < len(spec.command) and spec.command[idx] == "":
                spec.command[idx] = os.getenv("GITHUB_SHA", "")

    _ensure_openapi_artifact(specs)

    started = now_utc_iso()
    results = [run_rule(spec) for spec in specs]
    finished = now_utc_iso()
    ok = all(r.exit_code == 0 for r in results if r.mandatory)
    payload = GateResult(gate=gate, ok=ok, started_at=started, finished_at=finished, rules=results)
    print_gate_result(payload)
    return payload.exit_code


def main() -> int:
    parser = argparse.ArgumentParser(description="Run CI gates")
    parser.add_argument("gate", choices=GATES + ["all"], help="gate name or all")
    args = parser.parse_args()

    if args.gate == "all":
        rc = 0
        for gate in GATES:
            gate_rc = _run_gate(gate)
            rc = rc or gate_rc
        return rc
    return _run_gate(args.gate)


if __name__ == "__main__":
    raise SystemExit(main())
