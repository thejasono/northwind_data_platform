from __future__ import annotations

import ipaddress

from fastapi import Request, status

from ..core import config as config_module
from .errors import error_response
from .probes import PROBE_PATHS

_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "X-XSS-Protection": "0",
}

# Backward-compatible alias used by tests and runtime patching helpers.
settings = config_module.settings


def _resolve_client_ip(request: Request) -> str | None:
    return _resolve_transport_metadata(request)["client_ip"]


def _resolve_transport_metadata(request: Request) -> dict[str, str | None]:
    direct_host = request.client.host if request.client else None
    direct_scheme = request.url.scheme
    metadata = {
        "client_ip": direct_host,
        "scheme": direct_scheme,
        "trusted_proxy": "false",
    }
    active_settings = settings
    if not active_settings.trusted_proxy_enabled:
        return metadata

    if not direct_host:
        return metadata

    try:
        direct_ip = ipaddress.ip_address(direct_host)
    except ValueError:
        return metadata

    trusted_networks = [
        ipaddress.ip_network(source, strict=True)
        for source in active_settings.trusted_proxy_sources
        if source.strip()
    ]
    if not any(direct_ip in trusted_network for trusted_network in trusted_networks):
        return metadata

    metadata["trusted_proxy"] = "true"
    forwarded_for = request.headers.get("X-Forwarded-For", "")
    forwarded_chain = [
        item.strip() for item in forwarded_for.split(",") if item.strip()
    ]
    if forwarded_chain:
        metadata["client_ip"] = forwarded_chain[0]
    else:
        real_ip = request.headers.get("X-Real-IP", "").strip()
        if real_ip:
            metadata["client_ip"] = real_ip

    forwarded_proto = request.headers.get("X-Forwarded-Proto", "").strip().lower()
    if forwarded_proto:
        metadata["scheme"] = forwarded_proto
    return metadata




def _is_client_ip_allowed(client_ip: str | None, allowed_cidrs: list[str]) -> bool:
    if not client_ip:
        return False
    try:
        ip = ipaddress.ip_address(client_ip)
    except ValueError:
        return False

    for raw_cidr in allowed_cidrs:
        cidr = str(raw_cidr).strip()
        if not cidr:
            continue
        try:
            network = ipaddress.ip_network(cidr, strict=True)
        except ValueError:
            continue
        if ip in network:
            return True
    return False

async def add_transport_security_headers(request: Request, call_next):
    response = await call_next(request)
    active_settings = settings
    if active_settings.security_headers_enabled:
        for header, value in _SECURITY_HEADERS.items():
            response.headers.setdefault(header, value)
    return response


async def enforce_transport_policy(request: Request, call_next):
    is_probe = request.url.path in PROBE_PATHS
    active_settings = settings
    strict_probe = active_settings.transport_strict_health_endpoints
    metadata = _resolve_transport_metadata(request)

    enforce_source_cidr = active_settings.api_client_cidr_enforce_enabled and (
        active_settings.api_client_cidr_enforce_on_probes or not is_probe
    )
    if enforce_source_cidr:
        client_ip = metadata.get("client_ip")
        if not _is_client_ip_allowed(client_ip, active_settings.api_allowed_cidrs):
            return error_response(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "api_source_cidr_denied",
                    "message": "Request source is not in API_ALLOWED_CIDRS.",
                },
                request=request,
            )

    enforce_https = active_settings.transport_enforce_https and active_settings.env.lower() != "local"
    if enforce_https and (strict_probe or not is_probe):
        scheme = (metadata["scheme"] or "http").lower()
        if scheme != "https":
            return error_response(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "transport_https_required",
                    "message": "HTTPS is required for this endpoint.",
                },
                request=request,
            )

    response = await call_next(request)
    if enforce_https and active_settings.transport_hsts_enabled:
        response.headers.setdefault(
            "Strict-Transport-Security",
            f"max-age={active_settings.transport_hsts_max_age_seconds}; includeSubDomains",
        )
    return response


__all__ = [
    "_resolve_client_ip",
    "_resolve_transport_metadata",
    "_is_client_ip_allowed",
    "add_transport_security_headers",
    "enforce_transport_policy",
]
