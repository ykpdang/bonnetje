"""API errors and the handlers that give every error the same JSON shape.

Every error body is {"detail": "<machine code>", "message": "<english text>"}, and may carry
more fields for the page to act on.
"""

from collections.abc import Iterable, Mapping
from http import HTTPStatus
from typing import Any

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError
from starlette.exceptions import HTTPException as StarletteHTTPException


class ApiError(StarletteHTTPException):
    """An error with a machine code from the API contract.

    :param status_code: The HTTP status.
    :param code: The machine code, sent as detail.
    :param message: English text for people, sent as message.
    :param extra: More fields for the response body, such as the keys that were refused.
    :param headers: Extra response headers, such as Retry-After.
    """

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        extra: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(status_code=status_code, detail=message, headers=headers)
        self.code = code
        self.message = message
        self.extra = extra


def raised_code(exc: DBAPIError, codes: Iterable[str]) -> str | None:
    """Find which known error a database function raised, or which constraint failed.

    :param exc: The database error.
    :param codes: The exception messages and constraint names to look for.
    :return: The first one the error mentions, or None.
    """
    message = str(exc.orig)
    return next((code for code in codes if code in message), None)


def error_response(
    status_code: int,
    code: str,
    message: str,
    headers: Mapping[str, str] | None = None,
    extra: dict[str, Any] | None = None,
) -> JSONResponse:
    """Build an error response in the contract's shape.

    :param status_code: The HTTP status.
    :param code: The machine code.
    :param message: English text for people.
    :param headers: Extra response headers.
    :param extra: More fields for the body; they never replace detail or message.
    :return: The JSON response.
    """
    body = {**(extra or {}), "detail": code, "message": message}
    return JSONResponse(body, status_code=status_code, headers=headers)


def _status_code_name(status_code: int) -> str:
    try:
        phrase = HTTPStatus(status_code).phrase
    except ValueError:
        return "error"
    return phrase.lower().replace(" ", "_").replace("-", "_")


async def http_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Render an HTTP error. Errors without a contract code get one from their status.

    :param request: The request that failed.
    :param exc: The HTTP exception.
    :return: The error response.
    """
    assert isinstance(exc, StarletteHTTPException)
    if isinstance(exc, ApiError):
        return error_response(exc.status_code, exc.code, exc.message, exc.headers, exc.extra)
    code = _status_code_name(exc.status_code)
    return error_response(exc.status_code, code, exc.detail, exc.headers)


async def validation_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Render a request validation error as 422 invalid_request.

    The message names each bad field and what is wrong with it. It never repeats the
    submitted values.

    :param request: The request that failed.
    :param exc: The validation error.
    :return: The error response.
    """
    assert isinstance(exc, RequestValidationError)
    problems = [
        f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}" for error in exc.errors()
    ]
    return error_response(422, "invalid_request", "; ".join(problems) or "Invalid request")


async def internal_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Render an unexpected error as 500 internal_error, without any details.

    :param request: The request that failed.
    :param exc: The error.
    :return: The error response.
    """
    return error_response(500, "internal_error", "Internal server error")
