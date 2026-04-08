# SMB incident quick-response runbook

## Scope
Exact command-path for restart triage, deployment rollback, and DB restore.

## Decision tree
1. **API down**
   - Check process/container health.
   - Restart service once and verify `/ready`.
   - If still down, rollback deployment.
2. **Auth failures spike**
   - Verify API key source and recent key rotations.
   - Revoke compromised key if needed and validate scoped replacement.
3. **DB unavailable**
   - Verify DB connectivity and recent migrations.
   - If corruption/data-loss suspected, run restore flow.
4. **High 5xx**
   - Correlate release, dependency, or downstream failure.
   - Rollback if regression introduced in current deployment.

## Commands
### Service restart triage
```bash
docker compose -f docker-compose.prod.yaml ps
docker compose -f docker-compose.prod.yaml logs --tail=200 api
docker compose -f docker-compose.prod.yaml restart api
curl -fsS https://<api-host>/ready
```

### Deployment rollback
```bash
git fetch --tags
git checkout <previous-release-tag>
docker compose -f docker-compose.prod.yaml pull
docker compose -f docker-compose.prod.yaml up -d --force-recreate api
```

### DB restore (isolated target first)
```bash
export DR_SOURCE_DSN='postgresql://postgres:***@db:5432/northwind'
export DR_TARGET_ADMIN_DSN='postgresql://postgres:***@db:5432/postgres'
bash scripts/dr/run_restore_drill.sh
```

## Stop/escalation criteria
Escalate immediately when any condition holds:
- API remains unavailable 15 minutes after restart + rollback.
- Auth failures remain >3x baseline for 15 minutes.
- Restore drill fails integrity or RPO/RTO threshold.
- Sustained 5xx > 1% for 10 minutes after mitigation.

## Post-incident template
- Incident ID:
- Start/end UTC:
- Trigger/detection:
- Impact summary:
- Mitigation actions + exact commands:
- Recovery validation evidence:
- Follow-up owners and due dates:

## Tabletop requirement
- Run tabletop every quarter using this runbook.
- Record date, facilitator, participants, outcomes, and follow-ups in the SMB go-live evidence bundle.
