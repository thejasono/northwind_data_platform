from __future__ import annotations

from tests.helpers.ci_checker import load_ci_checker, run_checker_main


def _write_ingress(path):
    path.write_text(
        """
server {
    listen 443 ssl;
    ssl_client_certificate /etc/nginx/certs/client_ca.crt;
    ssl_verify_client on;
}
""",
        encoding="utf-8",
    )


def test_prod_transport_env_checker_fails_when_required_keys_missing(tmp_path, monkeypatch):
    checker = load_ci_checker("check_prod_transport_env.py")
    ingress = tmp_path / "api_ingress_tls.conf"
    _write_ingress(ingress)
    monkeypatch.setattr(checker, "INGRESS_NGINX_FILE", ingress)
    compose = tmp_path / "docker-compose.prod.yaml"
    compose.write_text(
        """
version: "3.9"
services:
  api:
    environment:
      ENV: "production"
      TRANSPORT_ENFORCE_HTTPS: "true"
  migrate:
    environment:
      ENV: "production"
""",
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "COMPOSE_FILE", compose)

    code, stderr = run_checker_main(checker)
    assert code == 1
    assert "missing required non-local env vars" in stderr


def test_prod_transport_env_checker_passes_with_required_keys(tmp_path, monkeypatch):
    checker = load_ci_checker("check_prod_transport_env.py")
    ingress = tmp_path / "api_ingress_tls.conf"
    _write_ingress(ingress)
    monkeypatch.setattr(checker, "INGRESS_NGINX_FILE", ingress)
    config = tmp_path / "config.py"
    config.write_text(
        '''
from pydantic import BaseSettings, Field, root_validator

class Settings(BaseSettings):
    env: str = Field(..., env="ENV")
    transport_enforce_https: bool = Field(False, env="TRANSPORT_ENFORCE_HTTPS")
    trusted_proxy_enabled: bool = Field(False, env="TRUSTED_PROXY_ENABLED")
    trusted_proxy_sources: str = Field("", env="TRUSTED_PROXY_SOURCES")
    transport_require_trusted_proxy_sources: bool = Field(False, env="TRANSPORT_REQUIRE_TRUSTED_PROXY_SOURCES")
    transport_hsts_enabled: bool = Field(False, env="TRANSPORT_HSTS_ENABLED")
    transport_hsts_waived: bool = Field(False, env="TRANSPORT_HSTS_WAIVED")
    ingress_mtls_required: bool = Field(False, env="INGRESS_MTLS_REQUIRED")
    waf_policy_version: str = Field("", env="WAF_POLICY_VERSION")
    ddos_protection_mode: str = Field("", env="DDOS_PROTECTION_MODE")

    @root_validator
    def validate_required(cls, values):
        raise ValueError("When ENV is not 'local', TRANSPORT_ENFORCE_HTTPS=true is required.")
''',
        encoding="utf-8",
    )
    compose = tmp_path / "docker-compose.prod.yaml"
    compose.write_text(
        """
version: "3.9"
services:
  api:
    environment:
      ENV: "production"
      TRANSPORT_ENFORCE_HTTPS: "true"
      TRUSTED_PROXY_ENABLED: "true"
      TRUSTED_PROXY_SOURCES: "10.0.0.0/24"
      TRANSPORT_REQUIRE_TRUSTED_PROXY_SOURCES: "true"
      TRANSPORT_HSTS_ENABLED: "true"
      TRANSPORT_HSTS_WAIVED: "false"
      INGRESS_MTLS_REQUIRED: "true"
      WAF_POLICY_VERSION: "2026-03-15"
      DDOS_PROTECTION_MODE: "enforced"
  migrate:
    environment:
      ENV: "production"
      TRANSPORT_ENFORCE_HTTPS: "true"
      TRUSTED_PROXY_ENABLED: "true"
      TRUSTED_PROXY_SOURCES: "10.0.0.0/24"
      TRANSPORT_REQUIRE_TRUSTED_PROXY_SOURCES: "true"
      TRANSPORT_HSTS_ENABLED: "true"
      TRANSPORT_HSTS_WAIVED: "false"
      INGRESS_MTLS_REQUIRED: "true"
      WAF_POLICY_VERSION: "2026-03-15"
      DDOS_PROTECTION_MODE: "enforced"
""",
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "COMPOSE_FILE", compose)
    monkeypatch.setattr(checker, "CONFIG_FILE", config)

    code, _ = run_checker_main(checker)
    assert code == 0


