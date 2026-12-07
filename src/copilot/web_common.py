"""Pieces shared by both web services (the mock ERP and the Copilot API).

* one error format, so a client can always parse a failure the same way
* pagination, so long lists come back in pages
* API-key authentication
"""

from __future__ import annotations

import hmac
import logging
import math
from collections.abc import Sequence
from typing import Any, Generic, TypeVar

from fastapi import FastAPI, Query, Request, Security
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger("copilot")

T = TypeVar("T")


# ---- errors ----------------------------------------------------------------


class ApiError(Exception):
    """An error we want the client to see, in the standard format."""

    def __init__(
        self, status_code: int, code: str, message: str, details: Any = None, headers: dict[str, str] | None = None
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details
        self.headers = headers


class ErrorDetail(BaseModel):
    code: str
    message: str
    details: Any | None = None


class ErrorResponse(BaseModel):
    """Every error from either service looks like this."""

    error: ErrorDetail


def error_body(code: str, message: str, details: Any = None) -> dict[str, Any]:
    body: dict[str, Any] = {"code": code, "message": message}
    if details is not None:
        body["details"] = details
    return {"error": body}


_HTTP_CODES = {404: "not_found", 405: "method_not_allowed", 413: "payload_too_large", 429: "rate_limited"}

# Documented on every protected route, so the OpenAPI spec shows them.
STANDARD_ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse, "description": "Missing or invalid API key"},
    422: {"model": ErrorResponse, "description": "The request did not match the expected format"},
}


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code, content=error_body(exc.code, exc.message, exc.details), headers=exc.headers
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            {"field": ".".join(str(part) for part in err["loc"]), "problem": err["msg"]}
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content=error_body("validation_error", "the request did not match the expected format", details),
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _HTTP_CODES.get(exc.status_code, "http_error")
        return JSONResponse(status_code=exc.status_code, content=error_body(code, str(exc.detail)))

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, exc: Exception) -> JSONResponse:
        # Log the real problem for us; tell the client only that something went wrong.
        logger.exception("unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500, content=error_body("internal_error", "something went wrong on our side")
        )


# ---- pagination ------------------------------------------------------------


class Page(BaseModel, Generic[T]):
    data: list[T]
    page: int
    page_size: int
    total: int
    total_pages: int


class PageParams:
    """?page=2&page_size=100 on any list endpoint."""

    def __init__(
        self,
        page: int = Query(1, ge=1, description="Page number, starting at 1"),
        page_size: int = Query(100, ge=1, le=500, description="Items per page (max 500)"),
    ) -> None:
        self.page = page
        self.page_size = page_size


def paginate(items: Sequence[Any], params: PageParams) -> dict[str, Any]:
    total = len(items)
    start = (params.page - 1) * params.page_size
    return {
        "data": list(items[start : start + params.page_size]),
        "page": params.page,
        "page_size": params.page_size,
        "total": total,
        "total_pages": max(1, math.ceil(total / params.page_size)),
    }


# ---- authentication --------------------------------------------------------

_api_key_header = APIKeyHeader(
    name="X-API-Key", auto_error=False, description="Your API key, sent in the X-API-Key header"
)


def require_api_key(request: Request, key: str | None = Security(_api_key_header)) -> None:
    """Reject the request unless it carries the right API key.

    hmac.compare_digest compares in constant time, so response timing cannot
    be used to guess the key one character at a time.
    """
    expected: str = request.app.state.api_key
    if not key or not hmac.compare_digest(key.encode(), expected.encode()):
        raise ApiError(401, "unauthorized", "missing or invalid API key")
