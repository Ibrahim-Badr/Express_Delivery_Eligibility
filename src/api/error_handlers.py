import logging

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from src.api.schemas import ErrorResponse
from src.core.errors import InvalidInputError, ModelUnavailableError, NotFoundError

logger = logging.getLogger(__name__)


async def validation_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    details = (
        [str(e) for e in exc.errors()]
        if isinstance(exc, RequestValidationError)
        else [str(exc)]
    )
    return JSONResponse(
        status_code=422,
        content=ErrorResponse(
            error="validation_error",
            message="Invalid input data",
            details=details,
        ).model_dump(),
    )


async def not_found_handler(request: Request, exc: Exception) -> JSONResponse:
    message = exc.message if isinstance(exc, NotFoundError) else str(exc)
    return JSONResponse(
        status_code=404,
        content=ErrorResponse(
            error="not_found",
            message=message,
        ).model_dump(),
    )


async def invalid_input_handler(request: Request, exc: Exception) -> JSONResponse:
    message = exc.message if isinstance(exc, InvalidInputError) else str(exc)
    return JSONResponse(
        status_code=422,
        content=ErrorResponse(
            error="invalid_input",
            message=message,
        ).model_dump(),
    )


async def model_unavailable_handler(request: Request, exc: Exception) -> JSONResponse:
    message = exc.message if isinstance(exc, ModelUnavailableError) else str(exc)
    return JSONResponse(
        status_code=503,
        content=ErrorResponse(
            error="model_unavailable",
            message=message,
        ).model_dump(),
    )


async def global_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception(
        "event=unhandled_exception method=%s path=%s error=%s",
        request.method,
        request.url.path,
        exc,
    )
    return JSONResponse(
        status_code=500,
        content=ErrorResponse(
            error="internal_error",
            message="An unexpected internal error occurred",
        ).model_dump(),
    )