def test_prod_transport_env_checker_fails_when_env_not_production(tmp_path, monkeypatch):
    checker = load_ci_checker("check_prod_transport_env.py")
    ingress = tmp_path / "api_ingress_tls.conf"
    _write_ingress(ingress)
    monkeypatch.setattr(checker, "INGRESS_NGINX_FILE", ingress)
    compose = tmp_path / "docker-compose.prod.yaml"
    compose.write_text(
        """
version: "3.9"
services:
  api:
    environment:
      ENV: "staging"
      TRANSPORT_ENFORCE_HTTPS: "true"
      TRUSTED_PROXY_ENABLED: "true"
      TRUSTED_PROXY_SOURCES: "10.0.0.0/24"
      TRANSPORT_REQUIRE_TRUSTED_PROXY_SOURCES: "true"
      TRANSPORT_HSTS_ENABLED: "true"
      TRANSPORT_HSTS_WAIVED: "false"
      INGRESS_MTLS_REQUIRED: "true"
      WAF_POLICY_VERSION: "2026-03-15"
      DDOS_PROTECTION_MODE: "enforced"
  migrate:
    environment:
      ENV: "production"
      TRANSPORT_ENFORCE_HTTPS: "true"
      TRUSTED_PROXY_ENABLED: "true"
      TRUSTED_PROXY_SOURCES: "10.0.0.0/24"
      TRANSPORT_REQUIRE_TRUSTED_PROXY_SOURCES: "true"
      TRANSPORT_HSTS_ENABLED: "true"
      TRANSPORT_HSTS_WAIVED: "false"
      INGRESS_MTLS_REQUIRED: "true"
      WAF_POLICY_VERSION: "2026-03-15"
      DDOS_PROTECTION_MODE: "enforced"
""",
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "COMPOSE_FILE", compose)

    code, stderr = run_checker_main(checker)
    assert code == 1
    assert "must set ENV to production" in stderr


def test_prod_transport_env_checker_derives_non_local_required_flags_from_config(
    tmp_path, monkeypatch
):
    checker = load_ci_checker("check_prod_transport_env.py")
    ingress = tmp_path / "api_ingress_tls.conf"
    _write_ingress(ingress)
    monkeypatch.setattr(checker, "INGRESS_NGINX_FILE", ingress)
    config = tmp_path / "config.py"
    config.write_text(
        '''
from pydantic import BaseSettings, Field, root_validator

class Settings(BaseSettings):
    env: str = Field(..., env="ENV")
    idempotency_enabled: bool = Field(False, env="IDEMPOTENCY_ENABLED")
    idempotency_enforce: bool = Field(False, env="IDEMPOTENCY_ENFORCE")

    @root_validator
    def validate_required(cls, values):
        raise ValueError("When ENV is not 'local', both IDEMPOTENCY_ENABLED=true and IDEMPOTENCY_ENFORCE=true are required.")
''',
        encoding="utf-8",
    )
    compose = tmp_path / "docker-compose.prod.yaml"
    compose.write_text(
        """
version: "3.9"
services:
  api:
    environment:
      ENV: "production"
      TRANSPORT_ENFORCE_HTTPS: "true"
      TRUSTED_PROXY_ENABLED: "true"
      TRUSTED_PROXY_SOURCES: "10.0.0.0/24"
      TRANSPORT_REQUIRE_TRUSTED_PROXY_SOURCES: "true"
      TRANSPORT_HSTS_ENABLED: "true"
      TRANSPORT_HSTS_WAIVED: "false"
      INGRESS_MTLS_REQUIRED: "true"
      WAF_POLICY_VERSION: "2026-03-15"
      DDOS_PROTECTION_MODE: "enforced"
  migrate:
    environment:
      ENV: "production"
      TRANSPORT_ENFORCE_HTTPS: "true"
      TRUSTED_PROXY_ENABLED: "true"
      TRUSTED_PROXY_SOURCES: "10.0.0.0/24"
      TRANSPORT_REQUIRE_TRUSTED_PROXY_SOURCES: "true"
      TRANSPORT_HSTS_ENABLED: "true"
      TRANSPORT_HSTS_WAIVED: "false"
      INGRESS_MTLS_REQUIRED: "true"
      WAF_POLICY_VERSION: "2026-03-15"
      DDOS_PROTECTION_MODE: "enforced"
""",
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "COMPOSE_FILE", compose)
    monkeypatch.setattr(checker, "CONFIG_FILE", config)

    code, stderr = run_checker_main(checker)
    assert code == 1
    assert "IDEMPOTENCY_ENABLED" in stderr
    assert "IDEMPOTENCY_ENFORCE" in stderr


