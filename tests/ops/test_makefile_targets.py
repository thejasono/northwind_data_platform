from __future__ import annotations

from pathlib import Path

MAKEFILE_PATH = Path("Makefile")
COMPOSE_PATH = Path("docker-compose.yaml")
DB_DATASET_PATH = "/app/northwind.sql"


def test_dbt_bootstrap_runs_ingestion_then_external_dbt_run() -> None:
    makefile = MAKEFILE_PATH.read_text(encoding="utf-8")

    assert "dbt-bootstrap:\n" in makefile
    assert "dbt-bootstrap: nightly" not in makefile
    assert "[dbt-bootstrap][stage=ingestion]" in makefile
    assert "[dbt-bootstrap][stage=dbt-run]" in makefile
    assert "--skip-dbt" in makefile
    assert "$(DBT_EXEC) run --project-dir . --profiles-dir . --vars" in makefile
    assert "RUN_DATE ?=" in makefile
    assert "DBT_RUN_SELECTION_MODE ?= single" in makefile
    assert "DBT_RANGE_START_DATE ?=" in makefile
    assert "DBT_RANGE_END_DATE ?=" in makefile
    assert "DBT_RUN_SELECTION_MODE=$(DBT_RUN_SELECTION_MODE)" in makefile
    assert 'if [ "$(DBT_RUN_SELECTION_MODE)" = "range" ]; then' in makefile
    assert "$(shell date -I)" not in makefile
    assert 'RUN_DATE="$${RUN_DATE:-$$(date +%F)}"' in makefile
    assert "--run-date $$RUN_DATE" in makefile
    assert '\\"run_date\\":\\"$$RUN_DATE\\"' in makefile


def test_seed_path_is_consistent_across_makefile_compose_and_docs() -> None:
    makefile = MAKEFILE_PATH.read_text(encoding="utf-8")
    compose = COMPOSE_PATH.read_text(encoding="utf-8")

    assert "COMPOSE ?= docker compose --env-file $(ENV_FILE)" in makefile
    assert "-f /app/northwind.sql" in makefile
    assert (
        "NORTHWIND_DATASET_SQL_PATH: ${NORTHWIND_DATASET_SQL_PATH:-/app/northwind.sql}"
        in compose
    )
    assert "python -m scripts.pipeline.seed_app" in makefile


def test_nightly_backfill_reset_target_requires_date_scope_only() -> None:
    makefile = MAKEFILE_PATH.read_text(encoding="utf-8")
    reset_block = makefile.partition("nightly-backfill-reset:\n")[2].split(
        "\n\ndbt-check-binary:", 1
    )[0]

    assert "nightly-backfill-reset:\n" in makefile
    assert 'START_DATE="$${START_DATE:?START_DATE is required' in makefile
    assert 'END_DATE="$${END_DATE:?END_DATE is required' in makefile
    assert 'RESET_PIPELINE_STATE="$${RESET_PIPELINE_STATE:-false}"' in makefile
    assert "TABLES=" not in reset_block
    assert "python -m scripts.pipeline.run_backfill_reset" in makefile
    assert "--confirm-reset" in makefile


def test_grafana_dashboard_smoke_target_chains_trace_and_grafana_checks() -> None:
    makefile = MAKEFILE_PATH.read_text(encoding="utf-8")

    assert "grafana-dashboard-smoke:" in makefile
    assert "verify_trace_pipeline_smoke.py" in makefile
    assert "verify_grafana_dashboards_smoke.py" in makefile


def test_testing_plan_targets_remain_wrapper_driven_and_document_range_stages() -> None:
    makefile = MAKEFILE_PATH.read_text(encoding="utf-8")

    assert "testing_plan_run_all: ensure-local-venv" in makefile
    assert "./scripts/ops/run_testing_plan_all.sh $(TESTING_PLAN_ARGS)" in makefile
    assert "dbt-range-local-prep -> dbt-range-local." in makefile

    assert "testing_plan_run_all_production:" in makefile
    assert "./scripts/ops/run_testing_plan_production.sh $(TESTING_PLAN_PRODUCTION_ARGS)" in makefile
    assert "dbt-range-prod-prep -> dbt-range-run -> dbt-range-smoke." in makefile
