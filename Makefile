BASH_PATH := $(strip $(shell command -v bash 2>/dev/null))
SH_PATH := $(strip $(shell command -v sh 2>/dev/null))

ifeq ($(BASH_PATH),)
ifeq ($(SH_PATH),)
$(error No POSIX shell found for make recipes. Install bash (Git Bash/WSL on Windows) or invoke make with SHELL=/path/to/sh)
endif
SHELL := $(SH_PATH)
else
SHELL := $(BASH_PATH)
endif

COMPOSE ?= docker compose --env-file $(ENV_FILE)
COMPOSE_BASE = $(COMPOSE) -f docker-compose.yaml
COMPOSE_TOOLS = $(COMPOSE) -f docker-compose.yaml -f docker-compose.tools.yaml
COMPOSE_TOOLS_DEV = $(COMPOSE) -f docker-compose.yaml -f docker-compose.tools.yaml -f docker-compose.tools.dev.yaml --profile dev
COMPOSE_FULL_LOCAL = $(COMPOSE) -f docker-compose.yaml -f docker-compose.tools.yaml -f docker-compose.tools.dev.yaml -f docker-compose.observability.yaml --profile dev
COMPOSE_TOOLS_SHARED = $(COMPOSE) -f docker-compose.yaml -f docker-compose.tools.yaml --profile shared
COMPOSE_TOOLING = $(COMPOSE_TOOLS_DEV)
POSTGRES_PASSWORD ?= local-dev-postgres-password
PROJECT_DATABASE_NAME ?= northwind
PROJECT_RAW_SCHEMA_PREFIX ?= raw
DATABASE_URL ?= postgresql://postgres:$(POSTGRES_PASSWORD)@db:5432/$(PROJECT_DATABASE_NAME)
COMPOSE_DATABASE_URL ?= postgresql://postgres:$(POSTGRES_PASSWORD)@db:5432/$(PROJECT_DATABASE_NAME)
RAW_SCHEMA ?= $(PROJECT_RAW_SCHEMA_PREFIX)
RUN_DATE ?=
DBT_RUN_SELECTION_MODE ?= single
DBT_RANGE_START_DATE ?=
DBT_RANGE_END_DATE ?=
VENV_DIR ?= .venv
VENV_PYTHON ?= $(VENV_DIR)/bin/python
VENV_PYTEST ?= $(VENV_DIR)/bin/pytest
PYTHON_FOR_VENV ?= python3
API_RUN = $(COMPOSE_BASE) run --rm -e DATABASE_URL=$(COMPOSE_DATABASE_URL) -e PROJECT_DATABASE_NAME=$(PROJECT_DATABASE_NAME)
TOOLING_API_RUN = $(COMPOSE_TOOLING) run --rm --no-deps -T -e DATABASE_URL=$(COMPOSE_DATABASE_URL) -e PROJECT_DATABASE_NAME=$(PROJECT_DATABASE_NAME) -e RAW_SCHEMA=$(RAW_SCHEMA) -e WATERMARK_OVERRIDE_START -e WATERMARK_OVERRIDE_TABLES -e ALLOW_FUTURE_WATERMARK_OVERRIDE
DBT_EXEC = $(COMPOSE_TOOLING) exec -e DATABASE_URL=$(COMPOSE_DATABASE_URL) -e PROJECT_DATABASE_NAME=$(PROJECT_DATABASE_NAME) -e DBT_TARGET_PATH=/tmp/app/dbt_target -e DBT_RUN_SELECTION_MODE=$(DBT_RUN_SELECTION_MODE) -e DBT_RANGE_START_DATE=$(DBT_RANGE_START_DATE) -e DBT_RANGE_END_DATE=$(DBT_RANGE_END_DATE) dbt scripts/dbt/dbt_stream.sh
DBT_RECOVERY_COMMAND = $(COMPOSE_TOOLING) up -d db dbt

define require_docker_compose
	@if ! command -v docker >/dev/null 2>&1; then \
		echo "[$(1)][error] docker is not installed or not on PATH. Start required services with: $(DBT_RECOVERY_COMMAND)" >&2; \
		exit 1; \
	fi
	@if ! docker compose version >/dev/null 2>&1; then \
		echo "[$(1)][error] docker compose is unavailable. Start required services with: $(DBT_RECOVERY_COMMAND)" >&2; \
		exit 1; \
	fi
