#!/usr/bin/env python3
"""Validate production Alertmanager runtime config env expansion wiring."""
from __future__ import annotations

import re
import sys
from pathlib import Path

from scripts.ci.compose_parsing import get_command_args, get_environment_keys, get_service, load_compose_data, load_text

COMPOSE_PATH = Path("docker-compose.prod.yaml")
ALERTMANAGER_CONFIG_PATH = Path("alertmanager/alertmanager.yml")


ENV_TOKEN_RE = re.compile(r"\$\{([A-Z0-9_]+)\}")


def _command_text(service_data: dict) -> str:
    return " ".join(get_command_args(service_data))


def _has_render_then_exec_flow(service_data: dict) -> bool:
    command_text = _command_text(service_data)
    return (
        "sed" in command_text
        and "/etc/alertmanager/alertmanager.yml" in command_text
        and "/tmp/alertmanager.yml" in command_text
        and "exec alertmanager --config.file=/tmp/alertmanager.yml" in command_text
    )


def _missing_sed_env_tokens(service_data: dict, referenced_env_vars: set[str]) -> list[str]:
    command_text = _command_text(service_data)
    missing: list[str] = []
    for var in sorted(referenced_env_vars):
        if f"${{{var}}}" in command_text or f"$${{{var}}}" in command_text:
            continue
        missing.append(var)
    return missing


def main() -> int:
    failures: list[str] = []
    try:
        compose_data = load_compose_data(COMPOSE_PATH)
        alert_cfg = load_text(ALERTMANAGER_CONFIG_PATH)
    except (FileNotFoundError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    service_data = get_service(compose_data, "alertmanager")
    if service_data is None:
        print(f"{COMPOSE_PATH}: missing `alertmanager` service", file=sys.stderr)
        return 1

    if not _has_render_then_exec_flow(service_data):
        failures.append(
            f"{COMPOSE_PATH}: alertmanager command must render /etc/alertmanager/alertmanager.yml into /tmp/alertmanager.yml before exec alertmanager --config.file=/tmp/alertmanager.yml"
        )

    referenced_env_vars = set(ENV_TOKEN_RE.findall(alert_cfg))
    declared_env_vars = get_environment_keys(service_data)
    missing_render_tokens = _missing_sed_env_tokens(service_data, referenced_env_vars)
    if missing_render_tokens:
        failures.append(
            f"{COMPOSE_PATH}: alertmanager command is missing runtime render tokens for: {', '.join(missing_render_tokens)}"
        )

    missing = sorted(referenced_env_vars - declared_env_vars)
    if missing:
        failures.append(
            f"{COMPOSE_PATH}: alertmanager environment is missing variables referenced by alertmanager/alertmanager.yml: {', '.join(missing)}"
        )

    rendered_cfg = alert_cfg
    for var in sorted(referenced_env_vars):
        rendered_cfg = rendered_cfg.replace(f'${{{var}}}', f'ci-{var.lower()}')
    if '${' in rendered_cfg:
        failures.append('alertmanager/alertmanager.yml still contains unresolved ${...} tokens after env expansion simulation')

    if failures:
        print("Alertmanager runtime config check failed:", file=sys.stderr)
        for item in failures:
            print(f"- {item}", file=sys.stderr)
        return 1

    print("Alertmanager runtime config check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
