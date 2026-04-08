# Runbook: readiness failures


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

**Owner:** SRE on-call  
**Tier:** T1-required  
**Last reviewed:** 2026-03-10  
**Review cadence:** 30 days

## Trigger conditions
Use this runbook when `/ready` returns non-2xx or dependency health alerts indicate service cannot safely receive traffic.

## `/ready` contract interpretation
- `/health` = process liveness only.
- `/ready` = dependency readiness gate.
- Startup/lifecycle `state` values:
  - `INIT`: process booted, startup checks not started.
  - `WARMING`: startup checks running; instance must not receive traffic.
  - `READY`: startup complete and dependency gate open.
  - `FAILED`: startup/readiness failure; requires remediation or rollback.
  - `SHUTTING_DOWN`: drain/termination in progress.
- `dependencies` is a dependency-keyed object (for example `database`, `migrations`, `audit_sink`) with per-dependency status:
  - `pending`: not yet confirmed
  - `ok`: healthy
  - `failed`: unhealthy, inspect optional `error` and `last_checked_at`
- `503` readiness responses include:
  - `Retry-After` header (bounded seconds) and `retry_after_seconds` body field for probe backoff.
  - `last_error` and `updated_at` for triage timeline.
  - `X-Request-ID` correlation for logs/traces.

## Immediate response
1. Confirm failing readiness condition and impacted environment(s).
2. Inspect readiness payload/details for failing dependency component(s).
3. Correlate with deploy/migration/config changes in the prior 60 minutes.
4. Reduce blast radius:
   - remove unhealthy instance(s) from traffic,
   - restart only targeted failing components,
   - avoid broad restarts until dependency fault domain is known.
5. If `state=WARMING` is prolonged beyond normal startup SLO:
   - validate migration progress and DB connectivity first,
   - verify startup logs for repeated dependency retries,
   - treat as release regression if warming exceeds rollback threshold.
6. If `state=FAILED`:
   - isolate failing dependency from `dependencies.*.error`,
   - decide fix-forward vs rollback using release timeline and blast radius.

## Liveness vs readiness
- `docker compose ps` or container-platform health can still show the API instance as healthy while `/ready` returns `503`.
- In this repository, container health uses `/health` liveness and only proves the process is up.
- `/ready` is the traffic-gating probe and proves required dependencies are healthy enough to receive traffic.
- Treat `api healthy + /ready 503` as "process alive, instance not ready." Do not route traffic to that instance.

## Readiness cache interpretation
- `/ready` uses an in-process cache controlled by `READINESS_CACHE_TTL_SECONDS`.
- Repeated readiness payloads with the same timestamp can be expected during the TTL window.
- Use the response headers to distinguish a fresh check from a cached result:
  - `X-Readiness-Cache: miss` = fresh readiness evaluation
  - `X-Readiness-Cache: hit` = cached readiness response
  - `X-Readiness-Checked-At` = time the cached result was generated
  - `X-Readiness-Expires-At` = time the cached result expires

## Local compose drill workflow
Use the wrapper when you want deterministic local artifacts and timings:

```bash
./scripts/ops/run_failure_drills.sh --env-file .env.local --compose-file docker-compose.yaml
```

The script captures:
- the exact commands it ran,
- `docker compose ps`,
- `docker compose logs --timestamps api db redis init`,
- `/ready` headers and bodies for each probe,
- a summary showing first observed unhealthy and recovery timestamps.

## Dependency triage order
1. Application process health and startup errors.
2. Database connectivity/latency.
3. Cache/queue dependencies.
4. External auth/provider dependencies.
5. Cluster/network and DNS path health.

## Mitigation options
- Dependency-specific remediation (restart/reconnect/failover).
- Temporary traffic shaping and timeout adjustments.
- Read-only or degraded mode for non-critical write paths.
- Rollback for release-correlated regressions: [Rollback](./rollback.md).
- Startup-mode rollback instruction:
  - If non-blocking startup mode was enabled for rollout/testing, switch startup mode flag back to blocking mode and redeploy.
  - Confirm post-rollback behavior: startup must remain in `WARMING` until dependencies are healthy and then transition to `READY`.

## Canonical observability naming
- Canonical readiness transition log event name: `readiness_state_transition`.
- Canonical lifecycle/startup log events: `startup_begin`, `startup_dependencies_ready`, `startup checks failed`, `shutdown_begin`, `shutdown_complete`.
- Canonical readiness/dependency metric names and labels:
  - `readiness_failures_total{component,error}`
  - `dependency_failures_total{component,operation}`
  - `app_lifecycle_events_total{stage,status}`
- Expected alert coverage for non-ready/startup failures:
  - `ApiReadinessFailuresHigh` (prolonged readiness failure volume)
  - `ApiDependencyFailuresHigh` (repeated dependency failure volume, especially database)

## Alert pipeline validation (when alerts are delayed or missing)
Use these checks for alerting path verification; this section complements the dedicated smoke-check runbook.

1. Run the canonical smoke check procedure first:
2. For local compose wiring verification (non-Kubernetes/local environment), run:
   - `docker compose -f docker-compose.prod.yaml ps alertmanager`
   - `curl -fsS http://localhost:9090/api/v1/alertmanagers`
   - `docker compose -f docker-compose.prod.yaml logs --tail=200 alertmanager`
   - `curl -fsS http://localhost:9093/api/v2/alerts`
   - `python scripts/ci/check_alertmanager_config.py`

## Exit criteria
- `/ready` remains healthy through stabilization window.
- Root failing dependency is mitigated and monitored.
- Related alerts normalize with no recurring page.
- Incident timeline includes failing component, commands run, and final remediation.
