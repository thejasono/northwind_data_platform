from __future__ import annotations

import datetime as dt
from typing import Any, Callable, Dict, List, Mapping, TypeVar, Union

from fastapi import HTTPException
from fastapi import status as http_status
from pydantic import BaseModel, Field


class ErrorResponse(BaseModel):
    detail: Union[str, List[Dict[str, Any]], Dict[str, Any]] = Field(
        ..., example="Invalid or missing API key."
    )
    request_id: str = Field(..., example="2f2a7a1a-6c95-4ff3-92db-f2ea6cc5da69")
    timestamp: dt.datetime = Field(..., example="2024-03-05T14:30:05+00:00")

    class Config:
        schema_extra = {
            "example": {
                "detail": "Order 1234 not found.",
                "request_id": "2f2a7a1a-6c95-4ff3-92db-f2ea6cc5da69",
                "timestamp": "2024-03-05T14:30:05+00:00",
            }
        }


class OffsetListResponseMetadata(BaseModel):
    limit: int = Field(..., ge=1, example=50)
    offset: int = Field(..., ge=0, example=0)
    total_count: int = Field(..., ge=0, example=123)
    next: int | None = Field(default=None, example=50)
    prev: int | None = Field(default=None, example=0)
    next_cursor: str | None = Field(default=None, example="eyJvcmRlcl90cyI6Ii4uLiJ9")
    prev_cursor: str | None = Field(default=None, example="eyJvcmRlcl90cyI6Ii4uLiJ9")


ResponseModelT = TypeVar("ResponseModelT")


def build_offset_page_metadata(
    *, limit: int, offset: int, total_count: int
) -> dict[str, int | None]:
    next_offset = offset + limit if (offset + limit) < total_count else None
    prev_offset = max(offset - limit, 0) if offset > 0 else None
    return {
        "limit": limit,
        "offset": offset,
        "total_count": total_count,
        "next": next_offset,
        "prev": prev_offset,
        "next_cursor": None,
        "prev_cursor": None,
    }


def build_paginated_list_response(
    *,
    limit: int,
    offset: int,
    total_count: int,
    results: list[Any],
    next_cursor: str | None = None,
    prev_cursor: str | None = None,
    response_model: Callable[..., ResponseModelT] | None = None,
) -> dict[str, Any] | ResponseModelT:
    payload: dict[str, Any] = {
        **build_offset_page_metadata(limit=limit, offset=offset, total_count=total_count),
        "results": results,
        "next_cursor": next_cursor,
        "prev_cursor": prev_cursor,
    }
    if response_model is None:
        return payload
    return response_model(**payload)


def normalize_list_sort(
    *, sort: str, whitelist: Mapping[str, str], default_sort: str
) -> str:
    normalized = (sort or default_sort).strip().lower()
    if normalized not in whitelist:
        allowed = ", ".join(sorted(set(whitelist)))
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid sort parameter. Allowed values: {allowed}",
        )
    return normalized
