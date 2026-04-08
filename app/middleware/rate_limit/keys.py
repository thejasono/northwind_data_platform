from __future__ import annotations

import hashlib


def build_redis_key(
    *, prefix: str, identifier: str, window_seconds: int, now: float
) -> str:
    bucket = int(now // window_seconds)
    identifier_hash = hashlib.sha256(identifier.encode("utf-8")).hexdigest()
    return f"{prefix}:v1:{window_seconds}:{bucket}:{identifier_hash}"


__all__ = ["build_redis_key"]
