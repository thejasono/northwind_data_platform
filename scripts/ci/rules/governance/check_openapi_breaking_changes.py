#!/usr/bin/env python3
"""Fail on unapproved OpenAPI breaking changes compared with baseline."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _load_openapi(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _classify_breaking_changes(baseline: dict, current: dict) -> list[str]:
    failures: list[str] = []

    baseline_paths = baseline.get("paths", {})
    current_paths = current.get("paths", {})
    for path, methods in baseline_paths.items():
        if path not in current_paths:
            failures.append(f"remove path {path}")
            continue
        for method, op in methods.items():
            if method not in current_paths[path]:
                failures.append(f"remove operation {method.upper()} {path}")
                continue
            current_op = current_paths[path][method]
            base_req = {
                p.get("name")
                for p in op.get("parameters", [])
                if p.get("required") is True and p.get("name")
            }
            cur_req = {
                p.get("name")
                for p in current_op.get("parameters", [])
                if p.get("required") is True and p.get("name")
            }
            for added in sorted(cur_req - base_req):
                if f"{{{added}}}" in path:
                    continue
                failures.append(
                    f"required parameter added {method.upper()} {path}::{added}"
                )

    base_components = baseline.get("components", {}).get("schemas", {})
    cur_components = current.get("components", {}).get("schemas", {})
    for schema_name, schema in base_components.items():
        if schema_name not in cur_components:
            failures.append(f"remove schema components/schemas/{schema_name}")
            continue
        current_schema = cur_components[schema_name]

        base_required = set(schema.get("required", []))
        cur_required = set(current_schema.get("required", []))
        for field in sorted(cur_required - base_required):
            failures.append(
                f"required field added components/schemas/{schema_name}::{field}"
            )

        base_props = schema.get("properties", {})
        cur_props = current_schema.get("properties", {})
        for prop_name, prop in base_props.items():
            if prop_name not in cur_props:
                failures.append(
                    f"remove property components/schemas/{schema_name}::{prop_name}"
                )
                continue
            cur_prop = cur_props[prop_name]
            base_type = prop.get("type")
            cur_type = cur_prop.get("type")
            if base_type and cur_type and base_type != cur_type:
                failures.append(
                    f"type narrowed components/schemas/{schema_name}::{prop_name} {base_type}->{cur_type}"
                )

            base_enum = prop.get("enum")
            cur_enum = cur_prop.get("enum")
            if isinstance(base_enum, list) and isinstance(cur_enum, list):
                dropped = sorted(set(base_enum) - set(cur_enum))
                if dropped:
                    failures.append(
                        f"enum contraction components/schemas/{schema_name}::{prop_name} dropped={dropped}"
                    )

    return failures


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", default="docs/domains/api/openapi-baseline.json")
    parser.add_argument("--current", required=True)
    parser.add_argument(
        "--approval-file", default="docs/domains/api/breaking-change-approvals.txt"
    )
    args = parser.parse_args()

    baseline = _load_openapi(Path(args.baseline))
    current = _load_openapi(Path(args.current))

    approved = set()
    approval_path = Path(args.approval_file)
    if approval_path.exists():
        approved = {
            line.split("APPROVED:", 1)[1].strip()
            for line in approval_path.read_text(encoding="utf-8").splitlines()
            if line.strip().startswith("APPROVED:")
        }

    failures = [
        item
        for item in _classify_breaking_changes(baseline, current)
        if item not in approved
    ]

    if failures:
        print("OpenAPI diff check failed:", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1

    print("OpenAPI diff check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
