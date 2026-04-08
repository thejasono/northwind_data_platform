#!/usr/bin/env python3
"""Enforce production request-size guardrails for APIs with write routes."""
from __future__ import annotations

import re
import sys
from pathlib import Path

from scripts.ci.compose_parsing import get_environment_keys, get_service, load_compose_data, load_text

CONFIG_FILE = Path("app/core/config.py")
COMPOSE_FILE = Path("docker-compose.prod.yaml")
INGRESS_FILE = Path("docker/nginx/api_ingress_tls.conf")
CONTRACT_FILE = Path("app/contracts/api_contract.py")


def _has_write_routes(contract_src: str) -> bool:
    return bool(
        re.search(
            r'"(?:POST|PUT|PATCH|DELETE)\s+/api/v1/',
            contract_src,
        )
    )


def _require_validator_guard(config_src: str, errors: list[str]) -> None:
    required_markers = [
        'current_env != "local" and not request_size_limit_enabled',
        "REQUEST_SIZE_LIMIT_ENABLED=true is required",
    ]
    for marker in required_markers:
        if marker not in config_src:
            errors.append(
                "app/core/config.py must require REQUEST_SIZE_LIMIT_ENABLED=true when ENV is not local."
            )
            return


def _require_compose_guard(compose_data, errors: list[str]) -> None:
    api_service = get_service(compose_data, "api")
    if api_service is None:
        errors.append("docker-compose.prod.yaml is missing api service block.")
        return

    env_keys = get_environment_keys(api_service)
    if "REQUEST_SIZE_LIMIT_ENABLED" not in env_keys:
        errors.append(
            "docker-compose.prod.yaml api service must set REQUEST_SIZE_LIMIT_ENABLED to true."
        )
    if "MAX_REQUEST_BYTES" not in env_keys:
        errors.append(
            "docker-compose.prod.yaml api service must define MAX_REQUEST_BYTES."
        )

    env = api_service.get("environment")
    if isinstance(env, dict):
        if str(env.get("REQUEST_SIZE_LIMIT_ENABLED", "")).strip().strip('"').lower() != "true":
            errors.append(
                "docker-compose.prod.yaml api service must set REQUEST_SIZE_LIMIT_ENABLED to true."
            )


def _require_ingress_guard(ingress_src: str, errors: list[str]) -> None:
    if "client_max_body_size" not in ingress_src:
        errors.append(
            "docker/nginx/api_ingress_tls.conf must set client_max_body_size for ingress payload limits."
        )


def main() -> int:
    try:
        config_src = load_text(CONFIG_FILE)
        compose_data = load_compose_data(COMPOSE_FILE)
        ingress_src = load_text(INGRESS_FILE)
        contract_src = load_text(CONTRACT_FILE)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if not _has_write_routes(contract_src):
        print("No write routes declared in API contract; request-size guardrail check skipped.")
        return 0

    errors: list[str] = []
    _require_validator_guard(config_src, errors)
    _require_compose_guard(compose_data, errors)
    _require_ingress_guard(ingress_src, errors)

    if errors:
        print("Production request-size guardrail check failed:", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1

    print("Production request-size guardrail check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
