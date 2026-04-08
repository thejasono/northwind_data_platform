# Firewall lifecycle: apply, rollback, and verification

This project manages host firewall state using `scripts/security/apply_firewall_policy.sh`.

## Actions

- `print`: dry-run mode; prints commands without changing host firewall state.
- `apply`: explicit enforcement mode; reconciles only script-managed UFW + `DOCKER-USER` rules (non-destructive to unrelated host rules).
- `rollback`: remove only script-managed firewall rules; unrelated host firewall policy is left unchanged.

State is persisted under `scripts/security/.state/firewall_policy.state` (or `NORTHWIND_FW_STATE_DIR`).

## Verification checklist

1. Preview then apply policy:
   ```bash
   scripts/security/apply_firewall_policy.sh print
   API_ALLOWED_CIDRS=<cidr-list> scripts/security/apply_firewall_policy.sh apply
   ufw status verbose
   iptables -S DOCKER-USER
   ```
   Use `API_ALLOWED_CIDRS` for current `api-only` scope. `PGADMIN_EDGE_ALLOWED_CIDRS` is only applicable when `FIREWALL_SCOPE=full` and pgAdmin edge ingress is enabled.
2. Tear down stack and rollback:
   ```bash
   make down
   # equivalent:
   # docker compose down -v
   # scripts/security/apply_firewall_policy.sh rollback
   ```
3. Confirm managed rules were removed:
   ```bash
   ufw status verbose
   iptables -S DOCKER-USER
   ```
4. Confirm rollback idempotency with state checks:
   ```bash
   scripts/security/apply_firewall_policy.sh rollback
   ufw status verbose
   iptables -S DOCKER-USER | grep -- "northwind-fw" || true
   ```
5. Verify API ingress behavior with the workflow that matches topology:
   - This step assumes the current shell already imported the ingress variables earlier in the workflow. Example import sequence:
     ```bash
     set -a
     source .env.local
     set +a
     ```
     If you have not already sourced `.env.local`, use that earlier setup path first. The verification commands below rely on the existing shell environment and therefore omit repeated `export API_*` lines.
   - Required environment variables before running `scripts/network/verify_api_ingress_policy.sh`:
     - Required by default: `API_ALLOWED_CIDRS`, `API_LAN_HOST`
     - Required for protected-route verification: `API_PROTECTED_PATH`, plus `API_INGRESS_TEST_KEY` or `API_KEY`
     - Optional for allowed-only fallback when no disallowed local interface IP exists: `API_REQUIRE_DISALLOWED_SOURCE=false`
   - Topology detection is automatic:
     - `same-host` when `API_LAN_HOST` is assigned to a local interface on the machine running the script
     - `remote-target` when `API_LAN_HOST` is not assigned locally
     - The same command can therefore behave differently depending on which machine runs it
   - Source-binding constraints:
     - Any explicit `--allowed-source` or `--disallowed-source` must already be assigned to a local interface on the machine running the script
     - Allowed sources must be inside `API_ALLOWED_CIDRS`
     - Disallowed sources must be outside `API_ALLOWED_CIDRS`
   - Operational clarification for `remote-target`: authoritative remote-target verification depends on a genuinely separate routed path. A disallowed local IP on the same host is not equivalent to an external blocked client path.
   - This verifier checks local listener presence plus allowed/disallowed API ingress behavior for the tested routes. It does not prove full application correctness beyond those route-level ingress assertions.
   - Same-host example:
     ```bash
     scripts/network/verify_api_ingress_policy.sh
     ```
     Expected: `Topology mode: same-host`, local listener plus allowed-route checks run, and disallowed binding is skipped by default because a different local source IP is not authoritative blocked-client evidence for a Docker-published target.
   - Remote-target example:
     ```bash
     scripts/network/verify_api_ingress_policy.sh
     ```
     Expected: `Topology mode: remote-target`, allowed requests succeed, and disallowed requests must return `403` or a blocked/no-response result.
   - Forced same-host diagnostic example:
     ```bash
     scripts/network/verify_api_ingress_policy.sh \
       --host 10.230.56.12 \
       --allowed-source <local-interface-ip-inside-10.230.56.0/24> \
       --disallowed-source <local-interface-ip-outside-10.230.56.0/24> \
       --force-local-disallowed-check \
       --api-protected-path /api/v1/protected/ping \
       --api-key <valid-api-key>
     ```
     Expected: the script warns that same-host disallowed probes are diagnostic only and non-authoritative. Treat `HTTP 200` from this forced disallowed probe as an inconclusive topology artifact, not as normal firewall-policy failure evidence.
   - Pass criteria:
     - Same-host mode: local listener detected; allowed source returns `2xx/3xx` for `/health`; protected-path checks succeed when configured; skipped disallowed checks do not count as failures
     - Remote-target mode: allowed source returns `2xx/3xx`; disallowed source is blocked or returns `403`
     - Diagnostic same-host mode: an `HTTP 200` warning is not authoritative firewall-policy failure evidence
     - Repeated runs after firewall re-apply should remain deterministic
   - Common failure interpretations:
     - `could not auto-select allowed source`: no local interface IP matched `API_ALLOWED_CIDRS`
     - `could not auto-select disallowed source`: no extra local interface IP exists outside `API_ALLOWED_CIDRS`; use `API_REQUIRE_DISALLOWED_SOURCE=false` or `--single-source`
     - `no local listener detected on tcp/8000`: API is not listening on the expected host port
     - allowed probe not returning `2xx/3xx`: API unhealthy, misrouted, or protected-path/API-key mismatch

## Edge cases

- Reboot without rollback: policy remains in place; run rollback after host is back.
- Missing host dependencies (`python3`/`python`, `ufw`, `iptables`, `ss`): `apply`/`rollback` exit non-zero; `print` emits explicit warnings when UFW/iptables cleanup preview is incomplete.
- Partial apply/rollback failure: run `rollback` until clean, then rerun `apply`.
- No managed state/rules: rollback exits `0` without changing unrelated host policy.

## SMB production standard
- `FIREWALL_SCOPE=api-only` is the default production posture.
- Use only `scripts/security/apply_firewall_policy.sh` for apply and rollback operations.
- After each apply, run `scripts/network/verify_api_ingress_policy.sh` and archive output in release evidence.