endef

define require_dbt_exec_services
	@set -e; \
	SERVICES_RUNNING="$$($(COMPOSE_TOOLING) ps --services --status running)"; \
	for svc in db dbt; do \
		if ! printf '%s\n' "$$SERVICES_RUNNING" | grep -qx "$$svc"; then \
			echo "[$(1)][error] required service '$$svc' is not running. Start required services with: $(DBT_RECOVERY_COMMAND)" >&2; \
			exit 1; \
		fi; \
	done
endef

define require_dbt_selection_inputs
	@if [ "$(DBT_RUN_SELECTION_MODE)" = "range" ]; then \
		test -n "$(DBT_RANGE_START_DATE)" || { echo "[$(1)][error] DBT_RANGE_START_DATE is required when DBT_RUN_SELECTION_MODE=range" >&2; exit 2; }; \
		test -n "$(DBT_RANGE_END_DATE)" || { echo "[$(1)][error] DBT_RANGE_END_DATE is required when DBT_RUN_SELECTION_MODE=range" >&2; exit 2; }; \
		date -d "$(DBT_RANGE_START_DATE)" +%F >/dev/null 2>&1 || { echo "[$(1)][error] DBT_RANGE_START_DATE must be YYYY-MM-DD" >&2; exit 2; }; \
		date -d "$(DBT_RANGE_END_DATE)" +%F >/dev/null 2>&1 || { echo "[$(1)][error] DBT_RANGE_END_DATE must be YYYY-MM-DD" >&2; exit 2; }; \
	fi
endef

ENV_FILE ?= .env.local

.PHONY: preflight-local preflight-production venv-bootstrap ensure-local-venv up up-full-local up-full-production seed simulate-day nightly nightly-backfill nightly-backfill-reset nightly-verify test test-targeted-integration ordered-test-execution testing_plan_run_all testing_plan_run_all_production production-db-ready production-migrate production-seed production-ingest production-dbt-run production-dbt-smoke production-observability-state dbt-deps dbt-precheck-target dbt-precheck-raw dbt-run dbt-test dbt-build dbt-bootstrap dbt-check-binary tooling-validate print-shell lint deps-lock deps-lock-verify lock-generate lock-verify ci-gate ci-gates-all alert-pipeline-verify grafana-dashboard-smoke down clean reset firewall-apply firewall-rollback deploy-staging

PROD_ENV_FILE ?= .env.prod
PROD_COMPOSE = docker compose --env-file $(PROD_ENV_FILE) -f docker-compose.prod.yaml
PROD_RUN_DATE ?= $(shell date -u +%F)
PROD_RUN_ID ?= prod-core-$(PROD_RUN_DATE)-$(shell date -u +%s)

production-db-ready:
	ENV_FILE=$(PROD_ENV_FILE) $(MAKE) preflight-production
	$(PROD_COMPOSE) up -d --wait db api ingress prometheus alertmanager node_exporter postgres_exporter redis_exporter tempo otel-collector grafana

production-migrate:
	ENV_FILE=$(PROD_ENV_FILE) $(MAKE) preflight-production
	RUN_ID=$(PROD_RUN_ID) RUN_DATE=$(PROD_RUN_DATE) $(PROD_COMPOSE) run --rm --no-deps migrate

