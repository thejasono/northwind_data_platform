# CI Gates

Primary CI entrypoint remains `scripts/ci/gates.py`.

## Stable contracts
- CLI: `python scripts/ci/gates.py <gate|all>`
- Catalog: `scripts/ci/catalog/rules_catalog.json`
- Rule IDs remain stable across migrations (`rule_id` is the contract key)
- Gate payload JSON shape: `scripts/ci/lib/output.py`

## Layout
- `scripts/ci/gates.py`: stable gate runner entrypoint
- `scripts/ci/lib/`: runtime helpers + path registry (`paths.py`)
- `scripts/ci/rules/`: checker implementations by domain
- `scripts/ci/catalog/`: rule catalog assets
- `scripts/ci/config/`: waivers / allowlists / thresholds / exemptions
- `scripts/ci/contracts/`: evidence contract schemas
- `scripts/ci/bin/`: shell wrappers used by workflows
- `scripts/ci/migration/`: permanent parity governance assets (`run_dual_parity.py`, `rule_parity_matrix.json`)

## Governance guards
- `check_rule_catalog_integrity` enforces:
  - valid catalog schema
  - all catalog commands reference executable implementations
  - all catalog `rule_id` values are mapped in the parity matrix
  - no orphan checker modules under `scripts/ci/rules/**`
- `check_no_duplicate_helpers` prevents helper drift/duplication.
- CI scripts rely on shared bootstrap behavior from `scripts/ci/lib/bootstrap.py`; duplicated repo-root preambles are disallowed by tests.

## Extension path
1. Add checker under `scripts/ci/rules/<domain>/`.
2. Register it in `scripts/ci/catalog/rules_catalog.json`.
3. Add/update a mapping row in `scripts/ci/migration/rule_parity_matrix.json` (including owner/disposition/reason for non-equivalent parity).
4. Add/update `tests/ci/test_ci_*` coverage.
5. Run:
   - `python scripts/ci/rules/governance/check_rule_catalog_integrity.py`
   - `python scripts/ci/rules/governance/check_no_duplicate_helpers.py`

## Migration lifecycle policy
- Policy: **permanent governance assets**.
- `scripts/ci/migration/rule_parity_matrix.json` remains required and must cover every catalog `rule_id`.
- Non-equivalent parity rows (`intentional_stricter` / `intentional_relaxation`) must include `owner`, `disposition`, and `reason`.
- `scripts/ci/migration/run_dual_parity.py` generates `artifacts/ci_rule_parity_results.json` for diagnostics only. That JSON is CI-generated and uploaded as a workflow artifact, not committed source.

## Import path policy
- Canonical paths only; no backward-compat import guarantees.
- Deprecated/removed shim import paths (for example `app.api`, `app.database`, `app.compat*`) are CI-blocked by `scripts/ci/rules/governance/check_deprecated_imports.py`.
- Apply this policy across runtime code (`app/`), tests (`tests/`), and CI scripts (`scripts/`).
