"""
Application configuration for the FastAPI service.

This module centralizes all runtime configuration for the API using Pydantic
BaseSettings. It provides strongly-typed settings, default values, validation,
and environment-variable binding so the service can be configured per
environment (local/dev/staging/prod) without code changes.

How Does It Work:
- You define config classes in config.py (e.g., PaginationConfig, TracingConfig, etc.).
- You either instantiate/use them directly or (more common) build a single Settings class that includes them as fields.
- Then routes read those values to enforce behavior like pagination limits.
Key Points - the api will use hte settings value at other parts of the api. he settings = Settings() approach just centralizes everything so you don’t have to create each config object manually.


The settings class is environment-driven and load values from `.env` when present.
Nested configuration objects (e.g., `tracing`, `metrics`) support double-underscore overrides like `TRACING__SERVICE_NAME`.
Validators normalize flexible env formats (JSON blobs, comma-separated strings, or lists) into typed dictionaries/lists used consistently throughout the codebase.
A single module-level `Settings` instance is constructed for reuse by the API, databaselayer, auth helpers, and observability setup.
"""

import json
import ipaddress
import warnings
from typing import Dict, List, Literal, Mapping

from pydantic import BaseModel, BaseSettings, Field, root_validator, validator


KNOWN_SAMPLE_API_KEYS = {"local-dev-api-key", "changeme-local-api-key", "example-local-api-key"}

LOCAL_DEVELOPMENT_DB_HOST = "127.0.0.1"
LOCAL_DEVELOPMENT_DB_PORT = 55432
LOCAL_DEVELOPMENT_DB_USER = "postgres"
LOCAL_DEVELOPMENT_DB_PASSWORD = "local-dev-postgres-password"
LOCAL_DEVELOPMENT_DB_NAME = "northwind"


def local_development_database_dsn(database_name: str) -> str:
    """Build the default local Postgres DSN for a given database name."""

    return (
        "postgresql://"
        f"{LOCAL_DEVELOPMENT_DB_USER}:{LOCAL_DEVELOPMENT_DB_PASSWORD}"
        f"@{LOCAL_DEVELOPMENT_DB_HOST}:{LOCAL_DEVELOPMENT_DB_PORT}/{database_name}"
    )


class PaginationConfig(BaseModel):
    default_limit: int = Field(50, ge=1)
    max_limit: int = Field(200, ge=1)


# Centralizes pagination defaults and bounds.
# app/main.py uses settings.pagination.default_limit and settings.pagination.max_limit when declaring query parameters for list endpoints (e.g., limit in pagination).


# Backward-compatible alias: inventory-level pagination currently follows the
# same invariant as generic pagination, so we reuse one model definition.
InventoryLevelsPaginationConfig = PaginationConfig


class TracingConfig(BaseSettings):
    service_name: str = Field("", env="SERVICE_NAME")
    exporter_endpoint: str | None = Field(None, env="OTEL_EXPORTER_OTLP_ENDPOINT")
    traces_exporter_endpoint: str | None = Field(
        None, env="OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"
    )
    sampler: str = Field("parentbased_always_on", env="TRACING_SAMPLER")
    sampler_ratio: float = Field(1.0, env="TRACING_SAMPLER_RATIO", ge=0.0, le=1.0)

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"


# Encapsulates OpenTelemetry tracing settings, sourced from environment variables.
# app/observability.py consumes this via configure_tracing_with_settings(config: TracingConfig), which configures the OTEL tracer provider and sampling strategy.
# app/main.py calls configure_tracing_with_settings(settings.tracing) during startup.


class MetricsConfig(BaseSettings):
    enabled: bool = Field(True, env="METRICS_ENABLED")
    exporter: str = Field("otlp", env="METRICS_EXPORTER")
    otlp_endpoint: str | None = Field(None, env="OTEL_EXPORTER_OTLP_METRICS_ENDPOINT")
    histogram_boundaries_ms: List[float] = Field(
        default_factory=lambda: [5, 10, 25, 50, 100, 250, 500, 1000, 2000, 5000],
        env="METRICS_HISTOGRAM_BOUNDARIES_MS",
    )

    @validator("histogram_boundaries_ms", pre=True, allow_reuse=True)
    def parse_histogram_boundaries(cls, value: str | List[float]) -> List[float]:
        if isinstance(value, str):
            return [float(v.strip()) for v in value.split(",") if v.strip()]
        return value

    @validator("exporter", pre=True, allow_reuse=True)
    def normalize_exporter(cls, value: str | None) -> str:
        normalized = str(value or "").strip().lower()
        if not normalized:
            return "otlp"
        return normalized

    @validator("otlp_endpoint", pre=True, allow_reuse=True)
    def normalize_otlp_endpoint(cls, value: str | None) -> str | None:
        normalized = str(value or "").strip()
        return normalized or None

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"


