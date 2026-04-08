from __future__ import annotations

from pathlib import Path


MAKEFILE = Path("Makefile").read_text(encoding="utf-8")
PROD_COMPOSE = Path("docker-compose.prod.yaml").read_text(encoding="utf-8")
PROD_WRAPPER = Path("scripts/ops/run_testing_plan_production.sh").read_text(encoding="utf-8")
PREFLIGHT = Path("scripts/ops/preflight_env.sh").read_text(encoding="utf-8")
PROMETHEUS = Path("prometheus.yml").read_text(encoding="utf-8")
OBS_SCRIPT = Path("scripts/ops/verify_production_observability.py").read_text(encoding="utf-8")
PROD_DOC = Path("docs/production_testing_plan.md").read_text(encoding="utf-8")
PROD_ENV = Path(".env.prod").read_text(encoding="utf-8")


def test_makefile_production_targets_share_env_file_contract() -> None:
    assert "PROD_ENV_FILE ?= .env.prod" in MAKEFILE
    assert "PROD_COMPOSE = docker compose --env-file $(PROD_ENV_FILE) -f docker-compose.prod.yaml" in MAKEFILE
    assert 'ENV_FILE=$(PROD_ENV_FILE) $(MAKE) preflight-production' in MAKEFILE
    assert "up -d db redis api ingress prometheus alertmanager node_exporter postgres_exporter redis_exporter tempo otel-collector grafana statsd" in MAKEFILE
    assert "DBT_RUN_SELECTION_MODE=$(DBT_RUN_SELECTION_MODE)" in MAKEFILE
    assert "DBT_RANGE_START_DATE=$(DBT_RANGE_START_DATE)" in MAKEFILE
    assert "DBT_RANGE_END_DATE=$(DBT_RANGE_END_DATE)" in MAKEFILE


def test_production_wrapper_forwards_env_file_to_preflight_and_alert_artifacts() -> None:
    assert 'run make preflight-production ENV_FILE="$ENV_FILE"' in PROD_WRAPPER
    assert '--artifact-dir "$ARTIFACT_DIR/alertmanager"' in PROD_WRAPPER
    assert '--artifact-dir "$ARTIFACT_DIR/alertmanager-trace"' in PROD_WRAPPER
    assert "execute_stage trace-observability-smoke run_trace_observability_smoke_stage" in PROD_WRAPPER
    assert "execute_stage grafana-observability-smoke run_grafana_observability_smoke_stage" in PROD_WRAPPER
    assert "verify_grafana_dashboards_smoke.py" in PROD_WRAPPER
    assert "skipping Grafana dashboard smoke" not in PROD_WRAPPER
    assert "Grafana smoke failed" in PROD_WRAPPER
    assert "--skip-cleanup" in PROD_WRAPPER
    assert '"${COMPOSE[@]}" down -v --remove-orphans' in PROD_WRAPPER
    assert "--report-file" not in PROD_WRAPPER
    assert "--log-file" not in PROD_WRAPPER


def test_production_wrapper_includes_range_prep_and_range_dbt_stages() -> None:
    assert "execute_stage dbt-range-prod-prep run_dbt_range_prod_prep_stage" in PROD_WRAPPER
    assert "execute_stage dbt-range-run run_dbt_range_run_stage" in PROD_WRAPPER
    assert "execute_stage dbt-range-smoke run_dbt_range_smoke_stage" in PROD_WRAPPER
    assert "run_dbt_range_prod_prep_stage()" in PROD_WRAPPER
    assert "run_dbt_range_run_stage()" in PROD_WRAPPER
    assert "run_dbt_range_smoke_stage()" in PROD_WRAPPER
    assert "run make production-seed ENV_FILE=\"$ENV_FILE\" PROD_RUN_ID=\"$RUN_ID\" PROD_RUN_DATE=\"$RUN_DATE\"" in PROD_WRAPPER
    assert "status = 'SUCCESS' and run_date between date '${RANGE_START_DATE}' and date '${RANGE_END_DATE}'" in PROD_WRAPPER
    assert "[dbt-range-prod-prep][error] no SUCCESS raw.pipeline_runs rows found in [${RANGE_START_DATE}, ${RANGE_END_DATE}]" in PROD_WRAPPER
    assert "DBT_RUN_SELECTION_MODE=range" in PROD_WRAPPER
    assert "DBT_RANGE_START_DATE=\"$RANGE_START_DATE\"" in PROD_WRAPPER
    assert "DBT_RANGE_END_DATE=\"$RANGE_END_DATE\"" in PROD_WRAPPER
    assert "--expected-run-id \"$RANGE_ANCHOR_RUN_ID\"" in PROD_WRAPPER
    assert "--expected-run-date \"$RANGE_ANCHOR_RUN_DATE\"" in PROD_WRAPPER
    assert "verify_production_observability.py" in PROD_WRAPPER


def test_production_compose_uses_deployable_images_and_supporting_runtime_services() -> None:
    assert "image: ${DBT_IMAGE:?DBT_IMAGE is required" in PROD_COMPOSE
    assert "\n  redis:\n" in PROD_COMPOSE
    assert "\n  otel-collector:\n" in PROD_COMPOSE
    assert "\n  tempo:\n" in PROD_COMPOSE
    assert "\n  grafana:\n" in PROD_COMPOSE
    assert "\n  postgres_exporter:\n" in PROD_COMPOSE
    assert "\n  redis_exporter:\n" in PROD_COMPOSE
    assert "scripts.pipeline.run_dbt_job" in PROD_COMPOSE
    assert "DBT_RUN_SELECTION_MODE: ${DBT_RUN_SELECTION_MODE:-single}" in PROD_COMPOSE
    assert "DBT_RANGE_START_DATE: ${DBT_RANGE_START_DATE:-}" in PROD_COMPOSE
    assert "DBT_RANGE_END_DATE: ${DBT_RANGE_END_DATE:-}" in PROD_COMPOSE
    assert "METRICS_EXPORTER: ${METRICS_EXPORTER:-otlp}" in PROD_COMPOSE
    assert (
        "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT: "
        "${OTEL_EXPORTER_OTLP_METRICS_ENDPOINT:-http://otel-collector:4318/v1/metrics}"
    ) in PROD_COMPOSE


def test_production_preflight_requires_dbt_image() -> None:
    assert 'require_var "DBT_IMAGE" "production compose required"' in PREFLIGHT


def test_production_env_does_not_ship_forbidden_sample_api_key() -> None:
    assert "API_KEYS=local-dev-api-key:admin" not in PROD_ENV


def test_observability_contract_checks_multiple_monitoring_targets() -> None:
    assert "- job_name: alertmanager" in PROMETHEUS
    assert 'up{job=~"prometheus|alertmanager|node_exporter|postgres_exporter|redis_exporter|otel_collector"}' in OBS_SCRIPT


def test_production_docs_describe_durable_dbt_state_and_alert_artifacts() -> None:
    assert "dbt_status=SUCCESS|FAILED" in PROD_DOC
    assert "verify_alert_pipeline_report.json" in PROD_DOC
    assert "dbt-range-prod-prep" in PROD_DOC
    assert "dbt-range-run" in PROD_DOC
    assert "dbt-range-smoke" in PROD_DOC
    assert "anchor run identity" in PROD_DOC
    assert "no SUCCESS raw.pipeline_runs rows found" in PROD_DOC
