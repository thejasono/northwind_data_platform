from __future__ import annotations

import datetime as dt
from typing import Any

from fastapi import Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from .request_context import resolve_request_id


def error_content(status_code: int, detail: Any, request: Request) -> dict[str, Any]:
    default_code = (
        "internal_server_error"
        if status_code >= status.HTTP_500_INTERNAL_SERVER_ERROR
        else "request_error"
    )
    default_message = (
        "Internal server error"
        if status_code >= status.HTTP_500_INTERNAL_SERVER_ERROR
        else "Request failed."
    )

    if status_code >= status.HTTP_500_INTERNAL_SERVER_ERROR:
        if isinstance(detail, dict) and {"code", "message"}.issubset(detail):
            sanitized_detail = jsonable_encoder(detail)
        else:
            sanitized_detail = {"code": default_code, "message": default_message}
    elif isinstance(detail, str):
        sanitized_detail = {"code": default_code, "message": detail}
    else:
        encoded = jsonable_encoder(detail)
        if isinstance(encoded, dict):
            sanitized_detail = {
                "code": encoded.get("code") or default_code,
                "message": encoded.get("message") or default_message,
                **encoded,
            }
        else:
            sanitized_detail = {
                "code": default_code,
                "message": default_message,
                "errors": encoded,
            }

    if (
        not isinstance(sanitized_detail.get("code"), str)
        or not sanitized_detail["code"].strip()
    ):
        sanitized_detail["code"] = default_code
    if (
        not isinstance(sanitized_detail.get("message"), str)
        or not sanitized_detail["message"].strip()
    ):
        sanitized_detail["message"] = default_message

    request_id = resolve_request_id(request)
    return {
        "detail": sanitized_detail,
        "request_id": request_id,
        "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(),
    }


def error_response(status_code: int, detail: Any, request: Request) -> JSONResponse:
    content = error_content(status_code, detail, request)
    response = JSONResponse(status_code=status_code, content=content)
    response.headers["X-Request-ID"] = content["request_id"]
    return response


__all__ = ["error_content", "error_response"]
