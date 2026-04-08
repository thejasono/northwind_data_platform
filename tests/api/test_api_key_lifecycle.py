from __future__ import annotations

import hashlib
import json

from app.auth.store import APIKeyStore
from app.core.config import Settings
from app.observability.security_audit import EventType


def _settings(**overrides):
    base = dict(
        api_keys={},
        api_key_hashes={},
        api_role_scopes={"admin": ["read", "write"], "read-only": ["read"]},
        api_key_reload_seconds=1.0,
    )
    base.update(overrides)
    return Settings(**base)


def test_key_revocation_is_enforced_after_reload_window(monkeypatch):
    settings = _settings(
        api_keys={"active-key": "admin", "survivor-key": "admin"},
        api_key_reload_seconds=0.5,
    )
    store = APIKeyStore(settings)
    now = [0.0]
    monkeypatch.setattr("app.auth.store.time.monotonic", lambda: now[0])

    events: list[tuple[EventType, dict]] = []
    monkeypatch.setattr(
        "app.auth.store.emit_security_audit_event",
        lambda event_type, **fields: events.append((event_type, fields)),
    )

    assert store.authenticate("active-key") is not None

    monkeypatch.setattr(store.settings, "api_keys", {"survivor-key": "admin"})
    now[0] = 0.2
    assert store.authenticate("active-key") is not None

    now[0] = 1.0
    assert store.authenticate("active-key") is None
    assert any(
        event_type == EventType.API_KEY_REVOCATION_EFFECTIVE
        and fields.get("revoked_total_count") == 1
        for event_type, fields in events
    )


def test_secret_file_rotation_without_restart_and_stale_rejection_window(
    monkeypatch, tmp_path
):
    secret_file = tmp_path / "api_keys.json"
    secret_file.write_text(json.dumps({"keys": {"old-key": "read"}}))

    now = {"value": 10.0}
    monkeypatch.setattr("app.auth.store.time.monotonic", lambda: now["value"])

    settings = Settings(
        api_keys={},
        api_key_hashes={},
        api_key_secret_path=str(secret_file),
        api_key_table=None,
        api_key_reload_seconds=5,
        api_role_scopes={"read": ["read"]},
    )
    store = APIKeyStore(settings)

    assert store.authenticate("old-key") is not None
    assert store.authenticate("new-key") is None

    secret_file.write_text(json.dumps({"keys": {"new-key": "read"}}))

    now["value"] = 12.0
    assert store.authenticate("old-key") is not None
    assert store.authenticate("new-key") is None

    now["value"] = 16.0
    assert store.authenticate("old-key") is None
    assert store.authenticate("new-key") is not None


def test_hashed_env_key_source_authenticates_without_plaintext_key():
    digest = hashlib.sha256("hashed-live-key".encode("utf-8")).hexdigest()
    settings = Settings(
        api_keys={},
        api_key_hashes={digest: "read"},
        api_key_secret_path=None,
        api_key_table=None,
        api_role_scopes={"read": ["read"]},
    )
    store = APIKeyStore(settings)

    assert store.authenticate("hashed-live-key") is not None
    assert store.authenticate("wrong-key") is None


def test_stale_cache_reused_when_secret_refresh_fails(monkeypatch):
    settings = _settings(
        api_key_secret_path="/secrets/api-keys.json", api_key_reload_seconds=0.1
    )
    store = APIKeyStore(settings)
    now = [0.0]
    monkeypatch.setattr("app.auth.store.time.monotonic", lambda: now[0])

    refresh_states = [
        ({"cached-key": "admin"}, {}, True, None),
        ({}, {}, False, "secret-unavailable"),
    ]
    monkeypatch.setattr(
        store, "_load_from_secret_manager", lambda: refresh_states.pop(0)
    )
    monkeypatch.setattr(store, "_load_from_database", lambda: ({}, True, None))

    events: list[tuple[EventType, dict]] = []
    monkeypatch.setattr(
        "app.auth.store.emit_security_audit_event",
        lambda event_type, **fields: events.append((event_type, fields)),
    )

    assert store.authenticate("cached-key") is not None

    now[0] = 1.0
    assert store.authenticate("cached-key") is not None

    degraded_events = [
        event for event in events if event[0] == EventType.API_KEY_CACHE_REFRESH
    ]
    assert degraded_events
    assert degraded_events[-1][1]["outcome"] == "degraded"
    assert degraded_events[-1][1]["cache_reused"] is True


def test_stale_cache_reused_when_db_refresh_fails(monkeypatch):
    hashed = hashlib.sha256("db-key".encode("utf-8")).hexdigest()
    settings = _settings(api_key_table="security.api_keys", api_key_reload_seconds=0.1)
    store = APIKeyStore(settings)
    now = [0.0]
    monkeypatch.setattr("app.auth.store.time.monotonic", lambda: now[0])

    db_states = [
        ({hashed: "admin"}, True, None),
        ({}, False, "db-unavailable"),
    ]
    monkeypatch.setattr(
        store, "_load_from_secret_manager", lambda: ({}, {}, True, None)
    )
    monkeypatch.setattr(store, "_load_from_database", lambda: db_states.pop(0))

    assert store.authenticate("db-key") is not None

    now[0] = 1.0
    assert store.authenticate("db-key") is not None


def test_mixed_source_precedence_prefers_plain_mapping_and_scopes(monkeypatch):
    shared_key = "mixed-key"
    shared_digest = hashlib.sha256(shared_key.encode("utf-8")).hexdigest()
    settings = _settings(
        api_keys={shared_key: "read-only"},
        api_key_hashes={shared_digest: "admin"},
    )
    store = APIKeyStore(settings)

    monkeypatch.setattr(
        store, "_load_from_secret_manager", lambda: ({}, {}, True, None)
    )
    monkeypatch.setattr(
        store, "_load_from_database", lambda: ({shared_digest: "admin"}, True, None)
    )

    context = store.authenticate(shared_key)

    assert context is not None
    assert context.role == "read-only"
    assert context.scopes == {"read"}


