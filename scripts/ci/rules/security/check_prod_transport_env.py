#!/usr/bin/env python3
"""Ensure production manifests declare required non-local env vars from config rules."""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

from scripts.ci.lib.reporting import report_failures
from scripts.ci.lib.config_ast import extract_settings_env_catalog, stringify_message
from scripts.ci.compose_parsing import get_environment_keys, get_service, load_compose_data, load_text

COMPOSE_FILE = Path("docker-compose.prod.yaml")
CONFIG_FILE = Path("app/core/config.py")
INGRESS_NGINX_FILE = Path("docker/nginx/api_ingress_tls.conf")
REQUIRED_SERVICES = ("api", "migrate")
BASE_REQUIRED_ENV_KEYS = {
    "ENV",
    "TRANSPORT_ENFORCE_HTTPS",
    "TRUSTED_PROXY_ENABLED",
    "TRUSTED_PROXY_SOURCES",
    "TRANSPORT_REQUIRE_TRUSTED_PROXY_SOURCES",
    "TRANSPORT_HSTS_ENABLED",
    "TRANSPORT_HSTS_WAIVED",
    "INGRESS_MTLS_REQUIRED",
    "WAF_POLICY_VERSION",
    "DDOS_PROTECTION_MODE",
}
ENV_TOKEN_PATTERN = re.compile(r"\b[A-Z][A-Z0-9_]+\b")


def _extract_required_true_flags(config_src: str) -> set[str]:
    tree = ast.parse(config_src)
    env_catalog = extract_settings_env_catalog(config_src)
    required: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Raise):
            continue
        call = node.exc
        if not isinstance(call, ast.Call):
            continue
        if not isinstance(call.func, ast.Name) or call.func.id != "ValueError":
            continue
        if not call.args:
            continue
        message = stringify_message(call.args[0])
        if not message:
            continue
        if "=true" not in message.lower() or "required" not in message.lower():
            continue
        for token in ENV_TOKEN_PATTERN.findall(message):
            if token in env_catalog:
                required.add(token)
    return required


def main() -> int:
    failures: list[str] = []
    try:
        compose_data = load_compose_data(COMPOSE_FILE)
        config_src = load_text(CONFIG_FILE)
        ingress_nginx = load_text(INGRESS_NGINX_FILE)
    except (FileNotFoundError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    required_env_keys = BASE_REQUIRED_ENV_KEYS | _extract_required_true_flags(config_src)


    ingress_lower = ingress_nginx.lower()
    if "ssl_verify_client on;" not in ingress_lower:
        failures.append(f"{INGRESS_NGINX_FILE}: must enable mTLS client verification with `ssl_verify_client on;`")
    if "ssl_client_certificate" not in ingress_lower:
        failures.append(f"{INGRESS_NGINX_FILE}: must configure `ssl_client_certificate` for client cert chain validation")

    for service in REQUIRED_SERVICES:
        service_data = get_service(compose_data, service)
        if service_data is None:
            failures.append(f"{COMPOSE_FILE}: missing `{service}` service")
            continue
        env_keys = get_environment_keys(service_data)
        missing = sorted(required_env_keys - env_keys)
        if missing:
            failures.append(
                f"{COMPOSE_FILE}: `{service}` missing required non-local env vars: {', '.join(missing)}"
            )
        env_mapping = service_data.get("environment")
        env_value = env_mapping.get("ENV") if isinstance(env_mapping, dict) else None
        if "ENV" in env_keys and str(env_value).strip().lower() != "production":
            failures.append(
                f"{COMPOSE_FILE}: `{service}` must set ENV to production"
            )

        if service == "api" and isinstance(env_mapping, dict):
            mtls = str(env_mapping.get("INGRESS_MTLS_REQUIRED", "")).strip().lower()
            if mtls != "true":
                failures.append(f"{COMPOSE_FILE}: `api` must set INGRESS_MTLS_REQUIRED to true")

            waf_version = str(env_mapping.get("WAF_POLICY_VERSION", "")).strip()
            if not waf_version or waf_version.lower() in {"latest", "default", "none"}:
                failures.append(
                    f"{COMPOSE_FILE}: `api` must set explicit WAF_POLICY_VERSION (not blank/latest/default/none)"
                )

            ddos_mode = str(env_mapping.get("DDOS_PROTECTION_MODE", "")).strip().lower()
            if ddos_mode in {"", "off", "disabled", "none"}:
                failures.append(
                    f"{COMPOSE_FILE}: `api` must set DDOS_PROTECTION_MODE to an enforced mode (not off/disabled/none)"
                )

    return report_failures(
        "Production transport env check",
        failures,
        "Production transport env check passed.",
    )


if __name__ == "__main__":
    raise SystemExit(main())
