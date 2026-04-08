import os
import subprocess
from pathlib import Path


SCRIPT = Path("scripts/ops/preflight_env.sh")


def _run(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    merged_env = os.environ.copy()
    if env is not None:
        merged_env.update(env)
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        check=False,
        text=True,
        capture_output=True,
        env=merged_env,
    )


def test_preflight_local_passes_without_env() -> None:
    result = _run("--mode", "local", env={"ENV": "local"})
    assert result.returncode == 0
    assert "preflight passed for mode=local" in result.stdout


def test_preflight_production_fails_with_missing_variables() -> None:
    result = _run("--mode", "production", env={"ENV": "production"})
    assert result.returncode == 1
    combined = result.stdout + result.stderr
    assert "preflight failed for mode=production" in combined
    assert "POSTGRES_DB" in combined
    assert "APP_IMAGE" in combined


def test_preflight_production_passes_with_required_variables() -> None:
    result = _run(
        "--mode",
        "production",
        env={
            "ENV": "production",
            "POSTGRES_DB": "northwind",
            "POSTGRES_USER": "postgres",
            "POSTGRES_PASSWORD": "secret",
            "APP_IMAGE": "ghcr.io/example/app@sha256:" + "1" * 64,
            "DBT_IMAGE": "ghcr.io/example/dbt@sha256:" + "2" * 64,
            "PROJECT_DATABASE_NAME": "northwind",
            "DATABASE_URL": "postgresql://postgres:secret@db:5432/northwind",
            "API_KEYS": "key:admin",
            "API_ROLE_SCOPES": '{"admin":["read","write"]}',
            "RATE_LIMIT_REDIS_DSN": "redis://redis:6379/0",
            "TRANSPORT_ENFORCE_HTTPS": "true",
            "TRUSTED_PROXY_ENABLED": "true",
            "TRUSTED_PROXY_SOURCES": "10.0.0.0/8",
            "TRANSPORT_HSTS_ENABLED": "true",
            "IDEMPOTENCY_ENABLED": "true",
            "IDEMPOTENCY_ENFORCE": "true",
            "ALERTMANAGER_SLACK_WEBHOOK_URL": "https://hooks.slack.com/services/a/b/c",
            "ALERTMANAGER_SLACK_CHANNEL": "#alerts",
            "ALERTMANAGER_RUNBOOK_URL": "https://example.com/runbook",
            "OTEL_COLLECTOR_IMAGE": "otel/opentelemetry-collector-contrib:0.122.1",
            "TEMPO_IMAGE": "grafana/tempo:2.6.1",
            "GRAFANA_IMAGE": "grafana/grafana:11.1.4",
            "GRAFANA_BASE_URL": "http://127.0.0.1:3000",
            "GRAFANA_ADMIN_USER": "admin",
            "GRAFANA_ADMIN_PASSWORD": "strong-grafana-password",
            "METRICS_ENABLED": "true",
            "METRICS_EXPORTER": "otlp",
            "OTEL_EXPORTER_OTLP_ENDPOINT": "http://otel-collector:4318",
            "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT": "http://otel-collector:4318/v1/metrics",
        },
    )
    assert result.returncode == 0
    assert "preflight passed for mode=production" in result.stdout


def test_preflight_production_fails_when_env_file_is_used() -> None:
    env_file = Path('artifacts/test-production.env')
    env_file.parent.mkdir(parents=True, exist_ok=True)
    env_file.write_text('POSTGRES_DB=northwind\n', encoding='utf-8')
    try:
        result = _run('--mode', 'production', '--env-file', str(env_file), env={'ENV': 'production'})
    finally:
        env_file.unlink(missing_ok=True)

    assert result.returncode == 1
    combined = result.stdout + result.stderr
    assert '--env-file' in combined


def test_preflight_production_blocks_weak_defaults() -> None:
    result = _run(
        '--mode',
        'production',
        env={
            'ENV': 'production',
            'POSTGRES_DB': 'northwind',
            'POSTGRES_USER': 'postgres',
            'POSTGRES_PASSWORD': 'password',
            'APP_IMAGE': 'ghcr.io/example/app@sha256:' + '1' * 64,
            'DBT_IMAGE': 'ghcr.io/example/dbt@sha256:' + '2' * 64,
            'PROJECT_DATABASE_NAME': 'northwind',
            'DATABASE_URL': 'postgresql://postgres:secret@db:5432/northwind',
            'API_KEYS': 'key:admin',
            'API_ROLE_SCOPES': '{"admin":["read","write"]}',
            'RATE_LIMIT_REDIS_DSN': 'redis://redis:6379/0',
            'TRANSPORT_ENFORCE_HTTPS': 'true',
            'TRUSTED_PROXY_ENABLED': 'true',
            'TRUSTED_PROXY_SOURCES': '10.0.0.0/8',
            'TRANSPORT_HSTS_ENABLED': 'true',
            'IDEMPOTENCY_ENABLED': 'true',
            'IDEMPOTENCY_ENFORCE': 'true',
            'ALERTMANAGER_SLACK_WEBHOOK_URL': 'changeme',
            'ALERTMANAGER_SLACK_CHANNEL': '#alerts',
            'ALERTMANAGER_RUNBOOK_URL': 'https://example.com/runbook',
            "OTEL_COLLECTOR_IMAGE": "otel/opentelemetry-collector-contrib:0.122.1",
            "TEMPO_IMAGE": "grafana/tempo:2.6.1",
            "GRAFANA_IMAGE": "grafana/grafana:11.1.4",
            "GRAFANA_BASE_URL": "http://127.0.0.1:3000",
            "GRAFANA_ADMIN_USER": "admin",
            "GRAFANA_ADMIN_PASSWORD": "strong-grafana-password",
            "METRICS_ENABLED": "true",
            "METRICS_EXPORTER": "otlp",
            "OTEL_EXPORTER_OTLP_ENDPOINT": "http://otel-collector:4318",
            "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT": "http://otel-collector:4318/v1/metrics",
        },
    )
    assert result.returncode == 1
    combined = result.stdout + result.stderr
    assert 'weak/default value blocked' in combined
