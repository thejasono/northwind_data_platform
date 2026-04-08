from __future__ import annotations

from pathlib import Path

import yaml

from scripts.ci.compose_parsing import get_command_args, get_service, load_compose_data


OTEL_COLLECTOR_CONFIG_PATH = Path("otel-collector-config.yaml")
OBSERVABILITY_COMPOSE_PATH = Path("docker-compose.observability.yaml")
TRACE_ALERT_RULES_PATH = Path("prometheus/rules/trace_slo_alerts.yml")
TEMPO_CONFIG_PATH = Path("tempo/tempo.yaml")



def _load_yaml(path: Path) -> dict:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if payload is None:
        return {}
    if not isinstance(payload, dict):
        raise AssertionError(f"{path} must parse to a mapping")
    return payload



def test_otel_collector_traces_pipeline_and_connectors_are_wired() -> None:
    collector = _load_yaml(OTEL_COLLECTOR_CONFIG_PATH)

    pipelines = collector.get("service", {}).get("pipelines", {})
    assert "traces" in pipelines

    traces_pipeline = pipelines["traces"]
    assert "spanmetrics" in traces_pipeline.get("exporters", [])

    metrics_pipeline = pipelines.get("metrics", {})
    assert "spanmetrics" in metrics_pipeline.get("receivers", [])

    connectors = collector.get("connectors", {})
    assert "spanmetrics" in connectors



def test_otel_collector_has_tempo_trace_exporter_and_prometheus_scrape_exporter() -> None:
    collector = _load_yaml(OTEL_COLLECTOR_CONFIG_PATH)
    exporters = collector.get("exporters", {})

    tempo_exporter = exporters.get("otlp/tempo", {})
    assert tempo_exporter.get("endpoint") == "tempo:4317"

    prometheus_exporter = exporters.get("prometheus", {})
    assert prometheus_exporter.get("endpoint") == "0.0.0.0:9464"


def test_otel_collector_spanmetrics_dimensions_cover_trace_smoke_queries() -> None:
    collector = _load_yaml(OTEL_COLLECTOR_CONFIG_PATH)
    dimensions = (
        collector.get("connectors", {})
        .get("spanmetrics", {})
        .get("dimensions", [])
    )
    names = {
        entry.get("name")
        for entry in dimensions
        if isinstance(entry, dict)
    }
    assert "span.kind" in names
    assert "http.route" in names


def test_observability_compose_includes_required_services_and_persistent_volumes() -> None:
    compose_data = load_compose_data(OBSERVABILITY_COMPOSE_PATH)

    required_services = {
        "otel-collector",
        "prometheus",
        "alertmanager",
        "grafana",
        "tempo",
    }
    assert required_services.issubset(compose_data.services)

    volume_names = set(compose_data.sections.get("volumes", {}))
    assert {"prometheus_data", "tempo_data"}.issubset(volume_names)



def test_observability_compose_declares_retention_controls_for_prometheus_and_tempo() -> None:
    compose_data = load_compose_data(OBSERVABILITY_COMPOSE_PATH)

    prometheus_service = get_service(compose_data, "prometheus")
    assert prometheus_service is not None
    prometheus_command = get_command_args(prometheus_service)
    assert any(arg.startswith("--storage.tsdb.retention.time=") for arg in prometheus_command)

    tempo_service = get_service(compose_data, "tempo")
    assert tempo_service is not None

    tempo_config_mounts = [
        str(mount)
        for mount in tempo_service.get("volumes", [])
        if isinstance(mount, str)
    ]
    assert any("./tempo/tempo.yaml:/etc/tempo/tempo.yaml" in mount for mount in tempo_config_mounts)

    tempo_cfg = _load_yaml(TEMPO_CONFIG_PATH)
    retention = (
        tempo_cfg.get("compactor", {})
        .get("compaction", {})
        .get("block_retention")
    )
    assert isinstance(retention, str)
    assert retention.strip()



def test_trace_slo_rules_parse_and_cover_error_latency_and_missing_traffic() -> None:
    rules = _load_yaml(TRACE_ALERT_RULES_PATH)

    groups = rules.get("groups", [])
    assert isinstance(groups, list)

    all_rules: list[dict] = []
    for group in groups:
        if isinstance(group, dict):
            group_rules = group.get("rules", [])
            if isinstance(group_rules, list):
                all_rules.extend(rule for rule in group_rules if isinstance(rule, dict))

    rule_names = {rule.get("alert") for rule in all_rules}
    assert "TraceHighErrorRatioByOperation" in rule_names
    assert "TraceLatencyP95HighByOperation" in rule_names
    assert "TraceTrafficMissingCriticalPing" in rule_names



def test_trace_slo_rules_use_spanmetrics_metric_names_emitted_by_collector() -> None:
    rules = _load_yaml(TRACE_ALERT_RULES_PATH)

    groups = rules.get("groups", [])
    assert isinstance(groups, list)

    expressions: list[str] = []
    for group in groups:
        if not isinstance(group, dict):
            continue
        for rule in group.get("rules", []):
            if isinstance(rule, dict) and isinstance(rule.get("expr"), str):
                expressions.append(rule["expr"])

    rendered_expressions = "\n".join(expressions)
    assert "traces_spanmetrics_calls_total" in rendered_expressions
    assert "traces_spanmetrics_duration_bucket" in rendered_expressions
