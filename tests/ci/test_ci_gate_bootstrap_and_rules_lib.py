from __future__ import annotations

import subprocess

import pytest

from scripts.ci.gates import _ensure_openapi_artifact
from scripts.ci.lib.rules import RuleSpec, run_rule


class _Spec:
    def __init__(self, command: list[str]):
        self.command = command


def test_ensure_openapi_artifact_fails_fast_with_generator_context(monkeypatch) -> None:
    specs = [_Spec(["python", "check.py", "--current", "artifacts/openapi-current.json"])]

    monkeypatch.setattr("scripts.ci.gates.os.path.exists", lambda path: False)

    def _raise(*_args, **_kwargs):
        raise subprocess.CalledProcessError(
            2,
            ["python", "scripts/ci/generate_runtime_openapi.py"],
            output="generator stdout",
            stderr="generator stderr",
        )

    monkeypatch.setattr("scripts.ci.gates.subprocess.run", _raise)

    with pytest.raises(RuntimeError, match="OpenAPI artifact bootstrap failed") as exc:
        _ensure_openapi_artifact(specs)
    text = str(exc.value)
    assert "generator stdout" in text
    assert "generator stderr" in text


def test_ensure_openapi_artifact_fails_when_output_missing_after_success(monkeypatch) -> None:
    specs = [_Spec(["python", "check.py", "artifacts/openapi-current.json"])]

    exists_state = {"count": 0}

    def _exists(_path: str) -> bool:
        exists_state["count"] += 1
        return False

    monkeypatch.setattr("scripts.ci.gates.os.path.exists", _exists)
    monkeypatch.setattr(
        "scripts.ci.gates.subprocess.run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess(args=[], returncode=0),
    )

    with pytest.raises(RuntimeError, match="without generating artifacts/openapi-current.json"):
        _ensure_openapi_artifact(specs)
    assert exists_state["count"] >= 2


def test_run_rule_builds_pythonpath_with_os_pathsep(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def _fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["env"] = kwargs["env"]
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    monkeypatch.setattr("scripts.ci.lib.rules.os.pathsep", "|", raising=False)
    monkeypatch.setattr("scripts.ci.lib.rules.subprocess.run", _fake_run)
    monkeypatch.setenv("PYTHONPATH", "existing-path")

    spec = RuleSpec(rule_id="r", gate="g", command=["python", "-c", "print('ok')"])
    result = run_rule(spec)

    assert result.exit_code == 0
    env = captured["env"]
    assert isinstance(env, dict)
    assert "|existing-path" in env["PYTHONPATH"]