def test_rotation_and_degraded_refresh_events_emitted(monkeypatch):
    settings = _settings(
        api_key_secret_path="/secrets/api-keys.json", api_key_reload_seconds=0.1
    )
    store = APIKeyStore(settings)
    now = [0.0]
    monkeypatch.setattr("app.auth.store.time.monotonic", lambda: now[0])

    secret_states = [
        ({"old-key": "admin"}, {}, True, None),
        ({"new-key": "admin"}, {}, True, None),
        ({}, {}, False, "secret-unavailable"),
    ]
    monkeypatch.setattr(
        store, "_load_from_secret_manager", lambda: secret_states.pop(0)
    )
    monkeypatch.setattr(store, "_load_from_database", lambda: ({}, True, None))

    events: list[tuple[EventType, dict]] = []
    monkeypatch.setattr(
        "app.auth.store.emit_security_audit_event",
        lambda event_type, **fields: events.append((event_type, fields)),
    )

    assert store.authenticate("old-key") is not None

    now[0] = 1.0
    assert store.authenticate("new-key") is not None

    now[0] = 2.0
    assert store.authenticate("new-key") is not None

    event_types = [event_type for event_type, _ in events]
    assert EventType.KEY_STORE_ROTATION in event_types
    assert EventType.API_KEY_CACHE_REFRESH in event_types
    assert any(
        event_type == EventType.API_KEY_CACHE_REFRESH
        and fields.get("outcome") == "degraded"
        for event_type, fields in events
    )


def test_revoked_key_remains_temporarily_valid_when_refresh_partially_fails(
    monkeypatch,
):
    settings = _settings(
        api_key_secret_path="/secrets/api-keys.json",
        api_key_reload_seconds=0.1,
    )
    store = APIKeyStore(settings)
    now = [0.0]
    monkeypatch.setattr("app.auth.store.time.monotonic", lambda: now[0])

    refresh_states = [
        ({"revoked-key": "admin"}, {}, True, None),
        ({}, {}, False, "secret-unavailable"),
    ]
    monkeypatch.setattr(
        store, "_load_from_secret_manager", lambda: refresh_states.pop(0)
    )
    monkeypatch.setattr(store, "_load_from_database", lambda: ({}, True, None))

    events: list[tuple[EventType, dict]] = []
    monkeypatch.setattr(
        "app.auth.store.emit_security_audit_event",
        lambda event_type, **fields: events.append((event_type, fields)),
    )

    assert store.authenticate("revoked-key") is not None

    now[0] = 1.0
    assert store.authenticate("revoked-key") is not None
    assert any(
        event_type == EventType.API_KEY_CACHE_REFRESH
        and fields.get("cache_reused") is True
        for event_type, fields in events
    )
    assert not any(
        event_type == EventType.API_KEY_REVOCATION_EFFECTIVE for event_type, _ in events
    )


def test_revoked_in_one_source_but_present_in_another_does_not_emit_effective_revocation(
    monkeypatch,
):
    key = "shared-key"
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    settings = _settings(
        api_key_secret_path="/secrets/api-keys.json", api_key_reload_seconds=0.1
    )
    store = APIKeyStore(settings)
    now = [0.0]
    monkeypatch.setattr("app.auth.store.time.monotonic", lambda: now[0])

    secret_states = [
        ({key: "read-only"}, {}, True, None),
        ({}, {}, True, None),
    ]
    monkeypatch.setattr(
        store, "_load_from_secret_manager", lambda: secret_states.pop(0)
    )
    monkeypatch.setattr(
        store, "_load_from_database", lambda: ({digest: "admin"}, True, None)
    )

    events: list[tuple[EventType, dict]] = []
    monkeypatch.setattr(
        "app.auth.store.emit_security_audit_event",
        lambda event_type, **fields: events.append((event_type, fields)),
    )

    assert store.authenticate(key) is not None
    now[0] = 1.0
    context = store.authenticate(key)
    assert context is not None
    assert context.role == "admin"

    assert not any(
        event_type == EventType.API_KEY_REVOCATION_EFFECTIVE for event_type, _ in events
    )


def test_rotation_and_revocation_events_include_expected_reason_codes(monkeypatch):
    settings = _settings(
        api_key_secret_path="/secrets/api-keys.json", api_key_reload_seconds=0.1
    )
    store = APIKeyStore(settings)
    now = [0.0]
    monkeypatch.setattr("app.auth.store.time.monotonic", lambda: now[0])

    secret_states = [
        ({"old": "admin"}, {}, True, None),
        ({"new": "admin"}, {}, True, None),
        ({"new": "admin"}, {}, True, None),
    ]
    monkeypatch.setattr(
        store, "_load_from_secret_manager", lambda: secret_states.pop(0)
    )
    monkeypatch.setattr(store, "_load_from_database", lambda: ({}, True, None))

    events: list[tuple[EventType, dict]] = []
    monkeypatch.setattr(
        "app.auth.store.emit_security_audit_event",
        lambda event_type, **fields: events.append((event_type, fields)),
    )

    assert store.authenticate("old") is not None
    now[0] = 1.0
    assert store.authenticate("new") is not None
    now[0] = 2.0
    assert store.authenticate("new") is not None

    assert any(
        e == EventType.KEY_STORE_ROTATION
        and f.get("reason_code") == "key_material_changed"
        for e, f in events
    )
    assert any(
        e == EventType.API_KEY_REVOCATION_EFFECTIVE
        and f.get("reason_code") == "key_material_removed"
        for e, f in events
    )
