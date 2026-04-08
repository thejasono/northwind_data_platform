from __future__ import annotations

import json

from tests.helpers.ci_checker import load_ci_checker, run_checker_main


def test_digest_pinning_checker_passes_for_digest_pinned_manifests(tmp_path, monkeypatch):
    checker = load_ci_checker("check_digest_pinned_images.py")

    (tmp_path / "Dockerfile").write_text(
        """
FROM python:3.11-slim@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa AS builder
FROM builder AS runtime
""",
        encoding="utf-8",
    )
    (tmp_path / "docker-compose.prod.yaml").write_text(
        """
services:
  db:
    image: postgres:16@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb
  api:
    image: ${APP_IMAGE:?APP_IMAGE is required}
""",
        encoding="utf-8",
    )

    monkeypatch.chdir(tmp_path)
    code, stderr = run_checker_main(checker)
    assert code == 0
    assert stderr == ""


def test_digest_pinning_checker_fails_for_mutable_tags(tmp_path, monkeypatch):
    checker = load_ci_checker("check_digest_pinned_images.py")

    (tmp_path / "Dockerfile").write_text("FROM python:3.11-slim\n", encoding="utf-8")
    (tmp_path / "docker-compose.prod.yaml").write_text(
        """
services:
  db:
    image: postgres:16
  api:
    image: ${APP_IMAGE:?APP_IMAGE is required}
""",
        encoding="utf-8",
    )

    monkeypatch.chdir(tmp_path)
    code, stderr = run_checker_main(checker)
    assert code == 1
    assert "python:3.11-slim" in stderr
    assert "postgres:16" in stderr


def test_digest_pinning_checker_honors_waivers(tmp_path, monkeypatch):
    checker = load_ci_checker("check_digest_pinned_images.py")

    (tmp_path / "Dockerfile").write_text("FROM python:3.11-slim\n", encoding="utf-8")
    (tmp_path / "docker-compose.prod.yaml").write_text(
        "services:\n  db:\n    image: postgres:16\n", encoding="utf-8"
    )

    waivers = [
        {"file": "Dockerfile", "reference": "python:3.11-slim", "reason": "test", "owner": "ci", "expires_on": "2099-01-01", "ticket": "TEST-1"},
        {"file": "docker-compose.prod.yaml", "reference": "postgres:16", "reason": "test", "owner": "ci", "expires_on": "2099-01-01", "ticket": "TEST-2"},
    ]
    waiver_path = tmp_path / "scripts" / "ci"
    waiver_path.mkdir(parents=True, exist_ok=True)
    (waiver_path / "digest_pin_waivers.json").write_text(
        json.dumps(waivers), encoding="utf-8"
    )

    monkeypatch.chdir(tmp_path)
    code, stderr = run_checker_main(checker)
    assert code == 0
    assert stderr == ""