# Seed production-mode baseline data:
# - ensure compose services are up for db + seed execution
# - restore /app/northwind.sql when base public tables are missing
# - run migrations before/after restore as needed
# - run scripts.pipeline.seed_app with --force via production migrate image
production-seed:
	ENV_FILE=$(PROD_ENV_FILE) $(MAKE) preflight-production
	RUN_ID=$(PROD_RUN_ID) RUN_DATE=$(PROD_RUN_DATE) $(PROD_COMPOSE) up -d --wait db api
	RUN_ID=$(PROD_RUN_ID) RUN_DATE=$(PROD_RUN_DATE) $(PROD_COMPOSE) run --rm --no-deps migrate
	@set -e; \
	POSTGRES_USER="$${POSTGRES_USER:-postgres}"; \
	POSTGRES_DB="$${PROJECT_DATABASE_NAME:-$(PROJECT_DATABASE_NAME)}"; \
	APP_CUSTOMERS_RELATION="$$(RUN_ID=$(PROD_RUN_ID) RUN_DATE=$(PROD_RUN_DATE) $(PROD_COMPOSE) exec -T db psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB" -Atc "select coalesce(to_regclass('app.customers')::text, '')")"; \
	APP_CUSTOMERS_COUNT=0; \
	if [ -n "$$APP_CUSTOMERS_RELATION" ]; then \
		APP_CUSTOMERS_COUNT="$$(RUN_ID=$(PROD_RUN_ID) RUN_DATE=$(PROD_RUN_DATE) $(PROD_COMPOSE) exec -T db psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB" -Atc "select count(*) from app.customers")"; \
	fi; \
	if [ "$${APP_CUSTOMERS_COUNT:-0}" != "0" ]; then \
		echo "[production-seed] skipping seed because app.customers already contains $$APP_CUSTOMERS_COUNT rows"; \
		exit 0; \
	fi; \
	SOURCE_CUSTOMERS_RELATION="$$(RUN_ID=$(PROD_RUN_ID) RUN_DATE=$(PROD_RUN_DATE) $(PROD_COMPOSE) exec -T db psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB" -Atc "select coalesce(to_regclass('public.customers')::text, '')")"; \
	if [ -z "$$SOURCE_CUSTOMERS_RELATION" ]; then \
		echo "[production-seed] base Northwind source tables are missing; restoring /app/northwind.sql"; \
		RUN_ID=$(PROD_RUN_ID) RUN_DATE=$(PROD_RUN_DATE) $(PROD_COMPOSE) exec -T db psql -v ON_ERROR_STOP=1 --single-transaction -U "$$POSTGRES_USER" -d "$$POSTGRES_DB" -f /app/northwind.sql; \
		echo "[production-seed] reapplying migrations after northwind.sql restore"; \
		RUN_ID=$(PROD_RUN_ID) RUN_DATE=$(PROD_RUN_DATE) $(PROD_COMPOSE) run --rm --no-deps migrate; \
	fi; \
	echo "[production-seed] app schema is empty; running scripts.pipeline.seed_app --force"; \
	RUN_ID=$(PROD_RUN_ID) RUN_DATE=$(PROD_RUN_DATE) $(PROD_COMPOSE) run --rm --no-deps --entrypoint bash migrate -lc '/opt/venv/bin/python -m scripts.pipeline.seed_app --dsn "$$DATABASE_URL" --force'

production-ingest:
	ENV_FILE=$(PROD_ENV_FILE) $(MAKE) preflight-production
	RUN_ID=$(PROD_RUN_ID) RUN_DATE=$(PROD_RUN_DATE) $(PROD_COMPOSE) run --rm --no-deps ingest

production-dbt-run:
	ENV_FILE=$(PROD_ENV_FILE) $(MAKE) preflight-production
	$(call require_dbt_selection_inputs,production-dbt-run)
	RUN_ID=$(PROD_RUN_ID) RUN_DATE=$(PROD_RUN_DATE) DBT_RUN_SELECTION_MODE=$(DBT_RUN_SELECTION_MODE) DBT_RANGE_START_DATE=$(DBT_RANGE_START_DATE) DBT_RANGE_END_DATE=$(DBT_RANGE_END_DATE) $(PROD_COMPOSE) run --rm --no-deps dbt_run

production-dbt-smoke:
	ENV_FILE=$(PROD_ENV_FILE) $(MAKE) preflight-production
	$(call require_dbt_selection_inputs,production-dbt-smoke)
	RUN_ID=$(PROD_RUN_ID) RUN_DATE=$(PROD_RUN_DATE) DBT_RUN_SELECTION_MODE=$(DBT_RUN_SELECTION_MODE) DBT_RANGE_START_DATE=$(DBT_RANGE_START_DATE) DBT_RANGE_END_DATE=$(DBT_RANGE_END_DATE) $(PROD_COMPOSE) run --rm --no-deps dbt_smoke

production-observability-state:
	ENV_FILE=$(PROD_ENV_FILE) $(MAKE) preflight-production
	RUN_ID=$(PROD_RUN_ID) RUN_DATE=$(PROD_RUN_DATE) $(PROD_COMPOSE) run --rm --no-deps observability_state

preflight-local:
	@set -e; \
	[ -f "$(ENV_FILE)" ] || { echo "[preflight-local][error] missing $(ENV_FILE)" >&2; exit 1; }; \
	set -a; source "$(ENV_FILE)"; set +a; ./scripts/ops/preflight_env.sh --mode local

