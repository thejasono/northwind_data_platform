# Runbook: idempotency anomaly spikes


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

**Owner:** API reliability owner  
**Tier:** T1-required  
**Last reviewed:** 2026-03-10  
**Review cadence:** 30 days

## Trigger conditions
Use this runbook when replay/conflict metrics exceed SLO thresholds or duplicate-write behavior appears in downstream datasets.

## Immediate response
1. Confirm anomaly is active (not stale alert data).
2. Sample affected idempotency keys and compare request payload hash mismatches.
3. Identify top noisy clients/endpoints and retry patterns.
4. Check Redis/DB backend health if idempotency storage uses external dependency.

## Diagnostic checklist
- Distribution by endpoint/client key.
- Hash mismatch vs exact replay ratios.
- Retry intervals and total attempt counts from offending clients.
- Any recent release/config changes in idempotency middleware or storage backend.

## Mitigation options
1. Enforce strict key requirements on affected write endpoints.
2. Isolate or rate-limit noisy clients with malformed retry behavior.
3. Increase temporary observability sampling for idempotency decision traces.
4. If backend degradation causes anomalies, coordinate with:
   - [Database outage and latency](./db-outage-latency.md)
   - [Readiness failures](./readiness-failures.md)
5. If linked to release regression, execute [Rollback](./rollback.md).

## Exit criteria
- Replay/conflict metrics return to SLO band.
- No new duplicate side effects observed in downstream checks.
- Client owners acknowledge corrective retry-policy actions.
- Incident timeline documents key samples, mitigations, and follow-up actions.
