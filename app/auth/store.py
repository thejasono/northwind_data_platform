from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Mapping, MutableMapping, Tuple

from fastapi import HTTPException, status
from psycopg2 import sql
from psycopg2.extras import RealDictCursor

from app.core.config import Settings
from app.observability.security_audit import EventType, emit_security_audit_event

from .models import AuthContext

logger = logging.getLogger(__name__)
_VALID_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?$")


@dataclass
class _APIKeyCache:
    plain_keys: Dict[str, str]
    hashed_keys: Dict[str, str]

    @property
    def empty(self) -> bool:
        return not self.plain_keys and not self.hashed_keys


class APIKeyStore:
    """Load API keys from settings, secret-manager file, and optional DB table."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._cache = _APIKeyCache(
            plain_keys=settings.api_keys.copy(),
            hashed_keys=settings.api_key_hashes.copy(),
        )
        self._lock = threading.Lock()
        self._loaded_at = 0.0

    def has_configured_key_source(self) -> bool:
        return bool(
            self.settings.api_keys
            or self.settings.api_key_hashes
            or self.settings.api_key_secret_path
            or self.settings.api_key_table
        )

    def authenticate(self, provided_key: str) -> AuthContext | None:
        keys = self._get_cached_keys()
        if keys.empty:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="API keys are not configured on the server.",
            )

        role = keys.plain_keys.get(provided_key)
        if role is None:
            digest = hashlib.sha256(provided_key.encode("utf-8")).hexdigest()
            role = keys.hashed_keys.get(digest)

        if not role:
            return None

        configured_scopes = self.settings.api_role_scopes.get(role)
        if configured_scopes is None:
            return None

        principal_id = hashlib.sha256(provided_key.encode("utf-8")).hexdigest()

        return AuthContext(
            principal_id=principal_id,
            principal_type="api_key",
            provided_key=provided_key,
            role=role,
            scopes=set(configured_scopes),
        )

    def _get_cached_keys(self) -> _APIKeyCache:
        now = time.monotonic()
        if (
            now - self._loaded_at < self.settings.api_key_reload_seconds
            and not self._cache.empty
        ):
            return self._cache

        with self._lock:
            now = time.monotonic()
            if (
                now - self._loaded_at < self.settings.api_key_reload_seconds
                and not self._cache.empty
            ):
                return self._cache

            plain_keys = self.settings.api_keys.copy()
            hashed_keys = self.settings.api_key_hashes.copy()

            refresh_status: dict[str, dict[str, object]] = {}

            secret_plain, secret_hashed, secret_ok, secret_error = (
                self._load_from_secret_manager()
            )
            refresh_status["secret_manager"] = {"ok": secret_ok, "error": secret_error}
            plain_keys.update(secret_plain)
            hashed_keys.update(secret_hashed)

            db_hashed, db_ok, db_error = self._load_from_database()
            refresh_status["database"] = {"ok": db_ok, "error": db_error}
            hashed_keys.update(db_hashed)

            new_cache = _APIKeyCache(plain_keys=plain_keys, hashed_keys=hashed_keys)
            source_refresh_ok = all(source["ok"] for source in refresh_status.values())
            refresh_succeeded = source_refresh_ok and (
                not new_cache.empty or self._cache.empty
            )
            previous_plain_keys = set(self._cache.plain_keys.keys())
            previous_hashed_keys = set(self._cache.hashed_keys.keys())
            previous_fingerprint = (
                sorted(previous_plain_keys),
                sorted(previous_hashed_keys),
            )
            next_fingerprint = (
                sorted(new_cache.plain_keys.keys()),
                sorted(new_cache.hashed_keys.keys()),
            )

            if refresh_succeeded or not new_cache.empty or self._cache.empty:
                self._cache = new_cache
                self._loaded_at = now
                emit_security_audit_event(
                    EventType.KEY_STORE_LOAD,
                    outcome="info" if source_refresh_ok else "degraded",
                    reason_code=(
                        "source_refresh_ok"
                        if source_refresh_ok
                        else "source_refresh_partial_failure"
                    ),
                    route="internal:api_key_store",
                    method="KEY_LOAD",
                    actor_type="system",
                    actor_id_or_role="api_key_store",
                    source_status=refresh_status,
                    plain_key_count=len(new_cache.plain_keys),
                    hashed_key_count=len(new_cache.hashed_keys),
                )
                if previous_fingerprint != next_fingerprint:
                    emit_security_audit_event(
                        EventType.KEY_STORE_ROTATION,
                        outcome="info",
                        reason_code="key_material_changed",
                        route="internal:api_key_store",
                        method="KEY_ROTATION",
                        actor_type="system",
                        actor_id_or_role="api_key_store",
                        plain_key_count=len(new_cache.plain_keys),
                        hashed_key_count=len(new_cache.hashed_keys),
                    )

                    next_plain_keys = set(new_cache.plain_keys.keys())
                    next_hashed_keys = set(new_cache.hashed_keys.keys())
                    revoked_plain = sorted(
                        key
                        for key in (previous_plain_keys - next_plain_keys)
                        if hashlib.sha256(key.encode("utf-8")).hexdigest()
                        not in next_hashed_keys
                    )
                    revoked_hashed = sorted(
                        digest
                        for digest in (previous_hashed_keys - next_hashed_keys)
                        if digest
                        not in {
                            hashlib.sha256(key.encode("utf-8")).hexdigest()
                            for key in next_plain_keys
                        }
                    )
                    if revoked_plain or revoked_hashed:
                        emit_security_audit_event(
                            EventType.API_KEY_REVOCATION_EFFECTIVE,
                            outcome="info",
                            reason_code="key_material_removed",
                            route="internal:api_key_store",
                            method="KEY_REVOCATION",
                            actor_type="system",
                            actor_id_or_role="api_key_store",
                            revoked_plain_key_count=len(revoked_plain),
                            revoked_hashed_key_count=len(revoked_hashed),
                            revoked_total_count=len(revoked_plain)
                            + len(revoked_hashed),
                            remaining_plain_key_count=len(new_cache.plain_keys),
                            remaining_hashed_key_count=len(new_cache.hashed_keys),
                        )
            else:
                logger.warning(
                    "api key cache refresh failed; reusing stale cache",
                    extra={
                        "cache_reused": True,
                        "cache_age_seconds": max(0.0, now - self._loaded_at),
                        "refresh_status": refresh_status,
                    },
                )
                emit_security_audit_event(
                    EventType.API_KEY_CACHE_REFRESH,
                    outcome="degraded",
                    reason_code="cache_refresh_failed",
                    route="internal:api_key_store",
                    method="CACHE_REFRESH",
                    actor_type="system",
                    actor_id_or_role="api_key_store",
                    cache_reused=True,
                )

        return self._cache

    def _load_from_secret_manager(
        self,
    ) -> Tuple[Dict[str, str], Dict[str, str], bool, str | None]:
        if not self.settings.api_key_secret_path:
            return {}, {}, True, None

        path = Path(self.settings.api_key_secret_path)
        if not path.exists():
            logger.warning(
                "api_key_secret_path configured but missing", extra={"path": str(path)}
            )
            return {}, {}, False, f"missing_path:{path}"

        try:
            payload = json.loads(path.read_text())
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "unable to parse api_key_secret_path",
                extra={"path": str(path), "error": str(exc)},
            )
            return {}, {}, False, str(exc)

        if not isinstance(payload, Mapping):
            logger.warning(
                "api_key_secret_path payload must be a mapping",
                extra={"path": str(path)},
            )
            return {}, {}, False, "payload_not_mapping"

        plain_keys: Dict[str, str] = {}
        hashed_keys: Dict[str, str] = {}

        def _normalize(
            mapping: Mapping[str, str], target: MutableMapping[str, str]
        ) -> None:
            for key, role in mapping.items():
                if key:
                    target[str(key).strip()] = str(role).strip()

        if "keys" in payload or "hashed_keys" in payload:
            keys_section = payload.get("keys") or {}
            hashed_section = payload.get("hashed_keys") or payload.get("hashes") or {}
            if isinstance(keys_section, Mapping):
                _normalize(keys_section, plain_keys)
            if isinstance(hashed_section, Mapping):
                _normalize(hashed_section, hashed_keys)
        else:
            _normalize(payload, plain_keys)

        return plain_keys, hashed_keys, True, None

    # API_KEY_TABLE is a Postgres table identifier (schema.table), not a Python path.
    # Example: app.api_keys -> schema="app", table="api_keys".
    #
    # This loader executes: SELECT key_hash, role FROM {API_KEY_TABLE}
    # so the target table must already exist with columns:
    #   - key_hash (SHA-256 hex digest)
    #   - role
    #
    # The repository provisions app.api_keys via Alembic revision
    # 0009_api_key_table for teams adopting the default DB-backed key mode.
    # Alternate table names are still supported; operators must provision those
    # relations when API_KEY_TABLE points to a non-default identifier. If the
    # table is missing, DB key refresh logs a warning/failure and the store
    # falls back to other configured sources (API_KEYS, API_KEY_HASHES, secret file).
    # If all sources are empty/unavailable, authentication fails at runtime.
    def _load_from_database(self) -> Tuple[Dict[str, str], bool, str | None]:
        if not self.settings.api_key_table:
            return {}, True, None

        table_name = self.settings.api_key_table.strip()
        if not _VALID_IDENTIFIER.fullmatch(table_name):
            message = f"invalid api_key_table identifier: {table_name!r}"
            logger.warning(message)
            return {}, False, message

        from app.db import db as active_db
        from app.db.core import DatabaseCore

        if "." in table_name:
            schema_name, relation_name = table_name.split(".", 1)
            table_identifier = sql.Identifier(schema_name, relation_name)
        else:
            table_identifier = sql.Identifier(table_name)

        query = sql.SQL("""
            SELECT key_hash, role
            FROM {table}
            WHERE COALESCE(revoked_at > now(), true)
              AND COALESCE(expires_at > now(), true)
              AND COALESCE(is_active, true) = true
        """).format(
            table=table_identifier
        )
        hashed_keys: Dict[str, str] = {}

        try:
            db_core = active_db if hasattr(active_db, "connection") else None
            if db_core is None:
                dsn = self.settings.database_url
                if not dsn:
                    message = "database_url is required when api_key_table is set"
                    logger.warning(message)
                    return {}, False, message
                db_core = DatabaseCore(dsn)
            with db_core.connection() as conn, conn.cursor(
                cursor_factory=RealDictCursor
            ) as cursor:
                cursor.execute(query)
                rows = cursor.fetchall()
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "unable to load api key hashes from database", extra={"error": str(exc)}
            )
            return {}, False, str(exc)

        for row in rows:
            key_hash = str(row.get("key_hash") or "").strip()
            role = str(row.get("role") or "").strip()
            if key_hash and role:
                hashed_keys[key_hash] = role

        return hashed_keys, True, None
