#!/usr/bin/env python3
"""Fail CI on unsafe pgAdmin runtime override patterns."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from scripts.ci.compose_parsing import load_compose_data
from scripts.ci.pgadmin_checks.compose_topology import (
    check_compose_envsubst_variables,
    check_ingress_env_vars,
    check_pgadmin_edge_service,
    check_preserve_ip_profile,
)
from scripts.ci.pgadmin_checks.env_overrides import check_env_override_files
from scripts.ci.pgadmin_checks.nginx_templates import (
    check_nginx_template_tls_variables,
    check_pgadmin_edge_template,
    check_pgadmin_ingress_template,
)
from scripts.ci.rules._shared.results import RuleFailureBucket

FILES_TO_CHECK = [
    Path("docker-compose.tools.yaml"),
    Path(".env"),
    Path(".env.example"),
    Path(".env.shared"),
    Path(".env.prod.example"),
]

PREFERRED_URL_SCHEME_KEY = "PGADMIN_CONFIG_PREFERRED_URL_SCHEME"
TIMEOUT_KEYS = {
    "GUNICORN_TIMEOUT",
    "PGADMIN_GUNICORN_TIMEOUT",
}
TLS_PATH_KEYS = {
    "PGADMIN_TLS_CERT_PATH",
    "PGADMIN_TLS_KEY_PATH",
}
COMPOSE_FILE = Path("docker-compose.tools.yaml")
NGINX_TEMPLATE_FILE = Path("deploy/nginx/pgadmin.shared.conf.template")
NGINX_EDGE_TEMPLATE_FILE = Path("docker/nginx/pgadmin_edge.conf.template")
NGINX_INGRESS_TEMPLATE_FILE = Path("docker/nginx/pgadmin_ingress_adapter.conf.template")
CI_PGADMIN_PROFILE = os.getenv("CI_PGADMIN_PROFILE", "shared")

REQUIRED_NGINX_DIRECTIVES = {
    "ssl_certificate": "${PGADMIN_TLS_CERT_PATH}",
    "ssl_certificate_key": "${PGADMIN_TLS_KEY_PATH}",
}
REQUIRED_INGRESS_ENVSUBST_VARS = {
    "$$PGADMIN_EDGE_UPSTREAM_HOST",
    "$$PGADMIN_EDGE_UPSTREAM_PORT",
    "$$PGADMIN_INGRESS_LISTEN_PORT",
}
REQUIRED_EDGE_TEMPLATE_DIRECTIVES = (
    "real_ip_header X-Forwarded-For;",
    "set_real_ip_from",
    "real_ip_recursive on;",
)
REQUIRED_INGRESS_ENV_KEYS = (
    "PGADMIN_INGRESS_LISTEN_PORT",
    "PGADMIN_EDGE_UPSTREAM_HOST",
    "PGADMIN_EDGE_UPSTREAM_PORT",
)


def _unique_existing_paths(paths: list[Path]) -> list[Path]:
    seen: set[Path] = set()
    ordered: list[Path] = []
    for path in paths:
        normalized = Path(path)
        if normalized in seen or not normalized.exists():
            continue
        seen.add(normalized)
        ordered.append(normalized)
    return ordered


def _validate_env_files() -> list[str]:
    return check_env_override_files(
        files_to_check=_unique_existing_paths(FILES_TO_CHECK),
        preferred_url_scheme_key=PREFERRED_URL_SCHEME_KEY,
        timeout_keys=TIMEOUT_KEYS,
        tls_path_keys=TLS_PATH_KEYS,
    )


def _validate_compose_topology() -> list[str]:
    if not COMPOSE_FILE.exists():
        return [f"{COMPOSE_FILE}: missing required compose file"]

    compose_data = load_compose_data(COMPOSE_FILE)

    failures: list[str] = []
    failures.extend(check_pgadmin_edge_service(compose_data, COMPOSE_FILE))
    failures.extend(
        check_compose_envsubst_variables(
            compose_data,
            COMPOSE_FILE,
            REQUIRED_INGRESS_ENVSUBST_VARS,
        )
    )
    failures.extend(check_ingress_env_vars(compose_data, COMPOSE_FILE, REQUIRED_INGRESS_ENV_KEYS, "pgadmin_ingress_adapter"))
    failures.extend(
        check_ingress_env_vars(
            compose_data,
            COMPOSE_FILE,
            REQUIRED_INGRESS_ENV_KEYS,
            "pgadmin_ingress_adapter_preserve_ip",
        )
    )
    return failures


def _validate_nginx_templates() -> list[str]:
    failures: list[str] = []
    if NGINX_TEMPLATE_FILE.exists():
        template_text = NGINX_TEMPLATE_FILE.read_text(encoding="utf-8")
        failures.extend(
            check_nginx_template_tls_variables(
                template_text,
                NGINX_TEMPLATE_FILE,
                REQUIRED_NGINX_DIRECTIVES,
            )
        )

    if NGINX_EDGE_TEMPLATE_FILE.exists():
        edge_template_text = NGINX_EDGE_TEMPLATE_FILE.read_text(encoding="utf-8")
        failures.extend(
            check_pgadmin_edge_template(
                edge_template_text,
                NGINX_EDGE_TEMPLATE_FILE,
                REQUIRED_EDGE_TEMPLATE_DIRECTIVES,
            )
        )

    if NGINX_INGRESS_TEMPLATE_FILE.exists():
        ingress_template_text = NGINX_INGRESS_TEMPLATE_FILE.read_text(encoding="utf-8")
        failures.extend(check_pgadmin_ingress_template(ingress_template_text, NGINX_INGRESS_TEMPLATE_FILE))
    return failures


def _validate_preserve_ip_profile() -> list[str]:
    if not COMPOSE_FILE.exists():
        return []
    compose_data = load_compose_data(COMPOSE_FILE)
    return check_preserve_ip_profile(compose_data, COMPOSE_FILE)


def _run_validations() -> RuleFailureBucket:
    bucket = RuleFailureBucket()

    for issue in _validate_env_files():
        bucket.add("env-file checks", issue)

    if CI_PGADMIN_PROFILE in {"shared", "full"}:
        for issue in _validate_compose_topology():
            bucket.add("compose topology checks", issue)
        for issue in _validate_nginx_templates():
            bucket.add("nginx template checks", issue)
        for issue in _validate_preserve_ip_profile():
            bucket.add("preserve-ip profile checks", issue)

    return bucket


def main() -> int:
    failures = _run_validations()
    if failures.has_failures():
        print(failures.render(), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