preflight-production:
	@set -e; \
	[ -f "$(ENV_FILE)" ] || { echo "[preflight-production][error] missing $(ENV_FILE)" >&2; exit 1; }; \
	set -a; source "$(ENV_FILE)"; set +a; ./scripts/ops/preflight_env.sh --mode production

venv-bootstrap:
	@set -euo pipefail; \
	command -v "$(PYTHON_FOR_VENV)" >/dev/null 2>&1 || { echo "[venv-bootstrap][error] missing python interpreter '$(PYTHON_FOR_VENV)'" >&2; exit 2; }; \
	if [ ! -x "$(VENV_PYTHON)" ]; then \
		echo "[venv-bootstrap] creating $(VENV_DIR) with $(PYTHON_FOR_VENV)"; \
		"$(PYTHON_FOR_VENV)" -m venv "$(VENV_DIR)"; \
	fi; \
	"$(VENV_PYTHON)" -m pip install --upgrade pip; \
	"$(VENV_PYTHON)" -m pip install -r requirements-dev.txt

ensure-local-venv:
	@if [ "$${CI:-}" = "true" ]; then \
		exit 0; \
	fi; \
	test -x "$(VENV_PYTHON)" || (echo "[local-venv][error] missing $(VENV_PYTHON); run 'make venv-bootstrap'" >&2; exit 2)

up: preflight-local
	$(COMPOSE_TOOLS_DEV) up -d init db api dbt pgadmin scheduler

up-full-local: preflight-local
	$(COMPOSE_FULL_LOCAL) up -d --build

up-full-production:
	ENV_FILE=$(PROD_ENV_FILE) $(MAKE) preflight-production
	RUN_ID=$(PROD_RUN_ID) RUN_DATE=$(PROD_RUN_DATE) $(PROD_COMPOSE) up -d db redis api ingress prometheus alertmanager node_exporter postgres_exporter redis_exporter tempo otel-collector grafana statsd

seed:
	$(COMPOSE) up -d db
	$(COMPOSE) exec -T db bash -lc "for i in {1..60}; do if psql -U postgres -d postgres -c \"select 1\" >/dev/null 2>&1; then exit 0; fi; sleep 1; done; echo \"Database not ready after timeout\" >&2; exit 1"
	$(COMPOSE) exec -T db psql -v ON_ERROR_STOP=1 --single-transaction -U postgres -d northwind -f /app/northwind.sql
	$(API_RUN) api alembic upgrade head
	$(API_RUN) api python -m scripts.pipeline.seed_app --dsn $(COMPOSE_DATABASE_URL) --force

simulate-day:
	@RUN_DATE="$${RUN_DATE:-$$(date +%F)}"; \
	$(API_RUN) api python -m scripts.pipeline.simulate_app_day --dsn $(COMPOSE_DATABASE_URL) --run-date $$RUN_DATE

# dbt version policy: keep dbt-core and dbt-postgres on the same major/minor family
# in requirements-dev.txt (currently 1.8.x), then regenerate requirements-dev.lock.
dbt-deps:
	@if [ -f dbt/packages.yml ]; then \
		$(DBT_EXEC) deps --project-dir . --profiles-dir .; \
	else \
		echo "No dbt packages.yml found; skipping dbt deps (project currently uses no external dbt packages)."; \
	fi

# --allow-rerun is required because a same-day SUCCESS can skip nightly and leave raw relations missing.
dbt-precheck-raw:
	$(call require_docker_compose,dbt-precheck-raw)
	$(TOOLING_API_RUN) -e DBT_PROFILES_DIR=/app api python -m scripts.pipeline.dbt_precheck_raw --dsn $(COMPOSE_DATABASE_URL)

dbt-run:
	$(call require_docker_compose,dbt-run)
	$(call require_dbt_selection_inputs,dbt-run)
	$(call require_dbt_exec_services,dbt-run)
	$(MAKE) dbt-precheck-raw
	$(DBT_EXEC) run --project-dir . --profiles-dir .

dbt-test:
	$(call require_docker_compose,dbt-test)
	$(call require_dbt_selection_inputs,dbt-test)
	$(call require_dbt_exec_services,dbt-test)
	$(MAKE) dbt-precheck-raw
	$(DBT_EXEC) test --project-dir . --profiles-dir .

