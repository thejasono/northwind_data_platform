from __future__ import annotations

import logging

from fastapi import HTTPException, Request, status
from fastapi.exceptions import RequestValidationError

from ..middleware.errors import error_response

logger = logging.getLogger(__name__)


async def handle_http_exception(request: Request, exc: HTTPException):
    if exc.status_code >= status.HTTP_500_INTERNAL_SERVER_ERROR:
        logger.error("http_exception", extra={"status_code": exc.status_code})
    return error_response(
        status_code=exc.status_code, detail=exc.detail, request=request
    )


async def handle_validation_exception(request: Request, exc: RequestValidationError):
    return error_response(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail={
            "code": "validation_error",
            "message": "Request validation failed.",
            "errors": exc.errors(),
        },
        request=request,
    )


async def handle_generic_exception(request: Request, exc: Exception):
    logger.exception("unhandled_exception")
    return error_response(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="Internal server error",
        request=request,
    )
