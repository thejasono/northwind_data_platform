# Architecture Assets

## Production System Map
![Northwind Data Platform system map](./platform_system_map.png)

This diagram shows the system in four connected parts. The Core Data Plane shows how data moves from the static Northwind seed into PostgreSQL schemas, through incremental ELT and dbt modeling, and into FastAPI endpoints. The Reliability Plane highlights safeguards such as idempotent writes, readiness/health probes, Redis-backed rate limiting, and recovery controls. The Observability Sidecar shows how telemetry flows through OpenTelemetry to Prometheus and Tempo, with Alertmanager sending notifications to Slack and Grafana supporting troubleshooting and trend analysis. The Control Plane captures the governance layer that manages safe change through CI/CD gates, migrations, documentation, and operational runbooks.

## File Guide
- Source (editable): `platform_system_map.drawio`
- Export (shareable): `platform_system_map.png`
