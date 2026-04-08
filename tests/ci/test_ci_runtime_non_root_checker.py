from __future__ import annotations

from tests.helpers.ci_checker import load_ci_checker, run_checker_main


def test_runtime_non_root_checker_fails_when_user_is_root(tmp_path, monkeypatch):
    checker = load_ci_checker("check_runtime_non_root.py")
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text(
        """
FROM python:3.11-slim AS runtime
ENV APP_UID=10001 APP_GID=10001
USER root
FROM runtime AS dbt-tools
""",
        encoding="utf-8",
    )
    compose = tmp_path / "docker-compose.prod.yaml"
    compose.write_text(
        """
version: "3.9"
services:
  api:
    user: "10001:10001"
  migrate:
    user: "10001:10001"
""",
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "DOCKERFILE", dockerfile)
    monkeypatch.setattr(checker, "COMPOSE_FILE", compose)

    code, stderr = run_checker_main(checker)
    assert code == 1
    assert "USER must be" in stderr


def test_runtime_non_root_checker_fails_when_compose_service_is_root(tmp_path, monkeypatch):
    checker = load_ci_checker("check_runtime_non_root.py")
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text(
        """
FROM python:3.11-slim AS runtime
ENV APP_UID=10001 APP_GID=10001
USER $APP_UID:$APP_GID
FROM runtime AS dbt-tools
""",
        encoding="utf-8",
    )
    compose = tmp_path / "docker-compose.prod.yaml"
    compose.write_text(
        """
version: "3.9"
services:
  api:
    user: "10001:10001"
  migrate:
    user: "0:0"
""",
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "DOCKERFILE", dockerfile)
    monkeypatch.setattr(checker, "COMPOSE_FILE", compose)

    code, stderr = run_checker_main(checker)
    assert code == 1
    assert "must run as 10001:10001" in stderr


def test_runtime_non_root_checker_passes_for_fixed_non_root_user(tmp_path, monkeypatch):
    checker = load_ci_checker("check_runtime_non_root.py")
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text(
        """
FROM python:3.11-slim AS runtime
ENV APP_UID=10001 APP_GID=10001
USER $APP_UID:$APP_GID
FROM runtime AS dbt-tools
""",
        encoding="utf-8",
    )
    compose = tmp_path / "docker-compose.prod.yaml"
    compose.write_text(
        """
version: "3.9"
services:
  api:
    user: "10001:10001"
  migrate:
    user: "10001:10001"
""",
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "DOCKERFILE", dockerfile)
    monkeypatch.setattr(checker, "COMPOSE_FILE", compose)

    code, _ = run_checker_main(checker)
    assert code == 0


def test_runtime_non_root_checker_passes_for_digest_pinned_runtime_base(
    tmp_path, monkeypatch
):
    checker = load_ci_checker("check_runtime_non_root.py")
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text(
        """
FROM python:3.11-slim@sha256:1234abcd AS runtime
ENV APP_UID=10001 APP_GID=10001
USER 10001:10001
FROM runtime AS dbt-tools
""",
        encoding="utf-8",
    )
    compose = tmp_path / "docker-compose.prod.yaml"
    compose.write_text(
        """
version: "3.9"
services:
  api:
    user: "10001:10001"
  migrate:
    user: "10001:10001"
""",
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "DOCKERFILE", dockerfile)
    monkeypatch.setattr(checker, "COMPOSE_FILE", compose)

    code, _ = run_checker_main(checker)
    assert code == 0
