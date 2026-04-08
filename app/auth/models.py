from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Set


@dataclass(frozen=True)
class AuthContext:
    principal_id: str = "unknown"
    principal_type: str = "api_key"
    role: str = "read"
    scopes: Set[str] = field(default_factory=set)
    provided_key: str | None = None
    token: str | None = None
    issuer: str | None = None
    audience: str | None = None
    allowed_customer_ids: set[int] | None = None
    claims: Mapping[str, Any] | None = None
