from __future__ import annotations

import re
from pathlib import Path

from scripts.ci.compose_parsing import (
    ComposeData,
    get_command_args,
    get_environment_keys,
    get_ports,
    get_service,
)


def _command_text(service: dict | None) -> str:
    if service is None:
        return ""
    return " ".join(get_command_args(service))


def _list_field_values(service: dict | None, key: str) -> list[str]:
    if service is None:
        return []

    value = service.get(key)
    if not isinstance(value, list):
        return []

    items: list[str] = []
    for item in value:
        if isinstance(item, str):
            items.append(item.strip())
    return items


def _environment_values(service: dict | None) -> dict[str, str]:
    if service is None:
        return {}

    environment = service.get("environment")
    values: dict[str, str] = {}
    if isinstance(environment, dict):
        for key, value in environment.items():
            key_str = str(key).strip()
            if key_str:
                values[key_str] = "" if value is None else str(value).strip()
        return values

    if isinstance(environment, list):
        for item in environment:
            if isinstance(item, str):
                cleaned = item.split("#", 1)[0].strip()
                if not cleaned:
                    continue
                key, _, raw_value = cleaned.partition("=")
                key = key.strip()
                if key:
                    values[key] = raw_value.strip()
            elif isinstance(item, dict):
                for key, value in item.items():
                    key_str = str(key).strip()
                    if key_str:
                        values[key_str] = "" if value is None else str(value).strip()
    return values


def _extract_envsubst_vars(command_text: str) -> set[str] | None:
    match = re.search(r"envsubst\s+'([^']+)'", command_text)
    if not match:
        return None
    return set(match.group(1).split())



