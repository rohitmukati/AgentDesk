
import logging
from http import HTTPStatus
from uuid import uuid4

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)


def problem_response(
    request: Request,
    status_code: int,
    title: str,
    detail: str | dict,
    *,
    headers: dict[str, str] | None = None,
    **extensions,
) -> JSONResponse:
    body = {
        "type": "about:blank",
        "title": title,
        "status": status_code,
        "detail": detail,
        "instance": request.url.path,
        **extensions,
    }

    return JSONResponse(
        status_code=status_code,
        content=body,
        headers=headers,
        media_type="application/problem+json",
    )


async def http_exception_handler(
    request: Request,
    exc: StarletteHTTPException,
) -> JSONResponse:
    try:
        title = HTTPStatus(exc.status_code).phrase
    except ValueError:
        title = "HTTP Error"

    # Structured details (e.g. {"message": ..., "request_id": ...}) are passed through unchanged:
    # the web UI and API clients read detail.message / detail.request_id / detail.missing_configuration.
    if isinstance(exc.detail, (str, dict)):
        detail = exc.detail
    else:
        detail = "The request could not be completed."

    return problem_response(
        request,
        exc.status_code,
        title,
        detail,
        headers=exc.headers,
    )


async def validation_exception_handler(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    errors = [
        {
            "location": list(error.get("loc", ())),
            "message": error.get("msg", "Invalid value"),
            "code": error.get("type", "value_error"),
        }
        for error in exc.errors()
    ]

    first_message = errors[0]["message"] if errors else ""
    first_message = first_message.removeprefix("Value error, ")

    return problem_response(
        request,
        422,
        "Validation Error",
        first_message or "One or more request fields are invalid.",
        errors=errors,
    )


async def unexpected_exception_handler(
    request: Request,
    exc: Exception,
) -> JSONResponse:
    error_id = uuid4().hex

    logger.exception(
        "Unhandled application error; error_id=%s",
        error_id,
    )

    return problem_response(
        request,
        500,
        "Internal Server Error",
        "An unexpected error occurred.",
        error_id=error_id,
    )
