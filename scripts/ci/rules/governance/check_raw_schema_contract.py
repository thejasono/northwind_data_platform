#!/usr/bin/env python3
"""CI contract guard for raw schema wiring between dbt and nightly orchestration.

Purpose:
- Ensure dbt sources and runtime orchestration resolve the same ``raw_schema`` value.
- Prevent silent drift where ingestion writes one schema while dbt reads another.

How it works:
- Reads ``dbt/models/sources/src_raw.yml`` and ``scripts/pipeline/run_nightly.py``.
- Applies explicit substring checks for required wiring statements (schema var
  indirection, settings usage, dbt vars injection, runner construction).

Operational contract:
- Prints a namespaced error and exits non-zero on first missing requirement.
- Prints a success line and exits zero when all constraints are present.

This script intentionally uses static string checks (not AST parsing) because the
required contract is narrow, stable, and easy to validate deterministically in CI.
"""


from __future__ import annotations

import sys
from pathlib import Path

# Resolve repository root from this file location:
# scripts/ci/gates.py gate_repo_hygiene -> parents[3] = repo root.
ROOT = Path(__file__).resolve().parents[4]
DBT_SOURCE = ROOT / "dbt/models/sources/src_raw.yml"
NIGHTLY = ROOT / "scripts/pipeline/run_nightly.py"


def fail(message: str) -> None:
    """Print a namespaced error message and exit non-zero for CI."""
    print(f"[raw-schema-contract] {message}", file=sys.stderr)
    raise SystemExit(1)


# Read full text once; checks below are pure substring presence checks.
dbt_text = DBT_SOURCE.read_text(encoding="utf-8")
nightly_text = NIGHTLY.read_text(encoding="utf-8")

# dbt sources must use var('raw_schema', 'raw') indirection instead of a hardcoded schema.
if (
    "var('raw_schema', 'raw')" not in dbt_text
    and 'var("raw_schema", "raw")' not in dbt_text
):
    fail("dbt source schema must use var('raw_schema', 'raw')")

# run_nightly.py must source raw_schema from application settings.
if "raw_schema = settings.raw_schema" not in nightly_text:
    fail(
        "run_nightly.py must source raw_schema from app.core.config.settings.raw_schema"
    )

# LocalDbtRunner in nightly path must inject raw_schema into dbt --vars payload.
if 'vars_payload["raw_schema"] = self.raw_schema' not in nightly_text:
    fail("LocalDbtRunner must inject raw_schema into dbt --vars payload")

# Nightly pipeline must pass configured raw_schema into LocalDbtRunner constructor.
if "LocalDbtRunner(" not in nightly_text or 'raw_schema=raw_schema' not in nightly_text:
    fail("Nightly pipeline must pass configured raw_schema into LocalDbtRunner")

print("[raw-schema-contract] contract is aligned")
