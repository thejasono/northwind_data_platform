from __future__ import annotations

PROBE_PATHS: frozenset[str] = frozenset({"/health", "/ready"})

__all__ = ["PROBE_PATHS"]
