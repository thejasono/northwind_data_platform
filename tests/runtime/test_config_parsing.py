import importlib

import pytest
from pydantic import ValidationError


LOCAL_TEST_DATABASE_NAME = "northwind_test_db"
LOCAL_TEST_DSN = (
    "postgresql://postgres:local-dev-postgres-password@127.0.0.1:55432/"
    f"{LOCAL_TEST_DATABASE_NAME}"
)


def _reload_settings(monkeypatch, **env_vars):
    keys = [
        "API_KEYS",
        "API_KEY_HASHES",
        "READINESS_DOWNSTREAM_ENDPOINTS",
        "METRICS_HISTOGRAM_BOUNDARIES_MS",
        "DATABASE_URL",
        "ENV",
        "IDEMPOTENCY_ENABLED",
        "IDEMPOTENCY_ENFORCE",
    ]
    for key in keys:
        monkeypatch.delenv(key, raising=False)
    for key, value in env_vars.items():
        monkeypatch.setenv(key, value)

    if "DATABASE_URL" not in env_vars:
        monkeypatch.setenv(
            "DATABASE_URL",
            LOCAL_TEST_DSN,
        )
    if "ENV" not in env_vars:
        monkeypatch.setenv("ENV", "local")
    monkeypatch.setenv("PROJECT_DATABASE_NAME", LOCAL_TEST_DATABASE_NAME)

    import app.core.config as app_config

    importlib.reload(app_config)
    return app_config.settings


def test_api_keys_accepts_json_list(monkeypatch):
    settings = _reload_settings(monkeypatch, API_KEYS='["key-one", "key-two"]')

    assert settings.api_keys == {"key-one": "read", "key-two": "read"}


def test_api_keys_accepts_comma_separated(monkeypatch):
    settings = _reload_settings(monkeypatch, API_KEYS="key-one, key-two")

    assert settings.api_keys == {"key-one": "read", "key-two": "read"}


def test_api_keys_accept_roles_from_colon_delimited(monkeypatch):
    settings = _reload_settings(monkeypatch, API_KEYS="alpha:admin, beta:read, gamma")

    assert settings.api_keys == {"alpha": "admin", "beta": "read", "gamma": "read"}


def test_api_key_hashes_accept_roles_from_colon_delimited(monkeypatch):
    settings = _reload_settings(monkeypatch, API_KEY_HASHES="hash-one:admin, hash-two")

    assert settings.api_key_hashes == {"hash-one": "admin", "hash-two": "read"}


def test_readiness_downstream_endpoints_parse(monkeypatch):
    settings = _reload_settings(
        monkeypatch,
        READINESS_DOWNSTREAM_ENDPOINTS="https://a.example.com , https://b.example.com",
    )

    assert settings.readiness_downstream_endpoints == [
        "https://a.example.com",
        "https://b.example.com",
    ]


@pytest.mark.parametrize(
    "raw_value,expected",
    [
        ("1, 2.5, 10", [1.0, 2.5, 10.0]),
        ("[1, 2, 3]", [1.0, 2.0, 3.0]),
    ],
)
def test_histogram_boundaries_parse(monkeypatch, raw_value, expected):
    from pydantic import BaseSettings, Field, validator

    from app.core.config import MetricsConfig, Settings

    class HistogramSettings(BaseSettings):
        histogram_boundaries_ms: list[float] = Field(
            default_factory=list, env="METRICS_HISTOGRAM_BOUNDARIES_MS"
        )

        _parse_histogram_boundaries = validator(
            "histogram_boundaries_ms", pre=True, allow_reuse=True
        )(MetricsConfig.parse_histogram_boundaries)

        class Config(Settings.Config):
            pass

    monkeypatch.delenv("METRICS_HISTOGRAM_BOUNDARIES_MS", raising=False)
    monkeypatch.setenv("METRICS_HISTOGRAM_BOUNDARIES_MS", raw_value)

    settings = HistogramSettings()

    assert settings.histogram_boundaries_ms == expected


