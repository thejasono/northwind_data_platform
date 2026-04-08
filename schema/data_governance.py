from __future__ import annotations

import hashlib
from typing import Any, Dict, Mapping

SENSITIVE_FIELD_POLICIES: dict[str, dict[str, dict[str, str]]] = {
    "app.customers": {
        "email": {
            "classification": "pii.direct_identifier",
            "policy": "mask_and_hash",
        }
    }
}


def _mask_email(value: str) -> str:
    local, at, domain = value.partition("@")
    if not at:
        return "[REDACTED]"
    if not local:
        return f"***@{domain}"
    return f"{local[0]}***@{domain}"


def apply_payload_policies(
    source_table: str, payload: Mapping[str, object]
) -> Dict[str, Any]:
    transformed: Dict[str, Any] = dict(payload)
    source_policy = SENSITIVE_FIELD_POLICIES.get(source_table, {})

    if "email" in source_policy and isinstance(transformed.get("email"), str):
        email_value = transformed["email"].strip().lower()
        transformed["email_masked"] = _mask_email(email_value)
        transformed["email_sha256"] = hashlib.sha256(
            email_value.encode("utf-8")
        ).hexdigest()
        transformed["email"] = transformed["email_masked"]

    return transformed
