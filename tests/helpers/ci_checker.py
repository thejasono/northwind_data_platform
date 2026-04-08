from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import subprocess
import sys
from pathlib import Path

RULES_ROOT = Path("scripts/ci/rules")
CATALOG_PATH = Path("scripts/ci/catalog/rules_catalog.json")


def _resolve_checker_path(script_name: str) -> Path:
    direct = RULES_ROOT / script_name
    if direct.exists():
        return direct

    matches = sorted(RULES_ROOT.glob(f"**/{script_name}"))
    if not matches:
        raise FileNotFoundError(f"CI checker not found: {script_name}")
    if len(matches) > 1:
        raise RuntimeError(f"Ambiguous CI checker path for {script_name}: {matches}")
    return matches[0]


def load_ci_checker(script_name: str):
    module_name = Path(script_name).stem
    module_path = _resolve_checker_path(script_name)
    spec = importlib.util.spec_from_file_location(f"tests_ci_{module_name}", module_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_checker_main(checker, *args):
    stderr = io.StringIO()
    with contextlib.redirect_stderr(stderr):
        try:
            result = checker.main(*args)
        except SystemExit as exc:  # pragma: no cover - defensive for CLI-style mains
            code = exc.code if isinstance(exc.code, int) else 1
        else:
            code = int(result or 0)
    return code, stderr.getvalue()


def load_catalog() -> list[dict[str, object]]:
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


def run_gate_cli(gate: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "scripts/ci/gates.py", gate],
        capture_output=True,
        text=True,
        check=False,
    )