def test_metrics_exporter_defaults_to_otlp_when_unset(monkeypatch):
    monkeypatch.delenv("METRICS_EXPORTER", raising=False)
    from app.core.config import MetricsConfig

    config = MetricsConfig(_env_file=None)

    assert config.exporter == "otlp"


def test_metrics_exporter_whitespace_normalizes_to_otlp(monkeypatch):
    monkeypatch.setenv("METRICS_EXPORTER", "   ")
    from app.core.config import MetricsConfig

    config = MetricsConfig(_env_file=None)

    assert config.exporter == "otlp"


def test_settings_fail_when_env_missing_with_env_file_disabled(monkeypatch):
    for key in ["DATABASE_URL", "ENV", "IDEMPOTENCY_ENABLED", "IDEMPOTENCY_ENFORCE"]:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv(
        "DATABASE_URL", LOCAL_TEST_DSN
    )

    from app.core.config import Settings

    with pytest.raises(ValidationError, match="field required"):
        Settings(_env_file=None)


def test_settings_missing_env_does_not_fallback_to_local_dotenv(monkeypatch, tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text("ENV=local\n", encoding="utf-8")

    for key in ["DATABASE_URL", "ENV", "IDEMPOTENCY_ENABLED", "IDEMPOTENCY_ENFORCE"]:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv(
        "DATABASE_URL", LOCAL_TEST_DSN
    )

    from app.core.config import Settings

    with pytest.raises(ValidationError, match="field required"):
        Settings(_env_file=None)

    parsed = Settings(_env_file=dotenv)
    assert parsed.env == "local"


def test_settings_require_key_source_outside_local(monkeypatch):
    monkeypatch.setenv(
        "DATABASE_URL", LOCAL_TEST_DSN
    )
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "true")
    monkeypatch.setenv("TRANSPORT_ENFORCE_HTTPS", "true")
    monkeypatch.setenv("TRANSPORT_HSTS_ENABLED", "true")
    monkeypatch.setenv("API_KEYS", "")
    monkeypatch.setenv("API_KEY_HASHES", "")
    monkeypatch.setenv("API_KEY_SECRET_PATH", "")
    monkeypatch.setenv("API_KEY_TABLE", "")

    from app.core.config import Settings

    with pytest.raises(ValidationError, match="at least one API key source"):
        Settings(_env_file=None)


def test_settings_require_role_scopes_for_plain_or_hashed_key_roles(monkeypatch):
    monkeypatch.setenv(
        "DATABASE_URL", LOCAL_TEST_DSN
    )
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "true")
    monkeypatch.setenv("TRANSPORT_ENFORCE_HTTPS", "true")
    monkeypatch.setenv("TRANSPORT_HSTS_ENABLED", "true")
    monkeypatch.setenv("REQUEST_SIZE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "redis")
    monkeypatch.setenv("RATE_LIMIT_REDIS_DSN", "redis://localhost:6379/0")

    from app.core.config import Settings

    with pytest.raises(ValidationError, match="API_ROLE_SCOPES must be configured"):
        Settings(
            _env_file=None,
            api_keys={"plain-key": "admin"},
            api_role_scopes={},
        )

    with pytest.raises(
        ValidationError, match="missing entries for configured API key roles"
    ):
        Settings(
            _env_file=None,
            api_key_hashes={"hash": "admin"},
            api_role_scopes={"read": ["read"]},
        )


def test_settings_fail_without_database_url_outside_local(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "true")

    from app.core.config import Settings

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.mark.parametrize("env_value", ["", "qa", "sandbox"])
def test_settings_fail_for_empty_or_unknown_env(monkeypatch, env_value):
    monkeypatch.setenv(
        "DATABASE_URL", LOCAL_TEST_DSN
    )
    monkeypatch.setenv("ENV", env_value)

    from app.core.config import Settings

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_settings_fail_when_trusted_proxy_requires_bounded_sources(monkeypatch):
    monkeypatch.setenv(
        "DATABASE_URL", LOCAL_TEST_DSN
    )
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "true")
    monkeypatch.setenv("TRUSTED_PROXY_ENABLED", "true")
    monkeypatch.setenv("TRANSPORT_REQUIRE_TRUSTED_PROXY_SOURCES", "true")
    monkeypatch.setenv("TRUSTED_PROXY_SOURCES", "")
    monkeypatch.setenv("API_ROLE_SCOPES", '{"admin": ["read", "write"], "read": ["read"]}')
    monkeypatch.setenv("REQUEST_SIZE_LIMIT_ENABLED", "true")

    from app.core.config import Settings

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_settings_fail_for_invalid_rate_limit_tier_mapping(monkeypatch):
    monkeypatch.setenv(
        "DATABASE_URL", LOCAL_TEST_DSN
    )
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "true")

    from app.core.config import Settings

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            rate_limit_route_tiers={"GET /api/v1/orders": "unknown-tier"},
        )


