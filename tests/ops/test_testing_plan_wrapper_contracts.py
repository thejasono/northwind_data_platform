from __future__ import annotations

from pathlib import Path


WRAPPER = Path("scripts/ops/run_testing_plan_all.sh").read_text(encoding="utf-8")
ORDERED_TESTS_SCRIPT = Path("scripts/ops/run_ordered_tests.sh").read_text(encoding="utf-8")


def test_execute_stage_captures_failure_status_inside_else_branch() -> None:
    execute_stage_block = WRAPPER.partition("execute_stage() {\n")[2].split(
        "\n\nfor stage_name in", 1
    )[0]

    assert 'if "$@"; then\n    exit_code=0\n  else\n    exit_code=$?\n  fi' in execute_stage_block
    assert 'if [[ "$exit_code" -eq 0 ]]; then' in execute_stage_block
    assert 'write_stage_status "$stage" failed "exit_code=${exit_code}"' in execute_stage_block
    assert 'return "$exit_code"' in execute_stage_block
    assert 'set +e\n  "$@"\n  exit_code=$?\n  set -e' not in execute_stage_block


def test_local_observability_stage_includes_trace_and_grafana_smoke_checks() -> None:
    assert "verify_trace_pipeline_smoke.py" in WRAPPER
    assert "verify_grafana_dashboards_smoke.py" in WRAPPER
    assert 'GRAFANA_URL="${GRAFANA_URL:-http://localhost:3000}"' in WRAPPER
    assert '[[ -n "${GRAFANA_ADMIN_USER// }" ]] || die "GRAFANA_ADMIN_USER is required for observability phase"' in WRAPPER


def test_local_wrapper_includes_dbt_range_prep_and_fail_fast_validation() -> None:
    assert "dbt-range-local-prep" in WRAPPER
    assert "dbt-range-local" in WRAPPER
    assert "run_dbt_range_local_prep_stage()" in WRAPPER
    assert "run_dbt_range_local_stage()" in WRAPPER
    assert "assert_local_range_pipeline_runs_ready()" in WRAPPER
    assert "status = 'SUCCESS' and run_date between date '${START_DATE}' and date '${END_DATE}'" in WRAPPER
    assert "[dbt-range-local-prep][error] no SUCCESS raw.pipeline_runs rows found in [${START_DATE}, ${END_DATE}]" in WRAPPER
    assert 'run make "ENV_FILE=$ENV_FILE" "DBT_RUN_SELECTION_MODE=range" "DBT_RANGE_START_DATE=$START_DATE" "DBT_RANGE_END_DATE=$END_DATE" dbt-run' in WRAPPER
    assert 'run make "ENV_FILE=$ENV_FILE" "DBT_RUN_SELECTION_MODE=range" "DBT_RANGE_START_DATE=$START_DATE" "DBT_RANGE_END_DATE=$END_DATE" dbt-test' in WRAPPER


def test_local_wrapper_hardens_ordered_tests_with_explicit_status_contract() -> None:
    assert "Stopping observability/tooling overlay before ordered-tests to keep execution deterministic" in WRAPPER
    assert "ORDERED_TESTS_ARTIFACT_DIR" in WRAPPER
    assert 'ordered_tests_status_file="$ordered_tests_artifact_dir/status.env"' in WRAPPER
    assert 'ordered_tests_status="$(awk -F= \'$1=="status"{print $2}\' "$ordered_tests_status_file" | tail -n1)"' in WRAPPER
    assert '[[ "$ordered_tests_status" == "completed" ]]' in WRAPPER


def test_ordered_tests_script_emits_machine_readable_status() -> None:
    assert 'ORDERED_TESTS_ARTIFACT_DIR="${ORDERED_TESTS_ARTIFACT_DIR:-}"' in ORDERED_TESTS_SCRIPT
    assert 'ORDERED_TESTS_STATUS_FILE="${ORDERED_TESTS_ARTIFACT_DIR}/status.env"' in ORDERED_TESTS_SCRIPT
    assert "write_status running" in ORDERED_TESTS_SCRIPT
    assert 'printf \'status=%s\\n\' "$status"' in ORDERED_TESTS_SCRIPT
