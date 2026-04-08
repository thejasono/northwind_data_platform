# Runbook: database outage and latency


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

**Owner:** Data platform on-call  
**Tier:** T1-required  
**Last reviewed:** 2026-03-10  
**Review cadence:** 30 days

## Trigger conditions
Use this runbook when:
- readiness checks fail with DB dependency errors,
- DB-related alerts page (availability, locks, replication, saturation), or
- API/database P95 latency breaches SLO for sustained windows.

## Immediate response (first 15 minutes)
1. Declare incident and freeze non-essential deploy/migration activity.
2. Confirm DB reachability and basic query success:
   ```bash
   psql "$DATABASE_URL" -c "SELECT 1;"
   ```
3. Check connection pool pressure and saturation indicators.
4. Determine scope: read-only impact vs read/write impact; single region vs multi-region.

## Diagnostic checklist
- Recent deploys, migrations, or index/DDL changes.
- Long-running queries, lock contention, deadlocks.
- Replica lag/failover state.
- Traffic spikes or retry storms from dependent services.

## Mitigation options
Use in risk order:
1. **Load shedding / throttling:** reduce non-critical writes and heavy jobs.
2. **Read-only mode:** preserve service availability for read paths.
3. **Query kill + isolation:** terminate runaway sessions causing lock/saturation pressure.
4. **Failover:** execute DB failover according to platform DBA procedure.
5. **Rollback:** if linked to release/migration change, use [`rollback.md`](./rollback.md).

## Verification
- `SELECT 1` and representative key queries succeed.
- Readiness/health checks stabilize for a full stabilization window.
- Latency and error-rate alerts return to baseline.
- No new lock/deadlock/replication paging events.

## Related runbooks
- [Readiness failures](./readiness-failures.md)
- [Rollback](./rollback.md)
- [RPO/RTO and restore targets](../rpo-rto-and-restore.md)