@pytest.mark.parametrize(
    "env_vars",
    [
        {
            "ENV": "production",
            "IDEMPOTENCY_ENABLED": "false",
            "IDEMPOTENCY_ENFORCE": "true",
        },
        {
            "ENV": "production",
            "IDEMPOTENCY_ENABLED": "true",
            "IDEMPOTENCY_ENFORCE": "false",
        },
    ],
)
def test_settings_require_strict_idempotency_outside_local(monkeypatch, env_vars):
    from app.core.config import Settings

    for key in ["DATABASE_URL", "ENV", "IDEMPOTENCY_ENABLED", "IDEMPOTENCY_ENFORCE"]:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv(
        "DATABASE_URL", LOCAL_TEST_DSN
    )
    for k, v in env_vars.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("API_ROLE_SCOPES", '{"admin": ["read", "write"], "read": ["read"]}')

    with pytest.raises(
        ValidationError, match="IDEMPOTENCY_ENABLED=true and IDEMPOTENCY_ENFORCE=true"
    ):
        Settings(_env_file=None)


def test_settings_allow_non_strict_idempotency_in_local(monkeypatch):
    from app.core.config import Settings

    monkeypatch.setenv("ENV", "local")
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "false")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "false")

    parsed = Settings(_env_file=None)

    assert parsed.env == "local"
    assert parsed.idempotency_enabled is False
    assert parsed.idempotency_enforce is False


def test_settings_require_https_in_staging_and_production(monkeypatch):
    monkeypatch.setenv(
        "DATABASE_URL", LOCAL_TEST_DSN
    )
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "true")
    monkeypatch.setenv("TRANSPORT_ENFORCE_HTTPS", "false")
    monkeypatch.setenv("API_ROLE_SCOPES", '{"admin": ["read", "write"], "read": ["read"]}')
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "redis")
    monkeypatch.setenv("RATE_LIMIT_REDIS_DSN", "redis://localhost:6379/0")
    monkeypatch.setenv("REQUEST_SIZE_LIMIT_ENABLED", "true")

    from app.core.config import Settings

    with pytest.raises(ValidationError, match="TRANSPORT_ENFORCE_HTTPS=true"):
        Settings(_env_file=None)


def test_settings_require_hsts_in_non_local_without_waiver(monkeypatch):
    monkeypatch.setenv(
        "DATABASE_URL", LOCAL_TEST_DSN
    )
    monkeypatch.setenv("ENV", "dev")
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "true")
    monkeypatch.setenv("TRANSPORT_HSTS_ENABLED", "false")
    monkeypatch.setenv("TRANSPORT_HSTS_WAIVED", "false")
    monkeypatch.setenv("API_ROLE_SCOPES", '{"admin": ["read", "write"], "read": ["read"]}')
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "redis")
    monkeypatch.setenv("RATE_LIMIT_REDIS_DSN", "redis://localhost:6379/0")
    monkeypatch.setenv("REQUEST_SIZE_LIMIT_ENABLED", "true")

    from app.core.config import Settings

    with pytest.raises(ValidationError, match="TRANSPORT_HSTS_ENABLED=true"):
        Settings(_env_file=None)


