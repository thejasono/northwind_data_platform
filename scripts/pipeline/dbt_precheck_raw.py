"""Run raw relation precheck, bootstrap nightly on failure, then recheck.

This wrapper exists to avoid shell-group syntax in Makefile recipes that can be
incompatible for some Windows ``make`` users.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys


def _env_truthy(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run raw precheck; bootstrap nightly with --allow-rerun on failure."
    )
    parser.add_argument("--dsn", required=True, help="Database DSN for run_nightly")
    return parser.parse_args()


def run_check_raw_relations() -> int:
    return subprocess.run(["python", "-m", "scripts.pipeline.check_raw_relations"]).returncode


def run_nightly_bootstrap(dsn: str) -> int:
    cmd = [
        "python",
        "-m",
        "scripts.pipeline.run_nightly",
        "--dsn",
        dsn,
        "--allow-rerun",
        "--skip-dbt",
    ]

    watermark_override_start = os.getenv("WATERMARK_OVERRIDE_START")
    watermark_override_tables = os.getenv("WATERMARK_OVERRIDE_TABLES")
    allow_future_watermark_override = _env_truthy("ALLOW_FUTURE_WATERMARK_OVERRIDE")

    if watermark_override_start:
        cmd.extend(["--watermark-override-start", watermark_override_start])
    if watermark_override_tables:
        cmd.extend(["--watermark-override-tables", watermark_override_tables])
    if allow_future_watermark_override:
        cmd.append("--allow-future-watermark-override")
    return subprocess.run(cmd).returncode



def _print_override_preflight_hint() -> None:
    override_start = os.getenv("WATERMARK_OVERRIDE_START")
    override_tables = os.getenv("WATERMARK_OVERRIDE_TABLES")
    allow_future = _env_truthy("ALLOW_FUTURE_WATERMARK_OVERRIDE")

    if not any([override_start, override_tables, allow_future]):
        return

    active_overrides: list[str] = []
    if override_start:
        active_overrides.append(f"WATERMARK_OVERRIDE_START={override_start}")
    if override_tables:
        active_overrides.append(f"WATERMARK_OVERRIDE_TABLES={override_tables}")
    if allow_future:
        active_overrides.append("ALLOW_FUTURE_WATERMARK_OVERRIDE=true")

    print(
        "[preflight] Watermark override env vars detected: "
        + ", ".join(active_overrides)
        + ". Verify table names match configured sources (for example app.customers,app.orders) "
        + "and that future start timestamps require ALLOW_FUTURE_WATERMARK_OVERRIDE=true.",
        file=sys.stderr,
    )

def main() -> int:
    args = parse_args()
    _print_override_preflight_hint()

    first_check_code = run_check_raw_relations()
    if first_check_code == 0:
        return 0

    run_nightly_bootstrap(args.dsn)
    return run_check_raw_relations()


if __name__ == "__main__":
    raise SystemExit(main())
