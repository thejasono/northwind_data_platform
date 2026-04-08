from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DeprecationPolicy:
    docs_url: str
    sunset: str | None = None


DEPRECATION_POLICIES: dict[str, DeprecationPolicy] = {}


def get_deprecation_policy(route_key: str) -> DeprecationPolicy | None:
    return DEPRECATION_POLICIES.get(route_key)
