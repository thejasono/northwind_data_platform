#!/usr/bin/env python3
"""Fail when production application services publish public host ports without waiver metadata."""
from __future__ import annotations

import sys
from pathlib import Path

from scripts.ci.lib.reporting import report_failures
from scripts.ci.compose_parsing import get_labels, get_ports, get_service, load_compose_data

COMPOSE_FILE = Path("docker-compose.prod.yaml")
APPLICATION_SERVICES = ("api",)
WAIVER_ENABLED_LABEL = "ci.public_port_exposure_waiver"
WAIVER_METADATA_LABELS = (
    WAIVER_ENABLED_LABEL,
    "ci.public_port_exposure_waiver_reason",
    "ci.public_port_exposure_waiver_ticket",
    "ci.public_port_exposure_waiver_owner",
)


def _has_public_port_mapping(service_data: dict) -> bool:
    for port in get_ports(service_data):
        if "/" in port:
            port = port.split("/", 1)[0]
        if ":" not in port:
            continue
        if port.startswith("127.0.0.1:") or port.startswith("localhost:"):
            continue
        return True
    return False


def _has_valid_waiver(service_data: dict) -> bool:
    labels = get_labels(service_data)
    if labels.get(WAIVER_ENABLED_LABEL, "").lower() != "true":
        return False
    return all(labels.get(key, "").strip() for key in WAIVER_METADATA_LABELS[1:])


def main() -> int:
    failures: list[str] = []
    try:
        compose_data = load_compose_data(COMPOSE_FILE)
    except (FileNotFoundError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    for service in APPLICATION_SERVICES:
        service_data = get_service(compose_data, service)
        if service_data is None:
            failures.append(f"{COMPOSE_FILE}: missing `{service}` service")
            continue
        if _has_public_port_mapping(service_data) and not _has_valid_waiver(service_data):
            failures.append(
                f"{COMPOSE_FILE}: `{service}` exposes host ports publicly; remove ports or add labels "
                "ci.public_port_exposure_waiver=true plus reason/ticket/owner metadata"
            )

    return report_failures(
        "Production public port exposure check",
        failures,
        "Production public port exposure check passed.",
    )


if __name__ == "__main__":
    raise SystemExit(main())