def test_settings_allow_hsts_waiver_in_non_local(monkeypatch):
    monkeypatch.setenv(
        "DATABASE_URL", LOCAL_TEST_DSN
    )
    monkeypatch.setenv("ENV", "dev")
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "true")
    monkeypatch.setenv("TRANSPORT_ENFORCE_HTTPS", "true")
    monkeypatch.setenv("TRANSPORT_HSTS_ENABLED", "false")
    monkeypatch.setenv("TRANSPORT_HSTS_WAIVED", "true")
    monkeypatch.setenv("API_ROLE_SCOPES", '{"admin": ["read", "write"], "read": ["read"]}')
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "redis")
    monkeypatch.setenv("RATE_LIMIT_REDIS_DSN", "redis://localhost:6379/0")
    monkeypatch.setenv("REQUEST_SIZE_LIMIT_ENABLED", "true")

    from app.core.config import Settings

    parsed = Settings(_env_file=None)
    assert parsed.transport_hsts_waived is True


def test_settings_require_trusted_proxy_sources_when_enabled(monkeypatch):
    monkeypatch.setenv(
        "DATABASE_URL", LOCAL_TEST_DSN
    )
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "true")
    monkeypatch.setenv("TRANSPORT_ENFORCE_HTTPS", "true")
    monkeypatch.setenv("TRANSPORT_HSTS_ENABLED", "true")
    monkeypatch.setenv("TRUSTED_PROXY_ENABLED", "true")
    monkeypatch.setenv("TRUSTED_PROXY_SOURCES", "")
    monkeypatch.setenv("API_ROLE_SCOPES", '{"admin": ["read", "write"], "read": ["read"]}')
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "redis")
    monkeypatch.setenv("RATE_LIMIT_REDIS_DSN", "redis://localhost:6379/0")
    monkeypatch.setenv("REQUEST_SIZE_LIMIT_ENABLED", "true")

    from app.core.config import Settings

    with pytest.raises(ValidationError, match="TRUSTED_PROXY_SOURCES must be set"):
        Settings(_env_file=None)


def test_local_database_url_uses_project_database_name(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("ENV", "local")
    monkeypatch.setenv("PROJECT_DATABASE_NAME", "northwind")

    from app.core.config import Settings

    parsed = Settings(_env_file=None)

    assert (
        parsed.database_url
        == "postgresql://postgres:local-dev-postgres-password@127.0.0.1:55432/northwind"
    )


def test_project_service_name_backfills_tracing_service_name(monkeypatch):
    monkeypatch.setenv("ENV", "local")
    monkeypatch.setenv(
        "DATABASE_URL", LOCAL_TEST_DSN
    )
    monkeypatch.delenv("SERVICE_NAME", raising=False)
    monkeypatch.setenv("PROJECT_SERVICE_NAME", "template-service")

    from app.core.config import Settings

    parsed = Settings(_env_file=None)

    assert parsed.project_service_name == "template-service"
    assert parsed.tracing.service_name == "template-service"


@pytest.mark.parametrize("env_value", ["dev", "staging", "production"])
def test_settings_reject_memory_rate_limit_backend_in_non_local(monkeypatch, env_value):
    monkeypatch.setenv(
        "DATABASE_URL", LOCAL_TEST_DSN
    )
    monkeypatch.setenv("ENV", env_value)
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "true")
    monkeypatch.setenv("TRANSPORT_ENFORCE_HTTPS", "true")
    monkeypatch.setenv("TRANSPORT_HSTS_ENABLED", "true")
    monkeypatch.setenv("API_ROLE_SCOPES", '{"admin": ["read", "write"], "read": ["read"]}')
    monkeypatch.setenv("REQUEST_SIZE_LIMIT_ENABLED", "true")

    from app.core.config import Settings

    with pytest.raises(ValidationError, match="RATE_LIMIT_BACKEND must be set to 'redis'"):
        Settings(_env_file=None, api_keys={"plain": "read"}, rate_limit_backend="memory")


