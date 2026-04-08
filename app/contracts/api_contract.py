from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Mapping

from fastapi import Request

ScopeRequirement = Literal["read", "write", "none"]
PaginationMode = Literal["none", "offset", "cursor"]
PAGINATION_FIELDS = (
    "limit",
    "offset",
    "total_count",
    "next",
    "prev",
    "next_cursor",
    "prev_cursor",
)

BASE_AUTH_CONTRACT_TRANSPORT_ERROR_CODES: frozenset[str] = frozenset(
    {
        "invalid_api_key",
        "insufficient_scope",
        "contract_violation",
        "payload_too_large",
        "transport_https_required",
    }
)
VALIDATION_ERROR_CODES: frozenset[str] = BASE_AUTH_CONTRACT_TRANSPORT_ERROR_CODES | frozenset(
    {"validation_error"}
)
VALIDATION_REQUEST_ERROR_CODES: frozenset[str] = VALIDATION_ERROR_CODES | frozenset(
    {"request_error"}
)
RESOURCE_NOT_FOUND_ERROR_CODES: frozenset[str] = BASE_AUTH_CONTRACT_TRANSPORT_ERROR_CODES | frozenset(
    {"resource_not_found"}
)
PRECONDITION_ORDER_PATCH_ERROR_CODES: frozenset[str] = (
    BASE_AUTH_CONTRACT_TRANSPORT_ERROR_CODES
    | frozenset(
        {
            "resource_not_found",
            "request_error",
            "precondition_failed",
            "precondition_required",
        }
    )
)
READY_ERROR_CODES: frozenset[str] = frozenset(
    {"dependency_unhealthy", "contract_violation"}
)


@dataclass(frozen=True)
class RoutePolicy:
    required_scope: ScopeRequirement
    allowed_status_codes: frozenset[int]
    error_codes: frozenset[str]
    pagination: PaginationMode


ROUTE_POLICY_REGISTRY: dict[str, RoutePolicy] = {
    "POST /api/v1/orders": RoutePolicy(
        required_scope="write",
        allowed_status_codes=frozenset({201, 403, 409, 413}),
        error_codes=VALIDATION_REQUEST_ERROR_CODES,
        pagination="none",
    ),
    "GET /api/v1/orders": RoutePolicy(
        required_scope="read",
        allowed_status_codes=frozenset({200, 400, 403, 413}),
        error_codes=VALIDATION_REQUEST_ERROR_CODES,
        pagination="cursor",
    ),
    "GET /api/v1/orders/{order_id}": RoutePolicy(
        required_scope="read",
        allowed_status_codes=frozenset({200, 403, 413}),
        error_codes=RESOURCE_NOT_FOUND_ERROR_CODES,
        pagination="none",
    ),
    "PATCH /api/v1/orders/{order_id}": RoutePolicy(
        required_scope="write",
        allowed_status_codes=frozenset({200, 400, 403, 404, 412, 413, 428}),
        error_codes=PRECONDITION_ORDER_PATCH_ERROR_CODES,
        pagination="none",
    ),
    "POST /api/v1/inventory/movements": RoutePolicy(
        required_scope="write",
        allowed_status_codes=frozenset({201, 403, 409, 413}),
        error_codes=VALIDATION_REQUEST_ERROR_CODES,
        pagination="none",
    ),
    "GET /api/v1/inventory/levels": RoutePolicy(
        required_scope="read",
        allowed_status_codes=frozenset({200, 400, 403, 413}),
        error_codes=BASE_AUTH_CONTRACT_TRANSPORT_ERROR_CODES,
        pagination="offset",
    ),
    "GET /api/v1/protected/ping": RoutePolicy(
        required_scope="read",
        allowed_status_codes=frozenset({200, 403, 413}),
        error_codes=BASE_AUTH_CONTRACT_TRANSPORT_ERROR_CODES,
        pagination="none",
    ),
    "GET /api/v1/analytics/daily-revenue": RoutePolicy(
        required_scope="read",
        allowed_status_codes=frozenset({200, 400, 403, 413, 422}),
        error_codes=VALIDATION_ERROR_CODES,
        pagination="offset",
    ),
    "GET /api/v1/analytics/cohort-retention": RoutePolicy(
        required_scope="read",
        allowed_status_codes=frozenset({200, 400, 403, 413}),
        error_codes=VALIDATION_REQUEST_ERROR_CODES,
        pagination="offset",
    ),
    "GET /api/v1/analytics/inventory-risk": RoutePolicy(
        required_scope="read",
        allowed_status_codes=frozenset({200, 400, 403, 413, 422}),
        error_codes=VALIDATION_ERROR_CODES,
        pagination="offset",
    ),
    "GET /api/v1/pipeline/runs": RoutePolicy(
        required_scope="read",
        allowed_status_codes=frozenset({200, 400, 403, 413}),
        error_codes=VALIDATION_ERROR_CODES,
        pagination="offset",
    ),
    "GET /api/v1/system/contract": RoutePolicy(
        required_scope="read",
        allowed_status_codes=frozenset({200, 403, 413}),
        error_codes=BASE_AUTH_CONTRACT_TRANSPORT_ERROR_CODES,
        pagination="none",
    ),
    "GET /ready": RoutePolicy(
        required_scope="none",
        allowed_status_codes=frozenset({200, 503}),
        error_codes=READY_ERROR_CODES,
        pagination="none",
    ),
}


def build_policy_key(method: str, path_template: str) -> str:
    return f"{method.upper()} {path_template}"


def get_policy_for_method_path(method: str, path_template: str) -> RoutePolicy | None:
    return ROUTE_POLICY_REGISTRY.get(build_policy_key(method, path_template))


def get_policy_for_request(request: Request) -> RoutePolicy | None:
    route = request.scope.get("route")
    path_template = getattr(route, "path", None)
    if not path_template:
        return None
    return get_policy_for_method_path(request.method, path_template)


def serialize_policy_registry() -> Mapping[str, dict[str, object]]:
    return {
        key: {
            "required_scope": value.required_scope,
            "allowed_status_codes": sorted(value.allowed_status_codes),
            "error_codes": sorted(value.error_codes),
            "pagination": value.pagination,
            "pagination_fields": (
                list(PAGINATION_FIELDS) if value.pagination != "none" else []
            ),
        }
        for key, value in sorted(ROUTE_POLICY_REGISTRY.items())
    }