dbt-build: dbt-precheck-raw
	$(DBT_EXEC) build --project-dir . --profiles-dir .

dbt-bootstrap:
	$(call require_docker_compose,dbt-bootstrap)
	$(call require_dbt_exec_services,dbt-bootstrap)
	@set -e; \
	RUN_DATE="$${RUN_DATE:-$$(date +%F)}"; \
	RUN_ID="bootstrap-$$RUN_DATE-$$(date +%s)"; \
	RAW_SCHEMA="$${RAW_SCHEMA:-$(RAW_SCHEMA)}"; \
	BOOTSTRAP_USE_TIMEOUT="$${BOOTSTRAP_USE_TIMEOUT:-false}"; \
	INGEST_TIMEOUT_SECS="$${INGEST_TIMEOUT_SECS:-$${BOOTSTRAP_INGEST_TIMEOUT_SECS:-900}}"; \
	INGEST_CMD="$(TOOLING_API_RUN) -e DBT_PROFILES_DIR=/app -e RAW_SCHEMA=$$RAW_SCHEMA api python -m scripts.pipeline.run_nightly --dsn $(COMPOSE_DATABASE_URL) --allow-rerun --run-id $$RUN_ID --run-date $$RUN_DATE --skip-dbt"; \
	INGEST_START="$$(date +%s)"; \
	echo "[dbt-bootstrap][stage=ingestion][checkpoint=before] timeout_secs=$$INGEST_TIMEOUT_SECS use_timeout=$$BOOTSTRAP_USE_TIMEOUT command='$$INGEST_CMD' run_id=$$RUN_ID run_date=$$RUN_DATE raw_schema=$$RAW_SCHEMA"; \
	echo "[dbt-bootstrap][stage=ingestion][checkpoint=timeout-mode] enabled=$$BOOTSTRAP_USE_TIMEOUT"; \
	if [ "$$BOOTSTRAP_USE_TIMEOUT" = "true" ]; then \
		if command -v timeout >/dev/null 2>&1; then \
			if timeout "$$INGEST_TIMEOUT_SECS" $$INGEST_CMD; then \
				:; \
			else \
				INGEST_EXIT="$$?"; \
				if [ "$$INGEST_EXIT" -eq 124 ]; then \
					echo "[dbt-bootstrap][stage=ingestion][error] timeout reached (effective_timeout_secs=$$INGEST_TIMEOUT_SECS) while running run_nightly --skip-dbt" >&2; \
					echo "[dbt-bootstrap][stage=ingestion][error] override examples: INGEST_TIMEOUT_SECS=1800 make dbt-bootstrap | BOOTSTRAP_INGEST_TIMEOUT_SECS=1800 make dbt-bootstrap" >&2; \
				fi; \
				exit "$$INGEST_EXIT"; \
			fi; \
		else \
			echo "[dbt-bootstrap][stage=ingestion][warning] timeout command not found; running without enforced timeout" >&2; \
			$$INGEST_CMD; \
		fi; \
	else \
		$$INGEST_CMD; \
	fi; \
	INGEST_ELAPSED="$$(( $$(date +%s) - $$INGEST_START ))"; \
	echo "[dbt-bootstrap][stage=ingestion][checkpoint=after] elapsed_secs=$$INGEST_ELAPSED run_id=$$RUN_ID run_date=$$RUN_DATE raw_schema=$$RAW_SCHEMA"; \
	DBT_START="$$(date +%s)"; \
	echo "[dbt-bootstrap][stage=dbt-run][checkpoint=before] command='$(DBT_EXEC) run --project-dir . --profiles-dir . --vars {\"run_id\":\"$$RUN_ID\",\"run_date\":\"$$RUN_DATE\",\"raw_schema\":\"$$RAW_SCHEMA\"}' run_id=$$RUN_ID run_date=$$RUN_DATE raw_schema=$$RAW_SCHEMA"; \
	$(DBT_EXEC) run --project-dir . --profiles-dir . --vars "{\"run_id\":\"$$RUN_ID\",\"run_date\":\"$$RUN_DATE\",\"raw_schema\":\"$$RAW_SCHEMA\"}"; \
	DBT_ELAPSED="$$(( $$(date +%s) - $$DBT_START ))"; \
	echo "[dbt-bootstrap][stage=dbt-run][checkpoint=after] elapsed_secs=$$DBT_ELAPSED run_id=$$RUN_ID run_date=$$RUN_DATE raw_schema=$$RAW_SCHEMA"

