# Operations Runbooks Index

**Owner:** Platform Operations  
**Tier:** T1-required  
**Last reviewed:** 2026-03-13  
**Review cadence:** 30 days

## Active runbooks
- [API key lifecycle](./api-key-lifecycle.md)
- [Authentication outage](./auth-outage.md)
- [Database outage and latency](./db-outage-latency.md)
- [Idempotency anomaly spikes](./idempotency-anomaly-spikes.md)
- [Readiness failures](./readiness-failures.md)
- [Rollback](./rollback.md)
- [SMB incident quick-response](../smb_incident_quick_response.md)

## Capacity budget response thresholds
- Response thresholds for API latency/error/readiness saturation classes are tracked via Prometheus alerts and operator runbook actions.

## Redis backend degradation fallback alerts
- Fallback actions and alert-handling guidance for Redis rate-limit backend degradation incidents.