def check_pgadmin_edge_service(compose_data: ComposeData, compose_file: Path) -> list[str]:
    failures: list[str] = []
    edge_service = get_service(compose_data, "pgadmin_edge")
    adapter_service = get_service(compose_data, "pgadmin_ingress_adapter")
    preserve_edge_service = get_service(compose_data, "pgadmin_edge_preserve_ip")
    preserve_ingress_service = get_service(compose_data, "pgadmin_ingress_adapter_preserve_ip")

    if edge_service is None and adapter_service is None:
        return failures
    if edge_service is None or adapter_service is None:
        failures.append(f"{compose_file}: pgAdmin shared ingress services must be defined together when enabled")
        return failures

    edge_env_keys = get_environment_keys(edge_service or {})
    if "PGADMIN_EDGE_ALLOWED_CIDRS" not in edge_env_keys:
        failures.append(f"{compose_file}: pgadmin_edge must reference PGADMIN_EDGE_ALLOWED_CIDRS")
    if "PGADMIN_EDGE_TRUSTED_PROXY_CIDRS" not in edge_env_keys:
        failures.append(
            f"{compose_file}: pgadmin_edge must reference PGADMIN_EDGE_TRUSTED_PROXY_CIDRS"
        )

    if edge_service is not None and get_ports(edge_service):
        failures.append(f"{compose_file}: pgadmin_edge must not publish host ports")

    if adapter_service is not None and "${PGADMIN_HTTPS_HOST_PORT:-5443}:443" not in get_ports(adapter_service):
        failures.append(
            f"{compose_file}: pgadmin_ingress_adapter must publish ${{PGADMIN_HTTPS_HOST_PORT:-5443}}:443"
        )

    edge_command = _command_text(edge_service)
    if "render_pgadmin_acl.py" not in edge_command:
        failures.append(
            f"{compose_file}: pgadmin_edge command must invoke scripts/pgadmin/render_pgadmin_acl.py"
        )

    edge_volumes = _list_field_values(edge_service, "volumes")
    expected_tls_dir_mount = "${PGADMIN_TLS_HOST_DIR:-./secrets/pgadmin}:/etc/nginx/tls:ro"
    if expected_tls_dir_mount not in edge_volumes:
        failures.append(
            f"{compose_file}: pgadmin_edge must mount PGADMIN_TLS_HOST_DIR into /etc/nginx/tls"
        )
    if "${PGADMIN_TLS_CERT_PATH:-./secrets/pgadmin/tls.crt}:/etc/nginx/tls/tls.crt:ro" in edge_volumes:
        failures.append(
            f"{compose_file}: pgadmin_edge must not bind tls.crt directly; mount PGADMIN_TLS_HOST_DIR instead"
        )
    if "${PGADMIN_TLS_KEY_PATH:-./secrets/pgadmin/tls.key}:/etc/nginx/tls/tls.key:ro" in edge_volumes:
        failures.append(
            f"{compose_file}: pgadmin_edge must not bind tls.key directly; mount PGADMIN_TLS_HOST_DIR instead"
        )

    if "sed 's/^\\s*//;s/\\s*$//'" in edge_command or "awk 'NF {print \"allow \"" in edge_command:
        failures.append(
            f"{compose_file}: pgadmin_edge ACL generation must not use inline sed/awk snippets"
        )

    tls_guard_snippets = (
        "for tls_file in /etc/nginx/tls/tls.crt /etc/nginx/tls/tls.key",
        'if [ -d "$$tls_file" ]; then',
        'if [ ! -s "$$tls_file" ]; then',
    )
    for snippet in tls_guard_snippets:
        if snippet not in edge_command:
            failures.append(f"{compose_file}: pgadmin_edge must validate TLS files before nginx startup")
            break

    tls_init_service = get_service(compose_data, "pgadmin_tls_init")
    if tls_init_service is None:
        failures.append(f"{compose_file}: pgadmin_tls_init is required when pgAdmin shared ingress is enabled")

    edge_depends = (edge_service or {}).get("depends_on") if edge_service else None
    if not isinstance(edge_depends, dict):
        failures.append(f"{compose_file}: pgadmin_edge must declare depends_on readiness checks")
    else:
        tls_dep = edge_depends.get("pgadmin_tls_init")
        if not isinstance(tls_dep, dict) or tls_dep.get("condition") != "service_completed_successfully":
            failures.append(
                f"{compose_file}: pgadmin_edge must depend on pgadmin_tls_init with condition service_completed_successfully"
            )

    adapter_depends = (adapter_service or {}).get("depends_on") if adapter_service else None
    if isinstance(adapter_depends, dict):
        tls_dep = adapter_depends.get("pgadmin_tls_init")
        if not isinstance(tls_dep, dict) or tls_dep.get("condition") != "service_completed_successfully":
            failures.append(
                f"{compose_file}: pgadmin_ingress_adapter must depend on pgadmin_tls_init with condition service_completed_successfully"
            )
    elif adapter_service is not None:
        failures.append(f"{compose_file}: pgadmin_ingress_adapter must declare depends_on readiness checks")

    for service_name, service_data in (
        ("pgadmin_ingress_adapter", adapter_service),
        ("pgadmin_edge_preserve_ip", preserve_edge_service),
        ("pgadmin_ingress_adapter_preserve_ip", preserve_ingress_service),
    ):
        if service_data is None:
            continue
        volumes = _list_field_values(service_data, "volumes")
        if expected_tls_dir_mount not in volumes:
            failures.append(
                f"{compose_file}: {service_name} must mount PGADMIN_TLS_HOST_DIR into /etc/nginx/tls"
            )

    for service_name, service_data in (
        ("pgadmin_edge_preserve_ip", preserve_edge_service),
        ("pgadmin_ingress_adapter_preserve_ip", preserve_ingress_service),
    ):
        if service_data is None:
            continue
        depends_on = service_data.get("depends_on")
        if not isinstance(depends_on, dict):
            failures.append(f"{compose_file}: {service_name} must declare depends_on readiness checks")
            continue
        tls_dep = depends_on.get("pgadmin_tls_init")
        if not isinstance(tls_dep, dict) or tls_dep.get("condition") != "service_completed_successfully":
            failures.append(
                f"{compose_file}: {service_name} must depend on pgadmin_tls_init with condition service_completed_successfully"
            )

    return failures


def check_ingress_env_vars(
    compose_data: ComposeData,
    compose_file: Path,
    required_ingress_env_keys: tuple[str, ...],
    service: str,
) -> list[str]:
    failures: list[str] = []
    service_data = get_service(compose_data, service)
    if service_data is None:
        return failures

    env_keys = get_environment_keys(service_data)
    for key in required_ingress_env_keys:
        if key not in env_keys:
            failures.append(f"{compose_file}: {service} must define `{key}` in environment")
    return failures


