from __future__ import annotations

import json
import logging
from typing import Any, Callable

from fastapi import Request, status
from starlette.responses import Response

from ..contracts.api_contract import PAGINATION_FIELDS, get_policy_for_method_path
from ..contracts.deprecations import get_deprecation_policy
from .errors import error_response

logger = logging.getLogger(__name__)

_pagination_payload_validator: Callable[[Any, str], str | None]


def _validate_pagination_payload(payload: Any, route_key: str) -> str | None:
    if payload is None:
        return None
    if not isinstance(payload, dict):
        return f"{route_key} expected object payload for paginated response"
    missing = [field for field in PAGINATION_FIELDS if field not in payload]
    if missing:
        return f"{route_key} missing pagination fields: {', '.join(missing)}"
    return None


def pagination_validator() -> Callable[[Any, str], str | None]:
    return _pagination_payload_validator


def set_pagination_validator(
    validator: Callable[[Any, str], str | None] | None,
) -> None:
    global _pagination_payload_validator
    _pagination_payload_validator = validator or _validate_pagination_payload


def reset_pagination_validator() -> None:
    set_pagination_validator(_validate_pagination_payload)


async def add_deprecation_headers(request: Request, call_next):
    response = await call_next(request)
    route = request.scope.get("route")
    path_template = getattr(route, "path", None)
    if not path_template:
        return response

    route_key = f"{request.method} {path_template}"
    deprecation = get_deprecation_policy(route_key)
    if deprecation is None:
        return response

    response.headers["Deprecation"] = "true"
    response.headers["Link"] = f'<{deprecation.docs_url}>; rel="deprecation"'
    if deprecation.sunset:
        response.headers["Sunset"] = deprecation.sunset
    return response


async def enforce_route_contract(request: Request, call_next):
    response = await call_next(request)
    route = request.scope.get("route")
    path_template = getattr(route, "path", None)
    if not path_template:
        return response

    policy = get_policy_for_method_path(request.method, path_template)
    if policy is None:
        return response

    route_key = f"{request.method} {path_template}"
    mismatch: str | None = None

    if response.status_code in policy.allowed_status_codes:
        pass
    elif response.status_code >= status.HTTP_400_BAD_REQUEST:
        if (
            not path_template.startswith("/api/v1/")
            or response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        ):
            return response

        payload: Any = None
        if isinstance(response, Response) and getattr(response, "body", None):
            try:
                payload = json.loads(response.body.decode("utf-8"))
            except Exception:  # noqa: BLE001
                payload = None
        if payload is None and hasattr(response, "media"):
            payload = getattr(response, "media")

        code = None
        if isinstance(payload, dict):
            detail = payload.get("detail")
            if isinstance(detail, dict):
                code = detail.get("code")
            elif isinstance(detail, str):
                code = "request_error"

        if not isinstance(code, str):
            default_by_status = {
                400: "request_error",
                401: "invalid_api_key",
                403: "insufficient_scope",
                404: "resource_not_found",
                422: "validation_error",
                413: "payload_too_large",
                412: "precondition_failed",
                428: "precondition_required",
                429: "request_error",
            }
            code = default_by_status.get(response.status_code)

        if not isinstance(code, str) or code not in policy.error_codes:
            mismatch = f"{route_key} returned disallowed error code {code!r}; allowed: {sorted(policy.error_codes)}"
    else:
        mismatch = f"{route_key} returned {response.status_code}; allowed: {sorted(policy.allowed_status_codes)}"

    if (
        mismatch is None
        and policy.pagination != "none"
        and response.status_code in policy.allowed_status_codes
    ):
        payload: Any = None
        if isinstance(response, Response) and getattr(response, "body", None):
            try:
                payload = json.loads(response.body.decode("utf-8"))
            except Exception:  # noqa: BLE001
                payload = None
        if payload is None and hasattr(response, "media"):
            payload = getattr(response, "media")

        mismatch = pagination_validator()(payload, route_key)

    if mismatch:
        logger.error(
            "route_contract_mismatch",
            extra={
                "route": path_template,
                "method": request.method,
                "response_status_code": response.status_code,
                "mismatch": mismatch,
            },
        )
        return error_response(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "code": "contract_violation",
                "message": "Route contract mismatch.",
            },
            request=request,
        )

    return response


__all__ = [
    "pagination_validator",
    "set_pagination_validator",
    "reset_pagination_validator",
    "_validate_pagination_payload",
    "add_deprecation_headers",
    "enforce_route_contract",
]


reset_pagination_validator()
