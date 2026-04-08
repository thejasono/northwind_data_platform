from __future__ import annotations

from pathlib import Path

CI_ROOT = Path(__file__).resolve().parents[1]
CATALOG_DIR = CI_ROOT / "catalog"
CONFIG_DIR = CI_ROOT / "config"
CONTRACTS_DIR = CI_ROOT / "contracts"

RULES_CATALOG = CATALOG_DIR / "rules_catalog.json"
POLICY_EXEMPTIONS = CONFIG_DIR / "policy_exemptions.json"
DIGEST_PIN_WAIVERS = CONFIG_DIR / "digest_pin_waivers.json"
PERFORMANCE_THRESHOLDS = CONFIG_DIR / "performance_thresholds.json"
REPOSITORY_SECRET_ALLOWLIST = CONFIG_DIR / "repository_secret_allowlist.txt"
TENANT_GUARD_EXCEPTIONS = CONFIG_DIR / "tenant_guard_exceptions.txt"
DR_EVIDENCE_SCHEMA = CONTRACTS_DIR / "dr_evidence_schema.json"
RELEASE_EVIDENCE_CONTRACT = CONTRACTS_DIR / "release_evidence_contract.json"
