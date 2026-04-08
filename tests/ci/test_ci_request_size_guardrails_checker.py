from __future__ import annotations

from tests.helpers.ci_checker import load_ci_checker, run_checker_main


def test_request_size_guardrails_checker_fails_without_required_controls(
    tmp_path, monkeypatch
):
    checker = load_ci_checker("check_request_size_guardrails.py")

    config = tmp_path / "config.py"
    config.write_text("class Settings: pass\n", encoding="utf-8")
    compose = tmp_path / "docker-compose.prod.yaml"
    compose.write_text(
        """
services:
  api:
    environment:
      RATE_LIMIT_BACKEND: "redis"
""",
        encoding="utf-8",
    )
    ingress = tmp_path / "api_ingress_tls.conf"
    ingress.write_text("server { listen 443 ssl; }\n", encoding="utf-8")
    contract = tmp_path / "api_contract.py"
    contract.write_text(
        'ROUTE_POLICY_REGISTRY = {"POST /api/v1/orders": object()}\n',
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "CONFIG_FILE", config)
    monkeypatch.setattr(checker, "COMPOSE_FILE", compose)
    monkeypatch.setattr(checker, "INGRESS_FILE", ingress)
    monkeypatch.setattr(checker, "CONTRACT_FILE", contract)

    code, stderr = run_checker_main(checker)
    assert code == 1
    assert "REQUEST_SIZE_LIMIT_ENABLED" in stderr
    assert "client_max_body_size" in stderr


def test_request_size_guardrails_checker_passes_for_valid_controls(tmp_path, monkeypatch):
    checker = load_ci_checker("check_request_size_guardrails.py")

    config = tmp_path / "config.py"
    config.write_text(
        """
def validate(values):
    request_size_limit_enabled = bool(values.get("request_size_limit_enabled", False))
    if current_env != "local" and not request_size_limit_enabled:
        raise ValueError("REQUEST_SIZE_LIMIT_ENABLED=true is required")
""",
        encoding="utf-8",
    )
    compose = tmp_path / "docker-compose.prod.yaml"
    compose.write_text(
        """
services:
  api:
    environment:
      REQUEST_SIZE_LIMIT_ENABLED: "true"
      MAX_REQUEST_BYTES: ${MAX_REQUEST_BYTES:-1048576}
""",
        encoding="utf-8",
    )
    ingress = tmp_path / "api_ingress_tls.conf"
    ingress.write_text(
        "server { client_max_body_size 1m; listen 443 ssl; }\n", encoding="utf-8"
    )
    contract = tmp_path / "api_contract.py"
    contract.write_text(
        'ROUTE_POLICY_REGISTRY = {"DELETE /api/v1/orders/{order_id}": object()}\n',
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "CONFIG_FILE", config)
    monkeypatch.setattr(checker, "COMPOSE_FILE", compose)
    monkeypatch.setattr(checker, "INGRESS_FILE", ingress)
    monkeypatch.setattr(checker, "CONTRACT_FILE", contract)

    code, _ = run_checker_main(checker)
    assert code == 0