def test_settings_require_redis_dsn_when_redis_backend_is_enabled(monkeypatch):
    monkeypatch.setenv(
        "DATABASE_URL", LOCAL_TEST_DSN
    )
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "true")
    monkeypatch.setenv("TRANSPORT_ENFORCE_HTTPS", "true")
    monkeypatch.setenv("TRANSPORT_HSTS_ENABLED", "true")
    monkeypatch.setenv("API_ROLE_SCOPES", '{"admin": ["read", "write"], "read": ["read"]}')
    monkeypatch.setenv("REQUEST_SIZE_LIMIT_ENABLED", "true")

    from app.core.config import Settings

    with pytest.raises(ValidationError, match="RATE_LIMIT_REDIS_DSN is required"):
        Settings(
            _env_file=None,
            api_keys={"plain": "read"},
            rate_limit_backend="redis",
            rate_limit_redis_dsn="",
        )


def test_settings_reject_sample_api_keys_outside_local(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", LOCAL_TEST_DSN)
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "true")
    monkeypatch.setenv("TRANSPORT_ENFORCE_HTTPS", "true")
    monkeypatch.setenv("TRANSPORT_HSTS_ENABLED", "true")
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "redis")
    monkeypatch.setenv("RATE_LIMIT_REDIS_DSN", "redis://localhost:6379/0")
    monkeypatch.setenv("API_KEYS", "local-dev-api-key:admin")
    monkeypatch.setenv("API_ROLE_SCOPES", '{"admin": ["read", "write"]}')
    monkeypatch.setenv("REQUEST_SIZE_LIMIT_ENABLED", "true")

    from app.core.config import Settings

    with pytest.raises(ValidationError, match="Sample API keys are not allowed"):
        Settings(_env_file=None)


def test_settings_warn_on_sample_api_keys_in_local(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", LOCAL_TEST_DSN)
    monkeypatch.setenv("ENV", "local")
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "true")
    monkeypatch.setenv("API_KEYS", "local-dev-api-key:admin")

    from app.core.config import Settings

    with pytest.warns(RuntimeWarning, match="Using sample API key values"):
        Settings(_env_file=None)


def _set_non_local_security_baseline(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", LOCAL_TEST_DSN)
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "true")
    monkeypatch.setenv("TRANSPORT_ENFORCE_HTTPS", "true")
    monkeypatch.setenv("TRANSPORT_HSTS_ENABLED", "true")
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "redis")
    monkeypatch.setenv("RATE_LIMIT_REDIS_DSN", "redis://localhost:6379/0")
    monkeypatch.setenv("API_KEYS", "prod-key:admin")
    monkeypatch.setenv("API_ROLE_SCOPES", '{"admin": ["read", "write"]}')
    monkeypatch.setenv("REQUEST_SIZE_LIMIT_ENABLED", "true")


def test_settings_require_bearer_validation_mode_in_non_local(monkeypatch):
    _set_non_local_security_baseline(monkeypatch)
    from app.core.config import Settings

    monkeypatch.setenv("AUTH_BEARER_ENABLED", "true")
    monkeypatch.delenv("AUTH_BEARER_JWKS_URL", raising=False)
    monkeypatch.delenv("AUTH_BEARER_INTROSPECTION_URL", raising=False)

    with pytest.raises(ValidationError, match="requires one validation mode"):
        Settings(_env_file=None)


