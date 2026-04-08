#!/usr/bin/env python3
"""Render pgAdmin nginx ACL include file from environment variables."""

from __future__ import annotations

import argparse
import ipaddress
import os
import sys

DEFAULT_ALLOWED_CIDRS = "10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"


def resolve_allowed_cidrs(*, cidrs_raw: str | None, legacy_cidr_raw: str | None, default_cidrs: str) -> str:
    if cidrs_raw and cidrs_raw.strip():
        return cidrs_raw
    if legacy_cidr_raw and legacy_cidr_raw.strip():
        return legacy_cidr_raw
    return default_cidrs


def parse_allowed_cidrs(raw_value: str) -> list[str]:
    cidrs: list[str] = []
    for token in (part.strip() for part in raw_value.split(",")):
        if not token:
            continue
        if "/" not in token:
            raise ValueError(f"invalid CIDR '{token}': missing prefix length")
        try:
            ipaddress.ip_network(token, strict=False)
        except ValueError as exc:
            raise ValueError(f"invalid CIDR '{token}': {exc}") from exc
        cidrs.append(token)

    if not cidrs:
        raise ValueError("no valid CIDR entries provided")
    return cidrs


def render_acl(cidr_entries: list[str]) -> str:
    lines = [f"allow {cidr};" for cidr in cidr_entries]
    lines.append("deny all;")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, help="Path for generated nginx ACL include file")
    args = parser.parse_args()

    raw = resolve_allowed_cidrs(
        cidrs_raw=os.getenv("PGADMIN_EDGE_ALLOWED_CIDRS") or os.getenv("PGADMIN_ALLOWED_CIDRS"),
        legacy_cidr_raw=os.getenv("PGADMIN_ALLOWED_CIDR"),
        default_cidrs=DEFAULT_ALLOWED_CIDRS,
    )

    try:
        cidrs = parse_allowed_cidrs(raw)
    except ValueError as exc:
        print(f"[pgadmin-acl] ERROR: {exc}", file=sys.stderr)
        return 1

    with open(args.output, "w", encoding="utf-8") as handle:
        handle.write(render_acl(cidrs))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
