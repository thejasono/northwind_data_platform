from __future__ import annotations

import logging
import time
import uuid

from fastapi import Request, status

from ..lifecycle.runtime import http_metrics_recorder, shutdown_event
from ..observability import get_request_id, reset_request_id, set_request_id

logger = logging.getLogger(__name__)


def resolve_request_id(request: Request) -> str:
    return get_request_id() or request.headers.get("x-request-id") or str(uuid.uuid4())


async def add_request_id(request: Request, call_next):
    request_id = resolve_request_id(request)
    token = set_request_id(request_id)
    start_time = time.perf_counter()

    response = None
    status_code = status.HTTP_500_INTERNAL_SERVER_ERROR

    path_template = request.url.path
    route = request.scope.get("route")
    if route and getattr(route, "path", None):
        path_template = route.path

    try:
        response = await call_next(request)
        status_code = getattr(response, "status_code", status.HTTP_200_OK)
    except Exception as exc:  # noqa: BLE001
        status_code = getattr(exc, "status_code", status.HTTP_500_INTERNAL_SERVER_ERROR)
        raise
    finally:
        if not shutdown_event().is_set():
            duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
            logger.info(
                "request completed",
                extra={
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": (
                        getattr(response, "status_code", None) if response else None
                    ),
                    "duration_ms": duration_ms,
                },
            )

            recorder = http_metrics_recorder()
            if recorder:
                attributes = {
                    "http.method": request.method,
                    "http.route": path_template,
                    "http.status_code": status_code,
                }
                recorder.record(duration_ms, attributes=attributes)

        reset_request_id(token)

    if response:
        response.headers["X-Request-ID"] = request_id

    return response


__all__ = ["add_request_id", "resolve_request_id"]
