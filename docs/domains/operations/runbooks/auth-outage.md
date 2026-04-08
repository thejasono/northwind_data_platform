# Runbook: authentication outage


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

**Owner:** Platform API on-call  
**Tier:** T1-required  
**Last reviewed:** 2026-03-10  
**Review cadence:** 30 days

## Trigger conditions
Use this runbook when any of the following are true:
- `auth_failures_total` spikes above normal baseline.
- 401/403 ratio increases materially across multiple clients.
- Auth provider health checks fail or show sustained latency/timeouts.
- API key validation errors increase during normal traffic volume.

## Immediate response (first 15 minutes)
1. Declare incident and freeze risky config/deploy changes.
2. Verify auth dependencies:
   - external auth provider status/latency,
   - key source freshness and cache refresh status,
   - database/redis dependencies used in auth paths.
3. Confirm blast radius:
   - all clients vs subset,
   - single environment vs both staging/production,
   - token/JWT path vs API-key path.

## Diagnostic checklist
- Validate provider/API reachability from service runtime.
- Check security audit events for key lifecycle regressions:
  - `KEY_STORE_ROTATION`
  - `API_KEY_CACHE_REFRESH`
  - `API_KEY_REVOCATION_EFFECTIVE`
- Confirm no recent `API_KEYS` / secret manager / DB key source drift.
- Check recent deployments and feature-flag/auth-config changes.

## Mitigation options
Apply the least-risk option first:
1. **Provider failover:** switch to secondary auth provider if configured.
2. **Scoped emergency API-key mode:** permit only pre-approved service keys/roles.
3. **Rate limiting/traffic shaping:** reduce auth-path overload from noisy clients.
4. **Rollback:** if incident correlates with release/config changes, execute [`rollback.md`](./rollback.md).

> Do not disable authentication globally. If emergency access is required, keep it scoped by key, role, source IP, and explicit expiry.

## Exit criteria
Close incident response only when all are true:
1. Auth success/error ratios return to baseline.
2. Provider and key store refresh are stable for one stabilization window.
3. No ongoing auth-related paging alerts.
4. Timeline captures root cause, commands run, and final control changes.

## Related runbooks
- [API key lifecycle](./api-key-lifecycle.md)
- [Readiness failures](./readiness-failures.md)
- [Rollback](./rollback.md)
