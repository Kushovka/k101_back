"""
Global error handling middleware and exception handlers.
"""
import logging
from fastapi import Request, status
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from sqlalchemy.exc import SQLAlchemyError
import httpx

logger = logging.getLogger(__name__)


async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    """Handle HTTP exceptions"""
    logger.warning(f"HTTP exception: {exc.status_code} - {exc.detail} - Path: {request.url.path}")

    # Provide more context for 401 errors to help frontend with token refresh
    if exc.status_code == 401:
        detail = exc.detail
        error_code = "UNAUTHORIZED"

        # Check if this is a token expiration error
        if detail and ("expired" in str(detail).lower()):
            error_code = "TOKEN_EXPIRED"

        return JSONResponse(
            status_code=exc.status_code,
            content={
                "detail": detail,
                "error_code": error_code,
                "action": "refresh_token" if error_code == "TOKEN_EXPIRED" else "login"
            },
            headers={"WWW-Authenticate": "Bearer"}
        )

    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail}
    )


async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """Handle request validation errors"""
    logger.warning(f"Validation error: {exc.errors()} - Path: {request.url.path}")

    # Convert errors to JSON-serializable format
    def make_serializable(obj):
        """Recursively convert non-serializable objects to strings"""
        from decimal import Decimal
        if isinstance(obj, bytes):
            return obj.decode('utf-8', errors='replace')
        elif isinstance(obj, Decimal):
            return float(obj)
        elif isinstance(obj, (ValueError, Exception)):
            return str(obj)
        elif isinstance(obj, dict):
            return {k: make_serializable(v) for k, v in obj.items()}
        elif isinstance(obj, list):
            return [make_serializable(item) for item in obj]
        elif isinstance(obj, tuple):
            return tuple(make_serializable(item) for item in obj)
        else:
            return obj

    errors = make_serializable(exc.errors())

    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={"detail": errors}
    )


async def general_exception_handler(request: Request, exc: Exception):
    """Handle general exceptions"""
    logger.error(f"Unhandled exception: {type(exc).__name__} - {str(exc)} - Path: {request.url.path}", exc_info=True)

    # Database errors
    if isinstance(exc, SQLAlchemyError):
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Database error occurred"}
        )

    # HTTP client errors (Gateway, Ollama)
    if isinstance(exc, httpx.HTTPError):
        return JSONResponse(
            status_code=status.HTTP_502_BAD_GATEWAY,
            content={"detail": f"External service error: {str(exc)}"}
        )

    # Generic error
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "Internal server error"}
    )
