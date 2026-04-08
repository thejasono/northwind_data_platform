from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any

import httpx
from fastapi import status


@dataclass
class ReadinessSnapshot:
    payload: dict[str, Any]
    status_code: int
    created_at_wall: float
    expires_at_wall: float
    expires_at: float


class ReadinessCache:
    def __init__(self, ttl_seconds: float) -> None:
        self.ttl_seconds = ttl_seconds
        self._lock = threading.Lock()
        self._snapshot: ReadinessSnapshot | None = None

    def update_ttl(self, ttl_seconds: float) -> None:
        with self._lock:
            self.ttl_seconds = ttl_seconds

    def get(self) -> ReadinessSnapshot | None:
        now = time.monotonic()
        with self._lock:
            if self._snapshot is None:
                return None
            if now >= self._snapshot.expires_at:
                self._snapshot = None
                return None
            return self._snapshot

    def set(self, payload: dict[str, Any], status_code: int) -> None:
        now_wall = time.time()
        snapshot = ReadinessSnapshot(
            payload=payload,
            status_code=status_code,
            created_at_wall=now_wall,
            expires_at_wall=now_wall + self.ttl_seconds,
            expires_at=time.monotonic() + self.ttl_seconds,
        )
        with self._lock:
            self._snapshot = snapshot

    def clear(self) -> None:
        with self._lock:
            self._snapshot = None


def check_downstream(
    component: str, endpoint: str, timeout_seconds: float
) -> dict[str, str]:
    try:
        response = httpx.get(endpoint, timeout=timeout_seconds)
    except Exception:  # noqa: BLE001
        return {
            "component": component,
            "status": "unhealthy",
            "reason": "downstream_dependency_check_failed",
            "error": "dependency_check_failed",
        }

    if response.status_code >= status.HTTP_400_BAD_REQUEST:
        return {
            "component": component,
            "status": "unhealthy",
            "reason": "downstream_dependency_unhealthy",
            "error": "dependency_unhealthy",
        }

    return {"component": component, "status": "ok", "reason": "downstream_ok"}
