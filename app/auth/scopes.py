from __future__ import annotations

from typing import Set

from app.core.config import Settings


def scopes_for_roles(role: str, settings: Settings) -> Set[str]:
    # This helper is used when translating an API key's role into its allowed scopes
    # (e.g., in auth checks or request authorization).
    configured = settings.api_role_scopes.get(role)
    if configured:
        # If the role is configured, return those scopes as a set.
        return set(configured)
    # Default fallback when a role isn’t configured: read-only access.
    return {"read"}
