from __future__ import annotations

from typing import Tuple

from app.core.config import Settings


def tier_limits(settings: Settings) -> dict[str, int]:
    limits = {
        "default": settings.rate_limit_default_tier_max_requests,
        "read": settings.rate_limit_read_tier_max_requests,
        "write": settings.rate_limit_write_tier_max_requests,
        "analytics": settings.rate_limit_analytics_tier_max_requests,
        "internal": settings.rate_limit_internal_tier_max_requests,
    }
    limits.update(settings.rate_limit_tier_limits)
    return limits


def resolve_tier(
    request_method: str, path_template: str, role: str | None, settings: Settings
) -> str:
    method = request_method.upper()
    route_key = f"{method} {path_template}"
    if route_key in settings.rate_limit_route_tiers:
        return settings.rate_limit_route_tiers[route_key]
    if role and role in settings.rate_limit_role_tiers:
        return settings.rate_limit_role_tiers[role]

    # Preserve legacy behavior when no explicit tier policy mappings are configured.
    if not settings.rate_limit_route_tiers and not settings.rate_limit_role_tiers:
        return "default"

    if path_template.startswith("/api/v1/analytics/"):
        return "analytics"
    if path_template.startswith("/api/v1/system/") or path_template.startswith(
        "/api/v1/protected/"
    ):
        return "internal"
    if method == "GET":
        return "read"
    if method in {"POST", "PUT", "PATCH", "DELETE"}:
        return "write"
    return "default"


def resolve_tier_and_limit(
    request_method: str,
    path_template: str,
    role: str | None,
    settings: Settings,
) -> Tuple[str, int]:
    limits = tier_limits(settings)
    tier_name = resolve_tier(request_method, path_template, role, settings)
    if tier_name == "default" and not settings.rate_limit_tier_limits:
        return tier_name, settings.rate_limit_max_requests
    return tier_name, limits.get(tier_name, settings.rate_limit_max_requests)