def test_settings_require_complete_jwks_bearer_validation_in_non_local(monkeypatch):
    _set_non_local_security_baseline(monkeypatch)
    from app.core.config import Settings

    monkeypatch.setenv("AUTH_BEARER_ENABLED", "true")
    monkeypatch.setenv("AUTH_BEARER_JWKS_URL", "https://idp.example.com/.well-known/jwks.json")
    monkeypatch.delenv("AUTH_BEARER_ISSUER", raising=False)
    monkeypatch.delenv("AUTH_BEARER_AUDIENCE", raising=False)

    with pytest.raises(
        ValidationError,
        match="JWKS bearer validation is incomplete. Missing required settings: AUTH_BEARER_ISSUER, AUTH_BEARER_AUDIENCE",
    ):
        Settings(_env_file=None)


def test_settings_require_complete_introspection_bearer_validation_in_non_local(monkeypatch):
    _set_non_local_security_baseline(monkeypatch)
    from app.core.config import Settings

    monkeypatch.setenv("AUTH_BEARER_ENABLED", "true")
    monkeypatch.setenv("AUTH_BEARER_INTROSPECTION_URL", "https://idp.example.com/introspect")
    monkeypatch.setenv("AUTH_BEARER_ISSUER", "https://idp.example.com/")
    monkeypatch.setenv("AUTH_BEARER_AUDIENCE", "api://northwind")
    monkeypatch.setenv("AUTH_BEARER_CLIENT_ID", "svc-client")
    monkeypatch.delenv("AUTH_BEARER_CLIENT_SECRET", raising=False)

    with pytest.raises(
        ValidationError,
        match="Introspection bearer validation is incomplete. Missing required settings: AUTH_BEARER_CLIENT_SECRET",
    ):
        Settings(_env_file=None)


@pytest.mark.parametrize(
    "raw_value,expected",
    [
        ('{"alpha":" admin ", " beta ":"read"}', {"alpha": "admin", "beta": "read"}),
        ('[" alpha ", "", "beta"]', {"alpha": "read", "beta": "read"}),
        ("alpha:admin, beta:read, gamma", {"alpha": "admin", "beta": "read", "gamma": "read"}),
        ({" alpha ": " admin ", "": "ignored"}, {"alpha": "admin"}),
        ([" alpha ", "", "beta"], {"alpha": "read", "beta": "read"}),
        (None, {}),
    ],
)
def test_api_key_parsers_remain_in_lockstep(raw_value, expected):
    from app.core.config import Settings

    parsed_keys = Settings.parse_api_keys(raw_value)
    parsed_hashes = Settings.parse_api_key_hashes(raw_value)

    assert parsed_keys == expected
    assert parsed_hashes == expected


def test_settings_require_api_allowed_cidrs_when_api_cidr_enforcement_enabled(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", LOCAL_TEST_DSN)
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "true")
    monkeypatch.setenv("TRANSPORT_ENFORCE_HTTPS", "true")
    monkeypatch.setenv("TRANSPORT_HSTS_ENABLED", "true")
    monkeypatch.setenv("REQUEST_SIZE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("API_CLIENT_CIDR_ENFORCE_ENABLED", "true")
    monkeypatch.setenv("API_ALLOWED_CIDRS", "")
    monkeypatch.setenv("API_ROLE_SCOPES", '{"admin": ["read", "write"], "read": ["read"]}')
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "redis")
    monkeypatch.setenv("RATE_LIMIT_REDIS_DSN", "redis://localhost:6379/0")
    monkeypatch.setenv("REQUEST_SIZE_LIMIT_ENABLED", "true")

    from app.core.config import Settings

    with pytest.raises(
        ValidationError,
        match="API_CLIENT_CIDR_ENFORCE_ENABLED=true requires non-empty API_ALLOWED_CIDRS",
    ):
        Settings(_env_file=None)


def test_settings_reject_invalid_api_allowed_cidrs(monkeypatch):
    monkeypatch.setenv("ENV", "local")
    monkeypatch.setenv("DATABASE_URL", LOCAL_TEST_DSN)
    monkeypatch.setenv("API_ALLOWED_CIDRS", "not-a-cidr")

    from app.core.config import Settings

    with pytest.raises(ValidationError, match="API_ALLOWED_CIDRS entries must be valid CIDR blocks"):
        Settings(_env_file=None)
