# Northwind Data Platform
An end-to-end platform for data modeling, governed API delivery, observability, and operational reliability using production engineering practices.

## Portfolio Snapshot
- Production architecture: transactional API (`app` schema), incremental ELT (`raw` schema), and dbt analytics (`analytics` schema).
- Reliability-first write paths with idempotency controls, optimistic concurrency, audit trails, and contract-driven tests.
- Dual runtime topology (`.env.local` and `.env.prod`) with explicit environment boundaries and production mode ingress/security posture.
- Full operational discipline: runbooks, testing plans, CI quality gates, observability stack (Prometheus, OTEL, Alertmanager), and incident-oriented docs.

<p align="center">
  <img src="docs/assets/architecture/platform_system_map.png" alt="Northwind Data Platform system map" />
</p>

## Quick start: local Python environment
If you want to create the local virtual environment in one step, run:

```bash
make venv-bootstrap
```

This creates `.venv` and installs the project packages/dependencies automatically.

## 1) What is it
This system is a Docker-hosted data platform that loads and evolves Northwind business data for analytics and API use:
- Loads the Northwind SQL dataset into Postgres as the system-of-record source.
- Generates application/business tables from that Northwind data and maintains control tables that store pipeline run metadata (last successful run, batch boundaries, and per-table watermark values).
- Runs a daily data generator that simulates new/changed operational records (inserts/updates) so the source dataset changes over time instead of staying static.
- Uses the saved watermark positions to select only records newer than the last processed point (delta capture), then advances watermarks after a successful run.
- Builds dbt models from those captured deltas and curated base tables so analytical models stay incrementally current.
- Exposes both modeled data and selected database-backed endpoints through a FastAPI service.
- Separates authenticated business analytics APIs (`/api/v1/analytics/*`) from observability metrics (Prometheus exporters, OTLP `/v1/metrics`, counters/histograms) and operational probes (`/health`, `/ready`).

Example (nightly incremental flow):
- Nightly run at `2026-03-14 00:00` processes `orders` up to watermark `order_updated_at=2026-03-14T00:00:00Z`.
- Next night, generator inserts 120 new orders and updates 15 existing orders with `order_updated_at > 2026-03-14T00:00:00Z`.
- Pipeline reads control-table state, selects only rows matching the delta predicate, and writes the new high watermark after success.
- dbt incremental models rebuild affected slices from that delta, and the API surfaces refreshed data without reprocessing unchanged historical rows.

### System modes (local vs production)
This platform has two main operating modes:

1. **Local mode** (`.env.local`)
   - Uses the local compose stack centered on `docker-compose.yaml` plus dev/tooling overlays.
   - Runtime services: `db`, `redis`, `init`, `api`.
   - Local tooling: `dbt`, `scheduler`, and dev-only `pgAdmin` (`--profile dev`).
   - Local observability: Prometheus/exporters/activity generator from `docker-compose.observability.yaml`.

   Run full local mode:
   ```bash
   make up-full-local
   ```

   Run full local validation (optional):
   ```bash
   make testing_plan_run_all
   ```

2. **Production mode** (`.env.prod`)
   - Uses `docker-compose.prod.yaml` and production ingress/TLS path.
   - Runtime services: `db`, `redis`, `api`, `ingress`.
   - Production jobs: `migrate`, `ingest`, `dbt_run`, `dbt_smoke`, `observability_state`.
   - Production observability services: `prometheus`, `alertmanager`, `node_exporter`, `postgres_exporter`, `redis_exporter`.

   Run full production mode:
   ```bash
   make up-full-production
   ```

   Run full production validation (optional):
   ```bash
   make testing_plan_run_all_production
   ```

### Network access and subnet policy
- The API is published on host port `8000`; clients on the same LAN/subnet can connect using `http://<host-lan-ip>:8000` when routing and host firewall policy allow it.
- Access is controlled at the Linux host firewall layer using `scripts/security/apply_firewall_policy.sh` (managed `iptables`/`ufw` rules).
- In `api-only` firewall scope, allowed client networks are defined by `API_ALLOWED_CIDRS`; non-allowed sources are denied by default (default-deny ingress posture).
- Ingress allow/deny behavior should be verified with `scripts/network/verify_api_ingress_policy.sh`.
- `API_ALLOWED_CIDRS` values are CIDR subnets (for example `10.230.56.0/24`), not arbitrary source IPs. Every allowed/disallowed source passed to the verify script must already be assigned to a local interface on the machine running the script.
- By default, the verify script resolves `API_LAN_HOST`, `API_PROTECTED_PATH`, `API_INGRESS_TEST_KEY`/`API_KEY`, and source IP bindings from environment variables first and falls back to local-interface auto-detection when policy allows it.
- Auto-fallback to single-source mode happens only when no disallowed local interface address exists and `API_REQUIRE_DISALLOWED_SOURCE=false`. `--single-source` still forces allowed-only verification.