nightly-backfill:
	$(call require_docker_compose,nightly-backfill)
	$(call require_dbt_exec_services,nightly-backfill)
	@set -e; \
	START_DATE="$${START_DATE:?START_DATE is required (YYYY-MM-DD)}"; \
	END_DATE="$${END_DATE:-$$START_DATE}"; \
	WATERMARK_OVERRIDE_TABLES="$${WATERMARK_OVERRIDE_TABLES:-app.customers,app.products,app.orders,app.order_items,app.inventory_movements}"; \
	echo "[nightly-backfill] START_DATE=$$START_DATE END_DATE=$$END_DATE"; \
	if [ -n "$${WATERMARK_OVERRIDE_START:-}" ]; then \
		echo "[nightly-backfill] WATERMARK_OVERRIDE_START=$$WATERMARK_OVERRIDE_START"; \
		echo "[nightly-backfill] WATERMARK_OVERRIDE_TABLES=$$WATERMARK_OVERRIDE_TABLES"; \
	else \
		echo "[nightly-backfill] WATERMARK_OVERRIDE_START is unset; using natural watermark advancement"; \
	fi; \
	CURRENT_DATE="$$START_DATE"; \
	while [ "$$(date -d "$$CURRENT_DATE" +%F)" != "$$(date -d "$$END_DATE" +%F)" ] || [ "$$CURRENT_DATE" = "$$END_DATE" ]; do \
		RUN_ID="nightly-backfill-$$CURRENT_DATE-$$(date +%s)"; \
		echo "[nightly-backfill] running run_nightly for RUN_DATE=$$CURRENT_DATE RUN_ID=$$RUN_ID"; \
		if [ -n "$${WATERMARK_OVERRIDE_START:-}" ]; then \
			WATERMARK_OVERRIDE_START="$$WATERMARK_OVERRIDE_START" \
			WATERMARK_OVERRIDE_TABLES="$$WATERMARK_OVERRIDE_TABLES" \
			ALLOW_FUTURE_WATERMARK_OVERRIDE=false \
			$(TOOLING_API_RUN) -e DBT_PROFILES_DIR=/app -e RAW_SCHEMA=$${RAW_SCHEMA:-$(RAW_SCHEMA)} api python -m scripts.pipeline.run_nightly --dsn $(COMPOSE_DATABASE_URL) --allow-rerun --run-id $$RUN_ID --run-date $$CURRENT_DATE --skip-dbt; \
		else \
			$(TOOLING_API_RUN) -e DBT_PROFILES_DIR=/app -e RAW_SCHEMA=$${RAW_SCHEMA:-$(RAW_SCHEMA)} api python -m scripts.pipeline.run_nightly --dsn $(COMPOSE_DATABASE_URL) --allow-rerun --run-id $$RUN_ID --run-date $$CURRENT_DATE --skip-dbt; \
		fi; \
		if [ "$$CURRENT_DATE" = "$$END_DATE" ]; then \
			break; \
		fi; \
		CURRENT_DATE="$$(date -d "$$CURRENT_DATE +1 day" +%F)"; \
	done; \
	echo "[nightly-backfill] completed date range $$START_DATE..$$END_DATE"; \
	echo "[nightly-backfill] next step: run make dbt-run (or make dbt-test)"

