from __future__ import annotations

from tests.helpers.ci_checker import load_ci_checker, run_checker_main


def test_public_api_port_without_waiver_fails(tmp_path, monkeypatch):
    checker = load_ci_checker("check_prod_public_port_exposure.py")
    compose = tmp_path / "docker-compose.prod.yaml"
    compose.write_text(
        """
version: "3.9"
services:
  api:
    ports:
      - "8000:8000"
""",
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "COMPOSE_FILE", compose)

    code, stderr = run_checker_main(checker)
    assert code == 1
    assert "exposes host ports publicly" in stderr


def test_public_api_port_with_waiver_labels_passes(tmp_path, monkeypatch):
    checker = load_ci_checker("check_prod_public_port_exposure.py")
    compose = tmp_path / "docker-compose.prod.yaml"
    compose.write_text(
        """
version: "3.9"
services:
  api:
    ports:
      - "8000:8000"
    labels:
      - "ci.public_port_exposure_waiver=true"
      - "ci.public_port_exposure_waiver_reason=legacy edge migration"
      - "ci.public_port_exposure_waiver_ticket=SEC-123"
      - "ci.public_port_exposure_waiver_owner=platform-security"
""",
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "COMPOSE_FILE", compose)

    code, _ = run_checker_main(checker)
    assert code == 0


def test_loopback_bound_api_port_passes(tmp_path, monkeypatch):
    checker = load_ci_checker("check_prod_public_port_exposure.py")
    compose = tmp_path / "docker-compose.prod.yaml"
    compose.write_text(
        """
version: "3.9"
services:
  api:
    ports:
      - "127.0.0.1:8000:8000"
""",
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "COMPOSE_FILE", compose)

    code, _ = run_checker_main(checker)
    assert code == 0