Canonical operator workflow: import ingress environment variables once, apply the firewall policy, then verify API ingress behavior from the same shell.
```bash
set -a
source .env.local
set +a

scripts/security/apply_firewall_policy.sh print
sudo -E FIREWALL_SCOPE=api-only scripts/security/apply_firewall_policy.sh apply
scripts/network/verify_api_ingress_policy.sh
```

Use that import sequence as the standalone setup path. If you have not already sourced `.env.local`, do that first before running the verification examples below. The verification commands assume the current shell already imported the required ingress environment variables earlier in the workflow; the examples therefore omit repeated `export API_*` lines.

Required environment variables before running `scripts/network/verify_api_ingress_policy.sh`:
- Required by default: `API_ALLOWED_CIDRS`, `API_LAN_HOST`
- Required for protected-route verification: `API_PROTECTED_PATH`, plus `API_INGRESS_TEST_KEY` or `API_KEY`
- Optional for allowed-only fallback when no disallowed local interface IP exists: `API_REQUIRE_DISALLOWED_SOURCE=false`

Quick ingress verification:
```bash
scripts/network/verify_api_ingress_policy.sh
```

Pass means allowed clients can reach the API routes and blocked clients are denied by policy.
If it fails, check:
- API is running and listening on port `8000`
- your `API_ALLOWED_CIDRS` is correct for the client subnet
- firewall policy has been applied in `api-only` mode

For full topology-specific troubleshooting and advanced flags, use:
- [`docs/testing_plan.md`](docs/testing_plan.md)
- [`docs/production_testing_plan.md`](docs/production_testing_plan.md)

### Documentation entrypoints
- **Docs index:** [`docs/index.md`](docs/index.md)
- **Operations runbooks:** [`docs/domains/operations/runbooks/index.md`](docs/domains/operations/runbooks/index.md)
- **Operations domain:** [`docs/domains/operations/`](docs/domains/operations/)
- **API domain:** [`docs/domains/api/`](docs/domains/api/)

## 2) How to install/setup
### Prerequisites
- Docker + Docker Compose v2
- GNU Make
- POSIX shell (`bash` recommended; Windows users should use WSL/Git Bash)

### GitHub Actions are disabled by default
After cloning this repository, workflows may be disabled in your fork/repo until you enable them manually.

To enable GitHub Actions:
1. Go to `Settings` -> `Actions` in your GitHub repository.
2. Set Actions permissions to `Allow all actions and reusable workflows`.
3. Re-enable any disabled workflows.

**Warning:** Enabling Actions resumes automatic workflow runs (for example on push, pull request, and scheduled jobs), which can trigger system update/validation automation.

### Python virtual environment bootstrap (required for local host-side commands)
Local host-side workflows in this repository are standardized on a repo-local `.venv`.
Run this once after cloning (and rerun any time dependencies change):

```bash
make venv-bootstrap
```

This creates `.venv` with `python3` (or your `PYTHON_FOR_VENV` override) and installs pinned dev dependencies from `requirements-dev.txt`.

### Environment setup
Use `.env.local` for local/dev workflows and `.env.prod` for production workflows.
```bash
cp .env.example .env.local
cp .env.prod.example .env.prod
```

**Note:** Both example files now include a **"TOP 3 THINGS TO CONFIGURE"** section at the top to help you quickly set up secrets, networking, and URLs.

Production observability defaults:
- `METRICS_EXPORTER=otlp`
- `OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318`
- `OTEL_EXPORTER_OTLP_METRICS_ENDPOINT=http://otel-collector:4318/v1/metrics`
- `GRAFANA_BASE_URL=http://127.0.0.1:3000`
- `GRAFANA_ADMIN_USER=<required>`
- `GRAFANA_ADMIN_PASSWORD=<required>`

Troubleshooting:
- Empty `METRICS_EXPORTER` values in production compose are unsupported; leave it unset to use the OTLP default or set a valid explicit exporter value.

### Local observability alert routing variables
When running local observability (`docker-compose.observability.yaml`), Alertmanager expands variables from environment values at container start.

Required for Slack delivery:
- `ALERTMANAGER_SLACK_WEBHOOK_URL`

Optional:
- `ALERTMANAGER_SLACK_CHANNEL` (defaults to `#local-alerts` in local mode)
- `ALERTMANAGER_RUNBOOK_URL` (defaults to `http://localhost:8000/docs` in local mode)

If `ALERTMANAGER_SLACK_WEBHOOK_URL` is not set locally, the stack still starts using a local-safe fallback URL, but Slack notifications will not be delivered.

### Operating modes (dev vs production)
- **Dev/local mode**
  - Uses `.env.local`.
  - Compose stack is `docker-compose.yaml` + tooling/dev + observability overlays.
  - Includes development-only tooling such as `pgAdmin`.
  - Full platform startup: `make up-full-local`.
  - Full validation (optional): `make testing_plan_run_all`.