nightly-backfill-reset:
	$(call require_docker_compose,nightly-backfill-reset)
	@set -e; \
	START_DATE="$${START_DATE:?START_DATE is required (YYYY-MM-DD)}"; \
	END_DATE="$${END_DATE:?END_DATE is required (YYYY-MM-DD)}"; \
	# RESET_PIPELINE_STATE=true rewinds raw.pipeline_state to the requested window start. \
	# Use it before a later nightly-backfill when you need replay to refill rows that were just deleted. \
	RESET_PIPELINE_STATE="$${RESET_PIPELINE_STATE:-false}"; \
	case "$$RESET_PIPELINE_STATE" in true|false) ;; *) echo "[nightly-backfill-reset][error] RESET_PIPELINE_STATE must be true or false" >&2; exit 1 ;; esac; \
	RESET_ARGS=""; \
	if [ "$$RESET_PIPELINE_STATE" = "true" ]; then \
		RESET_ARGS="--reset-pipeline-state"; \
	fi; \
	echo "[nightly-backfill-reset] START_DATE=$$START_DATE END_DATE=$$END_DATE RESET_PIPELINE_STATE=$$RESET_PIPELINE_STATE"; \
	$(TOOLING_API_RUN) -e DBT_PROFILES_DIR=/app -e RAW_SCHEMA=$${RAW_SCHEMA:-$(RAW_SCHEMA)} api python -m scripts.pipeline.run_backfill_reset \
		--dsn $(COMPOSE_DATABASE_URL) \
		--raw-schema $${RAW_SCHEMA:-$(RAW_SCHEMA)} \
		--start-date "$$START_DATE" \
		--end-date "$$END_DATE" \
		$$RESET_ARGS \
		$${RESET_WATERMARK_TO:+--reset-watermark-to "$$RESET_WATERMARK_TO"} \
		--confirm-reset

dbt-check-binary:
	$(COMPOSE_TOOLING) run --rm --no-deps dbt dbt --version

tooling-validate:
	$(COMPOSE_TOOLS_DEV) up --build -d
	$(COMPOSE_TOOLS_DEV) logs scheduler --tail=200
	$(COMPOSE_TOOLS_DEV) ps pgadmin
	$(COMPOSE_TOOLS_DEV) logs --tail=200 pgadmin
	curl -I http://127.0.0.1:5050/browser/
	curl -I http://localhost:5050/browser/

print-shell:
	@echo "make SHELL=$(SHELL)"
	@$(SHELL) -c 'printf "posix_check=%s\n" "ok"'


ci-gate:
	@test -n "$(GATE)" || (echo "GATE is required, e.g. make ci-gate GATE=gate_repo_hygiene" >&2; exit 2)
	python scripts/ci/gates.py $(GATE)

ci-gates-all:
	python scripts/ci/gates.py all

lock-generate:
	./scripts/ci/generate_requirements_lock.sh

lock-verify:
	./scripts/ci/verify_requirements_lock.sh

alert-pipeline-verify:
	@test -n "$(ALERTMANAGER_URL)" || (echo "ALERTMANAGER_URL is required" >&2; exit 2)
	@test -n "$(EXPECTED_RECEIVERS)" || (echo "EXPECTED_RECEIVERS is required" >&2; exit 2)
	./scripts/ops/verify_alert_pipeline.sh --alertmanager-url "$(ALERTMANAGER_URL)" --expected-receivers "$(EXPECTED_RECEIVERS)"

grafana-dashboard-smoke:
	@GRAFANA_URL="$${GRAFANA_URL:-http://localhost:3000}"; \
	PROMETHEUS_URL="$${PROMETHEUS_URL:-http://localhost:9090}"; \
	API_BASE_URL="$${API_BASE_URL:-http://localhost:8000}"; \
	API_KEY="$${API_KEY:-local-dev-api-key}"; \
	GRAFANA_ADMIN_USER="$${GRAFANA_ADMIN_USER:-admin}"; \
	GRAFANA_ADMIN_PASSWORD="$${GRAFANA_ADMIN_PASSWORD:-admin}"; \
	ARTIFACT_DIR="$${ARTIFACT_DIR:-testing-plan-artifacts/grafana-smoke-$$(date -u +%Y%m%dT%H%M%SZ)}"; \
	mkdir -p "$$ARTIFACT_DIR"; \
	python3 scripts/ops/verify_trace_pipeline_smoke.py \
		--prometheus-url "$$PROMETHEUS_URL" \
		--api-base-url "$$API_BASE_URL" \
		--api-key "$$API_KEY" \
		--artifact-dir "$$ARTIFACT_DIR/trace-smoke" \
		--service-name northwind-data-platform-api \
		--route /api/v1/protected/ping; \
	env GRAFANA_ADMIN_USER="$$GRAFANA_ADMIN_USER" GRAFANA_ADMIN_PASSWORD="$$GRAFANA_ADMIN_PASSWORD" \
		python3 scripts/ops/verify_grafana_dashboards_smoke.py \
			--grafana-url "$$GRAFANA_URL" \
			--artifact-dir "$$ARTIFACT_DIR/grafana-smoke" \
			--service-name northwind-data-platform-api

firewall-apply:
	./scripts/security/apply_firewall_policy.sh apply

