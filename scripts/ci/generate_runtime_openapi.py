#!/usr/bin/env python3
"""Generate OpenAPI from runtime app wiring."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

if __package__ in {None, ""}:
    script_path = Path(__file__).resolve()
    scripts_index = script_path.parts.index("scripts")
    repo_root = Path(*script_path.parts[:scripts_index])
    sys.path.insert(0, str(repo_root))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument(
        "--route-profile",
        choices=["core-only", "northwind-example"],
        default=None,
        help="Override API_ROUTE_PROFILE for OpenAPI generation.",
    )
    args = parser.parse_args()

    if args.route_profile:
        os.environ["API_ROUTE_PROFILE"] = args.route_profile

    from app.runtime.main import app

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(f"Generated runtime OpenAPI at {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