- **Production mode**
  - Uses `.env.prod`.
  - Compose stack is `docker-compose.prod.yaml` with production ingress/TLS and production one-shot jobs (`migrate`, `ingest`, `dbt_run`, `dbt_smoke`, observability checks).
  - Excludes dev-only surfaces from the production flow.
  - Full platform startup: `make up-full-production`.
  - Full validation (optional): `make testing_plan_run_all_production`.

### Run full validation flows (optional)
```bash
make testing_plan_run_all
make testing_plan_run_all_production
```

`make testing_plan_run_all` and `make ordered-test-execution` fail fast when `.venv` is missing; use `make venv-bootstrap` to initialize local Python tooling.

### Quick API check (after either mode starts API)
Same host (local-only diagnostics):
```bash
curl -i http://localhost:8000/health
curl -i http://localhost:8000/ready
```

Protected endpoint check:
```bash
API_KEY=${API_KEY:-local-dev-api-key}
curl -i -H "X-API-Key: ${API_KEY}" http://localhost:8000/api/v1/protected/ping
```

From another device on the same subnet:
```bash
HOST_IP=<api-host-lan-ip>
curl -i "http://${HOST_IP}:${API_HOST_PORT:-8000}/health"
curl -i "http://${HOST_IP}:${API_HOST_PORT:-8000}/ready"
```

**Important:** Remote devices must not use `localhost`; use the API host's LAN IP or DNS name.

### Troubleshooting checklist (cross-device access)
- Confirm API is published on the host (`0.0.0.0:8000->8000/tcp` in `docker compose --env-file .env.local -f docker-compose.yaml ps` output).
- Confirm API bind host is `0.0.0.0` (`API_BIND_HOST` is not `127.0.0.1`).
- Confirm firewall/CIDR policy allows the client subnet (`API_ALLOWED_CIDRS` when `api-only` policy is active).
- **Production Mode (HTTPS):** See [External Device (LAN) Access — Production Mode](docs/domains/operations/external_device_access_production.md) for TLS/mTLS and SAN certificate requirements.

## 3) Quick-Links
- **Public hosted environment:** Not currently published.
- **Local API (host-local only):** http://localhost:8000
- **LAN/subnet clients:** http://<host-lan-ip>:8000
- **Example LAN readiness URL:** http://192.168.1.42:8000/ready
- **Local health endpoints (host-local only):**
  - http://localhost:8000/health
  - http://localhost:8000/ready

**Important:** Remote devices must not use `localhost`; use the API host's LAN IP or DNS name.

If you deploy your own hosted instance, replace this section with your deployment URL(s).

## 4) Examples/Screenshots
### Example API checks
Host-local only:
```bash
curl -i http://localhost:8000/health
curl -i http://localhost:8000/ready
```

From another device on the same subnet:
```bash
HOST_IP=<api-host-lan-ip>
curl -i "http://${HOST_IP}:${API_HOST_PORT:-8000}/health"
curl -i "http://${HOST_IP}:${API_HOST_PORT:-8000}/ready"
```

Host-local only:
```bash
API_KEY=${API_KEY:-local-dev-api-key}
curl -i -H "X-API-Key: ${API_KEY}" http://localhost:8000/api/v1/protected/ping
```

**Important:** Remote devices must not use `localhost`; use the API host's LAN IP or DNS name.



## 5) Docs and detailed system guidance
Use `docs/` for detailed testing procedures, runbooks, and deeper explanation of system behavior
- Start at [`docs/index.md`](docs/index.md) for domain navigation.
- Use [`docs/testing_plan.md`](docs/testing_plan.md) for staged local/dev-stack validation on `.env.local` with `preflight-local` and `docker-compose.yaml`.
- Use [`docs/production_testing_plan.md`](docs/production_testing_plan.md) for production/staging validation boundaries and deployment-oriented checks.
- Use operations runbooks (`docs/domains/operations/runbooks/*.md`) for incident procedures and response playbooks.

## 6) Repository structure (main folders)
- `.github/`: CI workflows and repository automation.
- `alertmanager/`: Alertmanager configuration for alert routing/notification behavior.
- `app/`: FastAPI application code (routes, services, data access, runtime config).
- `dbt/`: dbt project models, tests, and transformations.
- `docker/`: container and local environment assets (entrypoints/helpers/config fragments).
- `docs/`: authoritative project documentation (operations, API, governance, testing guides).
- `migrations/`: database schema migration assets.
- `prometheus/`: Prometheus scrape/rule configuration.
- `schema/`: data-generation and schema support scripts (including daily activity generation).
- `scripts/`: operational/CI/security/pipeline scripts.
- `secrets/`: local/dev secret material and templates (handle as sensitive).
- `tests/`: automated test suites and test fixtures.