def check_compose_envsubst_variables(
    compose_data: ComposeData,
    compose_file: Path,
    required_ingress_envsubst_vars: set[str],
) -> list[str]:
    failures: list[str] = []

    ingress_service = get_service(compose_data, "pgadmin_ingress_adapter")
    if ingress_service is not None:
        ingress_vars = _extract_envsubst_vars(_command_text(ingress_service))
        if ingress_vars is None:
            failures.append(
                f"{compose_file}: pgadmin_ingress_adapter must render nginx config with envsubst"
            )
        else:
            missing_ingress_vars = sorted(required_ingress_envsubst_vars - ingress_vars)
            if missing_ingress_vars:
                failures.append(
                    f"{compose_file}: pgadmin_ingress_adapter envsubst missing variables: {', '.join(missing_ingress_vars)}"
                )

    preserve_service = get_service(compose_data, "pgadmin_ingress_adapter_preserve_ip")
    if preserve_service is not None:
        preserve_vars = _extract_envsubst_vars(_command_text(preserve_service))
        if preserve_vars is None:
            failures.append(
                f"{compose_file}: pgadmin_ingress_adapter_preserve_ip must render nginx config with envsubst"
            )
        else:
            missing_preserve_vars = sorted(required_ingress_envsubst_vars - preserve_vars)
            extra_preserve_vars = sorted(preserve_vars - required_ingress_envsubst_vars)
            if missing_preserve_vars:
                failures.append(
                    f"{compose_file}: pgadmin_ingress_adapter_preserve_ip envsubst missing variables: {', '.join(missing_preserve_vars)}"
                )
            if extra_preserve_vars:
                failures.append(
                    f"{compose_file}: pgadmin_ingress_adapter_preserve_ip envsubst has unexpected variables: {', '.join(extra_preserve_vars)}"
                )

    return failures


def check_preserve_ip_profile(compose_data: ComposeData, compose_file: Path) -> list[str]:
    failures: list[str] = []
    preserve_edge_service = get_service(compose_data, "pgadmin_edge_preserve_ip")
    preserve_ingress_service = get_service(compose_data, "pgadmin_ingress_adapter_preserve_ip")

    if preserve_edge_service is None and preserve_ingress_service is None:
        return failures
    if preserve_edge_service is None or preserve_ingress_service is None:
        failures.append(f"{compose_file}: shared-preserve-ip profile must define both preserve services when enabled")
        return failures

    if "shared-preserve-ip" not in preserve_edge_service.get("profiles", []):
        failures.append(f"{compose_file}: pgadmin_edge_preserve_ip must be isolated to shared-preserve-ip profile")
    if "shared-preserve-ip" not in preserve_ingress_service.get("profiles", []):
        failures.append(f"{compose_file}: pgadmin_ingress_adapter_preserve_ip must be isolated to shared-preserve-ip profile")

    edge_env_values = _environment_values(preserve_edge_service)
    ingress_env_values = _environment_values(preserve_ingress_service)

    if edge_env_values.get("PGADMIN_EDGE_REQUIRE_TRUSTED_PROXY_CIDRS") != "true":
        failures.append(
            f"{compose_file}: pgadmin_edge_preserve_ip must require non-empty PGADMIN_EDGE_TRUSTED_PROXY_CIDRS"
        )
    if preserve_ingress_service.get("network_mode") != "host":
        failures.append(f"{compose_file}: pgadmin_ingress_adapter_preserve_ip must use network_mode: host")
    if ingress_env_values.get("PGADMIN_INGRESS_LISTEN_PORT") != "${PGADMIN_HTTPS_HOST_PORT:-5443}":
        failures.append(
            f"{compose_file}: pgadmin_ingress_adapter_preserve_ip must bind PGADMIN_HTTPS_HOST_PORT directly"
        )
    if "127.0.0.1:${PGADMIN_EDGE_INTERNAL_HOST_PORT:-15443}:443" not in get_ports(preserve_edge_service):
        failures.append(
            f"{compose_file}: pgadmin_edge_preserve_ip must only expose a localhost-only internal listener"
        )

    return failures
