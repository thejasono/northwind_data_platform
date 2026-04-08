#!/usr/bin/env python3
"""Fail CI when runtime container execution reverts to root."""
from __future__ import annotations

import re
import sys
from pathlib import Path

from scripts.ci.lib.reporting import report_failures
from scripts.ci.compose_parsing import get_service, load_compose_data, load_text

DOCKERFILE = Path("Dockerfile")
COMPOSE_FILE = Path("docker-compose.prod.yaml")
FROM_STAGE_PATTERN = re.compile(
    r"(?im)^FROM\s+(?P<image>\S+)\s+AS\s+(?P<name>[A-Za-z0-9._-]+)\s*$"
)


def _runtime_stage_body(dockerfile_text: str) -> str | None:
    matches = list(FROM_STAGE_PATTERN.finditer(dockerfile_text))
    for index, match in enumerate(matches):
        if match.group("name").lower() != "runtime":
            continue
        stage_start = match.end()
        stage_end = matches[index + 1].start() if index + 1 < len(matches) else len(dockerfile_text)
        return dockerfile_text[stage_start:stage_end]
    return None


def main() -> int:
    if not DOCKERFILE.exists():
        print(f"Missing required file: {DOCKERFILE}", file=sys.stderr)
        return 1

    dockerfile_text = load_text(DOCKERFILE)
    runtime_body = _runtime_stage_body(dockerfile_text)
    if runtime_body is None:
        print("Runtime stage not found in Dockerfile", file=sys.stderr)
        return 1
    failures: list[str] = []

    if 'APP_UID=10001' not in runtime_body or 'APP_GID=10001' not in runtime_body:
        failures.append("runtime stage must define fixed APP_UID=10001 and APP_GID=10001")

    user_match = re.search(r"(?m)^USER\s+([^\n]+)$", runtime_body)
    if user_match is None:
        failures.append("runtime stage must declare USER")
    else:
        user_value = user_match.group(1).strip()
        allowed = {"10001:10001", "$APP_UID:$APP_GID"}
        if user_value not in allowed:
            failures.append(
                f"runtime stage USER must be one of {sorted(allowed)}; found: {user_value}"
            )

    if not COMPOSE_FILE.exists():
        failures.append(f"missing required file: {COMPOSE_FILE}")
    else:
        try:
            compose_data = load_compose_data(COMPOSE_FILE)
        except ValueError as exc:
            failures.append(str(exc))
            compose_data = None
        if compose_data is not None:
            for service in ("api", "migrate"):
                service_data = get_service(compose_data, service)
                if service_data is None:
                    failures.append(f"{COMPOSE_FILE}: missing `{service}` service")
                    continue
                user_value = service_data.get("user")
                if user_value is None:
                    failures.append(f"{COMPOSE_FILE}: `{service}` must set user: 10001:10001")
                    continue
                if str(user_value).strip().strip('"\'') != "10001:10001":
                    failures.append(
                        f"{COMPOSE_FILE}: `{service}` must run as 10001:10001; found {str(user_value).strip()}"
                    )

    return report_failures(
        "Runtime non-root check",
        failures,
        "Runtime non-root check passed.",
    )


if __name__ == "__main__":
    raise SystemExit(main())