# Encapsulates OTEL metrics configuration.
# app/observability.py in configure_metrics(service_name, config, tracer_endpoint), which sets up OTEL metric export and histogram buckets.
# app/main.py calls configure_metrics(settings.tracing.service_name, settings.metrics, settings.tracing.exporter_endpoint) during startup.


class Settings(BaseSettings):
    env: str = Field(..., env="ENV")
    project_database_name: str = Field(LOCAL_DEVELOPMENT_DB_NAME, env="PROJECT_DATABASE_NAME")
    project_raw_schema_prefix: str = Field("raw", env="PROJECT_RAW_SCHEMA_PREFIX")
    project_analytics_schema_prefix: str = Field(
        "analytics", env="PROJECT_ANALYTICS_SCHEMA_PREFIX"
    )
    project_service_name: str = Field(
        "template-data-platform-api", env="PROJECT_SERVICE_NAME"
    )
    load_sample_dataset: bool = Field(False, env="LOAD_SAMPLE_DATASET")
    sample_dataset_name: str = Field("sample_dataset", env="SAMPLE_DATASET_NAME")
    database_url: str | None = Field(
        None,
        env="DATABASE_URL",
        description="Postgres DSN used by the API and pipeline",
    )
    raw_schema: str = Field("raw", env="RAW_SCHEMA")
    analytics_schema: str = Field("analytics", env="ANALYTICS_SCHEMA")
    run_migrations_on_startup: bool = Field(False, env="RUN_MIGRATIONS_ON_STARTUP")
    alembic_config: str = Field("alembic.ini", env="ALEMBIC_CONFIG")
    migration_timeout_seconds: int = Field(60, env="MIGRATION_TIMEOUT_SECONDS")
    pagination: PaginationConfig = Field(
        default_factory=PaginationConfig
    )  # This tells us when building Settings, create a new PaginationConfig() automatically if none is provided.
    api_keys: Dict[str, str] = Field(default_factory=dict, env="API_KEYS")
    api_key_hashes: Dict[str, str] = Field(default_factory=dict, env="API_KEY_HASHES")
    api_key_secret_path: str | None = Field(None, env="API_KEY_SECRET_PATH")
    api_key_table: str | None = Field(None, env="API_KEY_TABLE")
    api_key_reload_seconds: float = Field(300.0, env="API_KEY_RELOAD_SECONDS", gt=0)
    api_role_scopes: Dict[str, List[str]] = Field(
        default_factory=dict, env="API_ROLE_SCOPES"
    )
    auth_bearer_enabled: bool = Field(False, env="AUTH_BEARER_ENABLED")
    auth_bearer_issuer: str | None = Field(None, env="AUTH_BEARER_ISSUER")
    auth_bearer_audience: str | None = Field(None, env="AUTH_BEARER_AUDIENCE")
    auth_bearer_jwks_url: str | None = Field(None, env="AUTH_BEARER_JWKS_URL")
    auth_bearer_introspection_url: str | None = Field(
        None, env="AUTH_BEARER_INTROSPECTION_URL"
    )
    auth_bearer_client_id: str | None = Field(None, env="AUTH_BEARER_CLIENT_ID")
    auth_bearer_client_secret: str | None = Field(None, env="AUTH_BEARER_CLIENT_SECRET")
    auth_bearer_timeout_seconds: float = Field(
        3.0, env="AUTH_BEARER_TIMEOUT_SECONDS", gt=0
    )
    auth_bearer_jwks_cache_ttl_seconds: float = Field(
        300.0, env="AUTH_BEARER_JWKS_CACHE_TTL_SECONDS", gt=0
    )
    idempotency_enabled: bool = Field(False, env="IDEMPOTENCY_ENABLED")
    idempotency_enforce: bool = Field(False, env="IDEMPOTENCY_ENFORCE")
    idempotency_ttl_hours: int = Field(24, env="IDEMPOTENCY_TTL_HOURS", ge=1)
    rate_limit_max_requests: int = Field(60, env="RATE_LIMIT_MAX_REQUESTS", ge=1)
    rate_limit_window_seconds: int = Field(30, env="RATE_LIMIT_WINDOW_SECONDS", ge=1)
    rate_limit_identifier_ttl_seconds: int = Field(
        300, env="RATE_LIMIT_IDENTIFIER_TTL_SECONDS", ge=1
    )
    rate_limit_max_identifiers: int = Field(
        10000, env="RATE_LIMIT_MAX_IDENTIFIERS", ge=1
    )
    rate_limit_backend: Literal["memory", "redis"] = Field(
        "memory", env="RATE_LIMIT_BACKEND"
    )
    rate_limit_redis_dsn: str | None = Field(None, env="RATE_LIMIT_REDIS_DSN")
    rate_limit_redis_ttl_seconds: int = Field(
        30, env="RATE_LIMIT_REDIS_TTL_SECONDS", ge=1
    )
    rate_limit_redis_key_prefix: str = Field(
        "rate_limit", env="RATE_LIMIT_REDIS_KEY_PREFIX"
    )
    rate_limit_redis_recovery_probe_seconds: int = Field(
        5, env="RATE_LIMIT_REDIS_RECOVERY_PROBE_SECONDS", ge=1
    )
    readiness_downstream_endpoints: List[str] = Field(
        default_factory=list, env="READINESS_DOWNSTREAM_ENDPOINTS"
    )
    readiness_cache_ttl_seconds: float = Field(
        2.0, env="READINESS_CACHE_TTL_SECONDS", ge=0.0
    )
    readiness_downstream_timeout_seconds: float = Field(
        2.0, env="READINESS_DOWNSTREAM_TIMEOUT_SECONDS", gt=0
    )
    readiness_allow_rate_limit_redis_degraded: bool = Field(
        False,
        env="READINESS_ALLOW_RATE_LIMIT_REDIS_DEGRADED",
    )
    cors_allowed_origins: List[str] = Field(
        default_factory=list, env="CORS_ALLOWED_ORIGINS"
    )
    cors_allow_methods: List[str] = Field(
        default_factory=lambda: ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        env="CORS_ALLOW_METHODS",
    )
    cors_allow_headers: List[str] = Field(
        default_factory=lambda: [
            "Authorization",
            "Content-Type",
            "X-API-Key",
            "X-Request-ID",
        ],
        env="CORS_ALLOW_HEADERS",
    )
    cors_allow_credentials: bool = Field(False, env="CORS_ALLOW_CREDENTIALS")
    security_headers_enabled: bool = Field(True, env="SECURITY_HEADERS_ENABLED")
    trusted_proxy_enabled: bool = Field(False, env="TRUSTED_PROXY_ENABLED")
    trusted_proxy_sources: List[str] = Field(
        default_factory=list, env="TRUSTED_PROXY_SOURCES"
    )
    api_client_cidr_enforce_enabled: bool = Field(
        False, env="API_CLIENT_CIDR_ENFORCE_ENABLED"
    )
    api_client_cidr_enforce_on_probes: bool = Field(
        False, env="API_CLIENT_CIDR_ENFORCE_ON_PROBES"
    )
    api_allowed_cidrs: List[str] = Field(
        default_factory=list, env="API_ALLOWED_CIDRS"
    )
    transport_enforce_https: bool = Field(False, env="TRANSPORT_ENFORCE_HTTPS")
    transport_strict_health_endpoints: bool = Field(
        False, env="TRANSPORT_STRICT_HEALTH_ENDPOINTS"
    )
    transport_hsts_enabled: bool = Field(False, env="TRANSPORT_HSTS_ENABLED")
    transport_hsts_waived: bool = Field(False, env="TRANSPORT_HSTS_WAIVED")
    transport_hsts_max_age_seconds: int = Field(
        31536000, env="TRANSPORT_HSTS_MAX_AGE_SECONDS", ge=0
    )
    transport_require_trusted_proxy_sources: bool = Field(
        False, env="TRANSPORT_REQUIRE_TRUSTED_PROXY_SOURCES"
    )
    tenant_enforcement_strict_mode: bool = Field(
        True, env="TENANT_ENFORCEMENT_STRICT_MODE"
    )
    mutation_audit_enabled: bool = Field(True, env="MUTATION_AUDIT_ENABLED")
    mutation_audit_required: bool = Field(False, env="MUTATION_AUDIT_REQUIRED")
    request_size_limit_enabled: bool = Field(False, env="REQUEST_SIZE_LIMIT_ENABLED")
    max_request_bytes: int = Field(1_048_576, env="MAX_REQUEST_BYTES", gt=0)
    rate_limit_default_tier_max_requests: int = Field(
        60, env="RATE_LIMIT_DEFAULT_TIER_MAX_REQUESTS", ge=1
    )
    rate_limit_read_tier_max_requests: int = Field(
        120, env="RATE_LIMIT_READ_TIER_MAX_REQUESTS", ge=1
    )
    rate_limit_write_tier_max_requests: int = Field(
        60, env="RATE_LIMIT_WRITE_TIER_MAX_REQUESTS", ge=1
    )
    rate_limit_analytics_tier_max_requests: int = Field(
        90, env="RATE_LIMIT_ANALYTICS_TIER_MAX_REQUESTS", ge=1
    )
    rate_limit_internal_tier_max_requests: int = Field(
        300, env="RATE_LIMIT_INTERNAL_TIER_MAX_REQUESTS", ge=1
    )
    rate_limit_tier_limits: Dict[str, int] = Field(
        default_factory=dict, env="RATE_LIMIT_TIER_LIMITS"
    )
    rate_limit_route_tiers: Dict[str, str] = Field(
        default_factory=dict, env="RATE_LIMIT_ROUTE_TIERS"
    )
    rate_limit_role_tiers: Dict[str, str] = Field(
        default_factory=dict, env="RATE_LIMIT_ROLE_TIERS"
    )
    inventory_levels_pagination: InventoryLevelsPaginationConfig = Field(
        default_factory=InventoryLevelsPaginationConfig
    )
    tracing: TracingConfig = Field(
        default_factory=TracingConfig
    )  # auto-create TracingConfig() if not provided, loading env/defaults
    metrics: MetricsConfig = Field(
        default_factory=MetricsConfig
    )  # auto-create MetricsConfig() if not provided, loading env/defaults

    #  normalize api_keys from various env formats into a clean Dict[str, str] before Pydantic validation runs.

    @classmethod
    def _parse_role_mapping_input(
        cls, value: str | Mapping[str, str] | List[str] | None
    ) -> Dict[str, str]:
        if value is None:
            return {}
        if isinstance(value, str):
            try:
                parsed_value = json.loads(value)
                if isinstance(parsed_value, Mapping):
                    return {
                        str(k).strip(): str(v).strip()
                        for k, v in parsed_value.items()
                        if str(k).strip()
                    }
                if isinstance(parsed_value, list):
                    return {
                        str(v).strip(): "read" for v in parsed_value if str(v).strip()
                    }
            except json.JSONDecodeError:
                pass

            parsed_mapping: Dict[str, str] = {}
            for entry in value.split(","):
                if not entry.strip():
                    continue
                raw_key, _, raw_role = entry.partition(":")
                key = raw_key.strip()
                role = raw_role.strip() or "read"
                if key:
                    parsed_mapping[key] = role
            return parsed_mapping
        if isinstance(value, Mapping):
            return {
                str(k).strip(): str(v).strip()
                for k, v in value.items()
                if str(k).strip()
            }
        if isinstance(value, list):
            return {str(v).strip(): "read" for v in value if str(v).strip()}
        return {}

    @validator("api_keys", pre=True, allow_reuse=True)
    # The auth layer reads Settings.api_keys in app/auth.py to map an incoming API key to its role.
    # This validator ensures a consistent Dict[str, str] before the auth logic consumes it.sures a consistent Dict[str, str] before the auth logic consumes it.
    def parse_api_keys(
        cls, value: str | Mapping[str, str] | List[str] | None
    ) -> Dict[str, str]:
        return cls._parse_role_mapping_input(value)

    @validator("api_key_hashes", pre=True, allow_reuse=True)
    # This validator does the same normalization as parse_api_keys, but for hashed keys instead of raw keys.
    # It accept multiple env formats for API_KEY_HASHES and convert them into a consistent Dict[str, str] (hash → role).
    # The auth layer reads Settings.api_key_hashes in app/auth.py to map an incoming API key’s hash
    # to its assigned role.
    # This validator ensures a consistent Dict[str, str] before the auth logic consumes it.
    def parse_api_key_hashes(
        cls, value: str | Mapping[str, str] | List[str] | None
    ) -> Dict[str, str]:
        return cls._parse_role_mapping_input(value)

    @validator("api_role_scopes", pre=True, allow_reuse=True)
    # Normalize API_ROLE_SCOPES into a Dict[str, List[str]] mapping of role → scopes.
    # The auth layer uses Settings.api_role_scopes (read in app/auth.py for API key auth) to map an API key’s role to its allowed scopes.
    # This validator ensures the value is always a consistent Dict[str, List[str]], regardless of how the env var is formatted, before the auth logic consumes it.
    def parse_api_role_scopes(
        cls, value: str | Mapping[str, List[str]] | None
    ) -> Dict[str, List[str]]:
        if value is None:
            return {}
        if isinstance(value, str):
            try:
                parsed_value = json.loads(value)
                if isinstance(parsed_value, Mapping):
                    return {
                        str(role).strip(): [
                            str(scope).strip() for scope in scopes if str(scope).strip()
                        ]
                        for role, scopes in parsed_value.items()
                        if str(role).strip()
                    }
            except json.JSONDecodeError:
                pass
            parsed_scopes: Dict[str, List[str]] = {}
            for entry in value.split(","):
                if not entry.strip():
                    continue
                raw_role, _, raw_scopes = entry.partition(":")
                role = raw_role.strip()
                scopes = [
                    scope.strip() for scope in raw_scopes.split("|") if scope.strip()
                ]
                if role:
                    parsed_scopes[role] = scopes
            return parsed_scopes
        if isinstance(value, Mapping):
            return {
                str(role).strip(): [
                    str(scope).strip() for scope in scopes if str(scope).strip()
                ]
                for role, scopes in value.items()
                if str(role).strip()
            }
        return {}

    @validator("rate_limit_tier_limits", pre=True, allow_reuse=True)
    def parse_rate_limit_tier_limits(
        cls, value: str | Mapping[str, int] | None
    ) -> Dict[str, int]:
        if value is None:
            return {}
        if isinstance(value, str):
            try:
                parsed_value = json.loads(value)
                if isinstance(parsed_value, Mapping):
                    return {
                        str(k).strip(): int(v)
                        for k, v in parsed_value.items()
                        if str(k).strip()
                    }
            except json.JSONDecodeError:
                pass
            parsed_limits: Dict[str, int] = {}
            for entry in value.split(","):
                if not entry.strip():
                    continue
                raw_tier, _, raw_limit = entry.partition(":")
                tier_name = raw_tier.strip()
                if not tier_name:
                    continue
                parsed_limits[tier_name] = int(raw_limit.strip())
            return parsed_limits
        if isinstance(value, Mapping):
            return {str(k).strip(): int(v) for k, v in value.items() if str(k).strip()}
        return {}

    @validator(
        "rate_limit_route_tiers", "rate_limit_role_tiers", pre=True, allow_reuse=True
    )
    def parse_rate_limit_tier_mapping(
        cls, value: str | Mapping[str, str] | None
    ) -> Dict[str, str]:
        if value is None:
            return {}
        if isinstance(value, str):
            try:
                parsed_value = json.loads(value)
                if isinstance(parsed_value, Mapping):
                    return {
                        str(k).strip(): str(v).strip()
                        for k, v in parsed_value.items()
                        if str(k).strip() and str(v).strip()
                    }
            except json.JSONDecodeError:
                pass
            parsed_map: Dict[str, str] = {}
            for entry in value.split(","):
                if not entry.strip():
                    continue
                raw_key, _, raw_tier = entry.partition(":")
                key = raw_key.strip()
                tier = raw_tier.strip()
                if key and tier:
                    parsed_map[key] = tier
            return parsed_map
        if isinstance(value, Mapping):
            return {
                str(k).strip(): str(v).strip()
                for k, v in value.items()
                if str(k).strip() and str(v).strip()
            }
        return {}

    @validator("rate_limit_tier_limits", allow_reuse=True)
    def validate_rate_limit_tier_limits(
        cls, value: Dict[str, int], values: Dict[str, object]
    ) -> Dict[str, int]:
        canonical_tiers = {
            "default",
            "read",
            "write",
            "analytics",
            "internal",
        }
        if any(limit <= 0 for limit in value.values()):
            raise ValueError(
                "RATE_LIMIT_TIER_LIMITS must contain only positive integer limits."
            )
        unknown = sorted(set(value.keys()) - canonical_tiers)
        if unknown:
            raise ValueError(
                f"RATE_LIMIT_TIER_LIMITS contains unknown tiers: {', '.join(unknown)}"
            )
        return value

    @validator("max_request_bytes", allow_reuse=True)
    def validate_max_request_bytes(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("MAX_REQUEST_BYTES must be a positive integer.")
        return value

    @root_validator(allow_reuse=True)
    def validate_transport_and_tiers(
        cls, values: Dict[str, object]
    ) -> Dict[str, object]:
        env_value = values.get("env")
        if env_value is None:
            return values
        current_env = str(env_value).lower()
        configured_plain_keys = {
            str(key).strip()
            for key in (values.get("api_keys") or {}).keys()
            if str(key).strip()
        }
        sample_plain_keys = sorted(configured_plain_keys & KNOWN_SAMPLE_API_KEYS)
        has_api_key_source = bool(
            values.get("api_keys")
            or values.get("api_key_hashes")
            or values.get("api_key_secret_path")
            or values.get("api_key_table")
        )

        if current_env != "local" and not has_api_key_source:
            raise ValueError(
                "When ENV is not 'local', at least one API key source must be configured (API_KEYS, API_KEY_HASHES, API_KEY_SECRET_PATH, or API_KEY_TABLE)."
            )

        if current_env != "local" and sample_plain_keys:
            raise ValueError(
                "Sample API keys are not allowed when ENV is not 'local'. Replace placeholder values: "
                + ", ".join(sample_plain_keys)
            )
        if current_env == "local" and sample_plain_keys:
            warnings.warn(
                "Using sample API key values from .env.example. Replace API_KEYS with locally generated credentials before sharing env files.",
                RuntimeWarning,
            )

        configured_roles = {
            str(role).strip()
            for role in (
                list((values.get("api_keys") or {}).values())
                + list((values.get("api_key_hashes") or {}).values())
            )
            if str(role).strip()
        }
        role_scopes = values.get("api_role_scopes") or {}
        if current_env != "local" and configured_roles:
            if not role_scopes:
                raise ValueError(
                    "API_ROLE_SCOPES must be configured when API_KEYS or API_KEY_HASHES are set."
                )
            missing_roles = sorted(
                role for role in configured_roles if role not in role_scopes
            )
            if missing_roles:
                raise ValueError(
                    "API_ROLE_SCOPES is missing entries for configured API key roles: "
                    + ", ".join(missing_roles)
                )

        idempotency_enabled = bool(values.get("idempotency_enabled", False))
        idempotency_enforce = bool(values.get("idempotency_enforce", False))
        if current_env != "local" and (
            not idempotency_enabled or not idempotency_enforce
        ):
            raise ValueError(
                "When ENV is not 'local', both IDEMPOTENCY_ENABLED=true and IDEMPOTENCY_ENFORCE=true are required."
            )

        request_size_limit_enabled = bool(
            values.get("request_size_limit_enabled", False)
        )
        if current_env != "local" and not request_size_limit_enabled:
            raise ValueError(
                "When ENV is not 'local', REQUEST_SIZE_LIMIT_ENABLED=true is required."
            )

        rate_limit_backend = str(values.get("rate_limit_backend", "memory")).lower()
        rate_limit_redis_dsn = values.get("rate_limit_redis_dsn")
        if current_env != "local" and rate_limit_backend == "memory":
            raise ValueError(
                "When ENV is not 'local', RATE_LIMIT_BACKEND must be set to 'redis'."
            )
        if rate_limit_backend == "redis" and not str(rate_limit_redis_dsn or "").strip():
            raise ValueError(
                "RATE_LIMIT_REDIS_DSN is required when RATE_LIMIT_BACKEND=redis."
            )

        api_client_cidr_enforce_enabled = bool(values.get("api_client_cidr_enforce_enabled", False))
        api_allowed_cidrs = values.get("api_allowed_cidrs", []) or []
        if api_client_cidr_enforce_enabled and not api_allowed_cidrs:
            raise ValueError(
                "API_CLIENT_CIDR_ENFORCE_ENABLED=true requires non-empty API_ALLOWED_CIDRS."
            )

        trusted_proxy_enabled = bool(values.get("trusted_proxy_enabled", False))
        require_bounded = bool(
            values.get("transport_require_trusted_proxy_sources", False)
        )
        trusted_sources = values.get("trusted_proxy_sources", []) or []
        if trusted_proxy_enabled and not trusted_sources:
            raise ValueError(
                "TRUSTED_PROXY_SOURCES must be set when TRUSTED_PROXY_ENABLED=true."
            )

        enforce_https = bool(values.get("transport_enforce_https", False))
        hsts_enabled = bool(values.get("transport_hsts_enabled", False))
        hsts_waived = bool(values.get("transport_hsts_waived", False))

        if current_env in {"staging", "production"} and not enforce_https:
            raise ValueError(
                "TRANSPORT_ENFORCE_HTTPS=true is required when ENV is staging or production."
            )

        if current_env != "local" and not hsts_enabled and not hsts_waived:
            raise ValueError(
                "TRANSPORT_HSTS_ENABLED=true is required when ENV is not local unless TRANSPORT_HSTS_WAIVED=true is explicitly set."
            )

        auth_bearer_enabled = bool(values.get("auth_bearer_enabled", False))
        if current_env != "local" and auth_bearer_enabled:
            auth_bearer_issuer = str(values.get("auth_bearer_issuer") or "").strip()
            auth_bearer_audience = str(values.get("auth_bearer_audience") or "").strip()
            auth_bearer_jwks_url = str(values.get("auth_bearer_jwks_url") or "").strip()
            auth_bearer_introspection_url = str(
                values.get("auth_bearer_introspection_url") or ""
            ).strip()
            auth_bearer_client_id = str(values.get("auth_bearer_client_id") or "").strip()
            auth_bearer_client_secret = str(
                values.get("auth_bearer_client_secret") or ""
            ).strip()

            shared_missing: list[str] = []
            if not auth_bearer_issuer:
                shared_missing.append("AUTH_BEARER_ISSUER")
            if not auth_bearer_audience:
                shared_missing.append("AUTH_BEARER_AUDIENCE")

            if not auth_bearer_jwks_url and not auth_bearer_introspection_url:
                raise ValueError(
                    "AUTH_BEARER_ENABLED=true in non-local environments requires one validation mode: set AUTH_BEARER_JWKS_URL for JWKS validation or AUTH_BEARER_INTROSPECTION_URL for introspection validation."
                )

            if auth_bearer_jwks_url and shared_missing:
                raise ValueError(
                    "JWKS bearer validation is incomplete. Missing required settings: "
                    + ", ".join(shared_missing)
                )

            if auth_bearer_introspection_url:
                introspection_missing = list(shared_missing)
                if auth_bearer_client_id and not auth_bearer_client_secret:
                    introspection_missing.append("AUTH_BEARER_CLIENT_SECRET")
                if auth_bearer_client_secret and not auth_bearer_client_id:
                    introspection_missing.append("AUTH_BEARER_CLIENT_ID")
                if introspection_missing:
                    raise ValueError(
                        "Introspection bearer validation is incomplete. Missing required settings: "
                        + ", ".join(introspection_missing)
                    )

        if hsts_enabled and not enforce_https:
            raise ValueError(
                "TRANSPORT_HSTS_ENABLED=true requires TRANSPORT_ENFORCE_HTTPS=true."
            )

        if require_bounded and not trusted_proxy_enabled:
            raise ValueError(
                "TRANSPORT_REQUIRE_TRUSTED_PROXY_SOURCES=true requires TRUSTED_PROXY_ENABLED=true."
            )

        canonical_tiers = {"default", "read", "write", "analytics", "internal"}
        custom_tiers = set((values.get("rate_limit_tier_limits") or {}).keys())
        supported_tiers = canonical_tiers | custom_tiers
        for mapping_name in ("rate_limit_route_tiers", "rate_limit_role_tiers"):
            mapping = values.get(mapping_name) or {}
            invalid = sorted(
                {tier for tier in mapping.values() if tier not in supported_tiers}
            )
            if invalid:
                raise ValueError(
                    f"{mapping_name} contains invalid tier names: {', '.join(invalid)}"
                )

        tracing = values.get("tracing")
        project_service_name = str(values.get("project_service_name", "")).strip()
        if tracing is not None and project_service_name:
            if not str(getattr(tracing, "service_name", "")).strip():
                tracing.service_name = project_service_name
            values["tracing"] = tracing

        return values

    @validator("readiness_downstream_endpoints", pre=True, allow_reuse=True)
    # Normalize READINESS_DOWNSTREAM_ENDPOINTS into a List[str] of URLs/hostnames.
    # Accepts None (→ []), a comma‑separated string, or a prebuilt list.
    # This is used by the readiness/health logic to check downstream services listed in settings.
    def parse_downstream_endpoints(cls, value: str | List[str] | None) -> List[str]:
        # parse_env_var is overridden so certain fields (including readiness_downstream_endpoints)
        # get the raw env value for their custom validators instead of being pre-parsed by Pydantic.
        if value is None:
            return []
        if isinstance(value, str):
            return [v.strip() for v in value.split(",") if v.strip()]
        return value

    @validator(
        "cors_allowed_origins",
        "cors_allow_methods",
        "cors_allow_headers",
        "trusted_proxy_sources",
        "api_allowed_cidrs",
        pre=True,
        allow_reuse=True,
    )
    def parse_csv_list_fields(cls, value: str | List[str] | None) -> List[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return [str(item).strip() for item in value if str(item).strip()]

    @validator("trusted_proxy_sources", allow_reuse=True)
    def normalize_trusted_proxy_sources(cls, value: List[str]) -> List[str]:
        normalized_sources: List[str] = []
        validation_errors: List[str] = []

        for raw_source in value:
            source = raw_source.strip()
            if not source:
                continue
            try:
                if "/" in source:
                    trusted_network = ipaddress.ip_network(source, strict=True)
                else:
                    trusted_ip = ipaddress.ip_address(source)
                    trusted_network = ipaddress.ip_network(
                        f"{trusted_ip}/{trusted_ip.max_prefixlen}", strict=True
                    )
            except ValueError as exc:
                validation_errors.append(f"'{source}' ({exc})")
                continue

            normalized_sources.append(trusted_network.with_prefixlen)

        if validation_errors:
            raise ValueError(
                "TRUSTED_PROXY_SOURCES entries must be valid IP addresses or CIDR blocks. "
                "Use values like '10.0.0.10', '10.0.0.0/24', '2001:db8::1', or '2001:db8::/64'. "
                "Invalid entries: "
                + ", ".join(validation_errors)
            )

        return normalized_sources

    @validator("api_allowed_cidrs", allow_reuse=True)
    def normalize_api_allowed_cidrs(cls, value: List[str]) -> List[str]:
        normalized_cidrs: List[str] = []
        validation_errors: List[str] = []

        for raw_cidr in value:
            cidr = raw_cidr.strip()
            if not cidr:
                continue
            try:
                network = ipaddress.ip_network(cidr, strict=True)
            except ValueError as exc:
                validation_errors.append(f"'{cidr}' ({exc})")
                continue
            normalized_cidrs.append(network.with_prefixlen)

        if validation_errors:
            raise ValueError(
                "API_ALLOWED_CIDRS entries must be valid CIDR blocks. "
                "Use values like '192.168.20.0/24' or '203.0.113.10/32'. "
                "Invalid entries: "
                + ", ".join(validation_errors)
            )

        return normalized_cidrs

    @validator("cors_allowed_origins", allow_reuse=True)
    def reject_wildcard_cors_origins(cls, value: List[str]) -> List[str]:
        disallowed = [origin for origin in value if "*" in origin]
        if disallowed:
            raise ValueError(
                "CORS_ALLOWED_ORIGINS must not contain wildcard origins for protected API routes."
            )
        return value

    @validator("rate_limit_redis_ttl_seconds", always=True, allow_reuse=True)
    def ensure_redis_ttl_covers_window(
        cls, value: int, values: Dict[str, object]
    ) -> int:
        window = values.get("rate_limit_window_seconds")
        if isinstance(window, int):
            return max(value, window)
        return value

    @validator("database_url", always=True, allow_reuse=True)
    def require_database_url_outside_local(
        cls, value: str | None, values: Dict[str, object]
    ) -> str:
        if value:
            return value

        current_env = str(values.get("env", "production")).lower()
        if current_env == "local":
            database_name = str(values.get("project_database_name", LOCAL_DEVELOPMENT_DB_NAME))
            return local_development_database_dsn(database_name)

        raise ValueError("DATABASE_URL is required when ENV is not 'local'.")

    @validator("env", pre=True, always=True, allow_reuse=True)
    def validate_environment(cls, value: str | None) -> str:
        allowed = {"local", "dev", "staging", "production"}
        if value is None:
            raise ValueError(
                "ENV must be explicitly set to one of: local, dev, staging, production."
            )
        normalized = str(value).strip().lower()
        if not normalized:
            raise ValueError("ENV must not be empty.")
        if normalized not in allowed:
            raise ValueError(f"ENV must be one of: {', '.join(sorted(allowed))}.")
        return normalized

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        env_nested_delimiter = "__"

        @classmethod
        def parse_env_var(cls, field_name, raw_value):
            if field_name in {
                "api_keys",
                "api_key_hashes",
                "api_role_scopes",
                "readiness_downstream_endpoints",
                "cors_allowed_origins",
                "cors_allow_methods",
                "cors_allow_headers",
                "trusted_proxy_sources",
        "api_allowed_cidrs",
                "rate_limit_tier_limits",
                "rate_limit_route_tiers",
                "rate_limit_role_tiers",
            }:
                return raw_value
            if field_name == "histogram_boundaries_ms":
                try:
                    return super().parse_env_var(field_name, raw_value)
                except Exception:
                    return raw_value
            return BaseSettings.Config.parse_env_var(field_name, raw_value)  # type: ignore[attr-defined]


# This is the primary application configuration class. It aggregates all top-level settings, including nested config objects.
# app/main.py reads to setings for API metadat, rate limits, pagination, migrations, readiness checks, tracing metrics
# app/auth.py APIKeyStore takes Settings and uses key/scopes settings for authentication and rotation
# app/observability.py TracingConfig and MetricsConfig are consumed to configure OTEL exporters/samplers.
# app/database.py settings.database_url, raw_schema, analytics_schema used to construct the global DB client and migration configuration.

settings = (
    Settings()
)  # we create the setting class which gets imported into the rest of the api at relevant points

__all__ = [
    "InventoryLevelsPaginationConfig",
    "LOCAL_DEVELOPMENT_DB_HOST",
    "LOCAL_DEVELOPMENT_DB_NAME",
    "LOCAL_DEVELOPMENT_DB_PASSWORD",
    "LOCAL_DEVELOPMENT_DB_PORT",
    "LOCAL_DEVELOPMENT_DB_USER",
    "MetricsConfig",
    "PaginationConfig",
    "Settings",
    "local_development_database_dsn",
    "TracingConfig",
    "settings",
]
