# API key lifecycle runbook


## Owner
Platform Operations

## Escalation path
Primary: Platform on-call. Secondary: SRE duty manager.

## Detection signals
CI gate failures, production alerts, and operator reports for this workflow.

## First-response commands
- `ENV=local DATABASE_URL=postgresql://postgres:postgres@localhost:5432/northwind PYTHONPATH=. python scripts/ci/gates.py gate_runtime_contracts`
- `ENV=local DATABASE_URL=postgresql://postgres:postgres@localhost:5432/northwind PYTHONPATH=. python scripts/ci/gates.py gate_security_baseline`

## Mitigation steps
1. Contain impact by pausing deploy/promote actions.
2. Capture failing command output and relevant logs/artifacts.
3. Apply documented remediation in this runbook and re-run validation.

## Post-incident follow-up template
- Incident ID:
- Start/end time (UTC):
- Customer impact summary:
- Root cause:
- Corrective actions:
- Owner and due dates:

## Planned rotation procedure
1. Prepare new key material in the target source (`API_KEYS`, `API_KEY_HASHES`, secret material at `API_KEY_SECRET_PATH`, or DB rows in `API_KEY_TABLE`). For local file-based bootstrap, copy `secrets/api-keys/local-dev-api-keys.example.json` to an untracked `secrets/api-keys/local-dev-api-keys.json` and replace placeholders.
2. Keep old and new keys active during overlap; set overlap window to at least `2 x API_KEY_RELOAD_SECONDS`.
3. Deploy config/secret/table update and wait for cache refresh.
4. Verify audit stream emits:
   - `KEY_STORE_ROTATION` (`reason_code=key_material_changed`)
   - `API_KEY_CACHE_REFRESH` on degraded refresh paths (if any source is unavailable)
5. Deactivate old key material only after successful verification queries.

## Emergency revocation procedure
1. Remove the compromised key from all configured sources in this order: secret manager (`API_KEY_SECRET_PATH`), DB (`API_KEY_TABLE`), then static config (`API_KEYS`/`API_KEY_HASHES`).
2. If a key is removed from one source but still present in another source, the key remains active until all sources remove it; plain-text mapping takes precedence over hashed mapping when both exist.
3. Force cache propagation by waiting for at least one `API_KEY_RELOAD_SECONDS` interval and replaying a protected request with the revoked credential.
4. Confirm emitted events:
   - `KEY_STORE_ROTATION`
   - `API_KEY_REVOCATION_EFFECTIVE` (`reason_code=key_material_removed`)
   - `API_KEY_CACHE_REFRESH` if any source refresh degraded.

## Rollback and failure handling
- If source refresh partially fails, runtime reuses stale cache and emits `API_KEY_CACHE_REFRESH` with `outcome=degraded` and `cache_reused=true`.
- During rollback, restore last known-good source state and verify that degraded mode clears after next successful refresh.
- If revocation fails in one region/source, treat revocation as incomplete and continue denylist removal until `API_KEY_REVOCATION_EFFECTIVE` appears with non-zero `revoked_total_count`.

## Verification checklist
- [ ] Rotation emitted `KEY_STORE_ROTATION` in `app/observability/security_audit.py` event taxonomy.
- [ ] Revocation emitted `API_KEY_REVOCATION_EFFECTIVE` with `reason_code=key_material_removed`.
- [ ] Cache lifecycle emitted `API_KEY_CACHE_REFRESH` for degraded refresh or recovery transitions.
- [ ] Post-revocation request returns `401` for revoked credential after reload window.
- [ ] Source precedence check completed: key not considered revoked while still present in any configured source.