def test_prod_transport_env_checker_fails_when_mtls_or_waf_ddos_missing(tmp_path, monkeypatch):
    checker = load_ci_checker("check_prod_transport_env.py")
    ingress = tmp_path / "api_ingress_tls.conf"
    _write_ingress(ingress)
    monkeypatch.setattr(checker, "INGRESS_NGINX_FILE", ingress)
    compose = tmp_path / "docker-compose.prod.yaml"
    compose.write_text(
        """
version: "3.9"
services:
  api:
    environment:
      ENV: "production"
      TRANSPORT_ENFORCE_HTTPS: "true"
      TRUSTED_PROXY_ENABLED: "true"
      TRUSTED_PROXY_SOURCES: "10.0.0.0/24"
      TRANSPORT_REQUIRE_TRUSTED_PROXY_SOURCES: "true"
      TRANSPORT_HSTS_ENABLED: "true"
      TRANSPORT_HSTS_WAIVED: "false"
      INGRESS_MTLS_REQUIRED: "false"
      WAF_POLICY_VERSION: "latest"
      DDOS_PROTECTION_MODE: "off"
  migrate:
    environment:
      ENV: "production"
      TRANSPORT_ENFORCE_HTTPS: "true"
      TRUSTED_PROXY_ENABLED: "true"
      TRUSTED_PROXY_SOURCES: "10.0.0.0/24"
      TRANSPORT_REQUIRE_TRUSTED_PROXY_SOURCES: "true"
      TRANSPORT_HSTS_ENABLED: "true"
      TRANSPORT_HSTS_WAIVED: "false"
      INGRESS_MTLS_REQUIRED: "true"
      WAF_POLICY_VERSION: "2026-03-15"
      DDOS_PROTECTION_MODE: "enforced"
""",
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "COMPOSE_FILE", compose)

    code, stderr = run_checker_main(checker)
    assert code == 1
    assert "INGRESS_MTLS_REQUIRED" in stderr
    assert "WAF_POLICY_VERSION" in stderr
    assert "DDOS_PROTECTION_MODE" in stderr


def test_prod_transport_env_checker_fails_when_ingress_mtls_directives_missing(tmp_path, monkeypatch):
    checker = load_ci_checker("check_prod_transport_env.py")
    compose = tmp_path / "docker-compose.prod.yaml"
    compose.write_text(
        """
version: "3.9"
services:
  api:
    environment:
      ENV: "production"
      TRANSPORT_ENFORCE_HTTPS: "true"
      TRUSTED_PROXY_ENABLED: "true"
      TRUSTED_PROXY_SOURCES: "10.0.0.0/24"
      TRANSPORT_REQUIRE_TRUSTED_PROXY_SOURCES: "true"
      TRANSPORT_HSTS_ENABLED: "true"
      TRANSPORT_HSTS_WAIVED: "false"
      INGRESS_MTLS_REQUIRED: "true"
      WAF_POLICY_VERSION: "2026-03-15"
      DDOS_PROTECTION_MODE: "enforced"
  migrate:
    environment:
      ENV: "production"
      TRANSPORT_ENFORCE_HTTPS: "true"
      TRUSTED_PROXY_ENABLED: "true"
      TRUSTED_PROXY_SOURCES: "10.0.0.0/24"
      TRANSPORT_REQUIRE_TRUSTED_PROXY_SOURCES: "true"
      TRANSPORT_HSTS_ENABLED: "true"
      TRANSPORT_HSTS_WAIVED: "false"
      INGRESS_MTLS_REQUIRED: "true"
      WAF_POLICY_VERSION: "2026-03-15"
      DDOS_PROTECTION_MODE: "enforced"
""",
        encoding="utf-8",
    )
    ingress = tmp_path / "api_ingress_tls.conf"
    ingress.write_text("server { listen 443 ssl; }", encoding="utf-8")

    monkeypatch.setattr(checker, "COMPOSE_FILE", compose)
    monkeypatch.setattr(checker, "INGRESS_NGINX_FILE", ingress)

    code, stderr = run_checker_main(checker)
    assert code == 1
    assert "ssl_verify_client on" in stderr
    assert "ssl_client_certificate" in stderr