nightly-verify:
	@test -n "$(RUN_DATE)" || (echo "RUN_DATE is required (YYYY-MM-DD)" >&2; exit 2)
	@test -n "$(DATABASE_URL)" || (echo "DATABASE_URL is required" >&2; exit 2)
	python scripts/etl/verify_nightly_run.py --dsn "$(DATABASE_URL)" --run-date "$(RUN_DATE)"

nightly:
	$(API_RUN) -e DBT_PROFILES_DIR=/app api python -m scripts.pipeline.run_nightly --dsn $(COMPOSE_DATABASE_URL) --skip-dbt

test: seed
	$(API_RUN) api pytest
	$(DBT_EXEC) test --project-dir . --profiles-dir .

test-targeted-integration: ensure-local-venv
	@set -euo pipefail; \
	HOST_DATABASE_URL="postgresql://postgres:$(POSTGRES_PASSWORD)@127.0.0.1:55432/$(PROJECT_DATABASE_NAME)"; \
	if [ -x "$(CURDIR)/$(VENV_PYTHON)" ]; then \
		VENV_PY="$(CURDIR)/$(VENV_PYTHON)"; \
		export PATH="$(CURDIR)/$(VENV_DIR)/bin:$$PATH"; \
	elif [ "$${CI:-}" = "true" ]; then \
		VENV_PY="$$(command -v python)"; \
		[ -n "$$VENV_PY" ] || { echo "[test-targeted-integration][error] python is not available on PATH in CI" >&2; exit 2; }; \
	else \
		echo "[local-venv][error] missing $(VENV_PYTHON); run 'make venv-bootstrap'" >&2; \
		exit 2; \
	fi; \
	export TEST_DATABASE_URL="$$HOST_DATABASE_URL"; \
	export DATABASE_URL="$$HOST_DATABASE_URL"; \
	export RATE_LIMIT_REDIS_DSN="redis://127.0.0.1:6379/0"; \
	run_pytest() { \
		"$$VENV_PY" -m pytest "$$@"; \
	}; \
	$(COMPOSE_BASE) up -d --wait db redis; \
	DATABASE_URL="$(COMPOSE_DATABASE_URL)" $(MAKE) seed; \
	run_pytest -q tests/api/test_orders_api_integration.py tests/security/test_idempotency_write_families.py tests/db/test_orders_repository_integration.py; \
	run_pytest -q tests/api/test_analytics_warehouse_integration.py tests/api/test_analytics_pagination.py; \
	run_pytest -q schema/tests tests/runtime/test_nightly_pipeline_runtime_integration.py tests/runtime/test_run_nightly_watermarks.py; \
	run_pytest -q tests/runtime/test_shutdown_and_logging.py tests/ops/test_observability_integration.py tests/network/test_rate_limit_backend.py

ordered-test-execution: ensure-local-venv
	./scripts/ops/run_ordered_tests.sh

# Authoritative one-shot local testing-plan workflow; use TESTING_PLAN_ARGS only for advanced/resume overrides.
# Includes canonical range-preconditioning and range dbt verification stages:
# dbt-range-local-prep -> dbt-range-local.
testing_plan_run_all: ensure-local-venv
	./scripts/ops/run_testing_plan_all.sh $(TESTING_PLAN_ARGS)

# Authoritative one-shot production validation workflow; use TESTING_PLAN_PRODUCTION_ARGS only for advanced overrides.
# Includes canonical production range-preconditioning and range dbt verification stages:
# dbt-range-prod-prep -> dbt-range-run -> dbt-range-smoke.
testing_plan_run_all_production:
	./scripts/ops/run_testing_plan_production.sh $(TESTING_PLAN_PRODUCTION_ARGS)

lint:
	ruff check

typecheck:
	mypy


deps-lock:
	./scripts/ci/generate_requirements_lock.sh

deps-lock-verify:
	./scripts/ci/verify_requirements_lock.sh

down:
	$(COMPOSE_BASE) down -v
	./scripts/security/apply_firewall_policy.sh rollback

firewall-rollback:
	./scripts/security/apply_firewall_policy.sh rollback

clean reset:
	$(COMPOSE_BASE) down -v
	@if [ -n "$(CLEAN_DBT)" ]; then rm -rf dbt/target dbt/logs; fi


deploy-staging:
	./scripts/deploy/deploy_staging.sh
