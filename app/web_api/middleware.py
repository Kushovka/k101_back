"""
Middleware for Web API.
Includes rate limiting and exception handlers.
"""
import logging
import time
from collections import defaultdict
from typing import Dict, Tuple
from fastapi import Request, status
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware

logger = logging.getLogger(__name__)


class RateLimitMiddleware(BaseHTTPMiddleware):
    """
    Rate limiting middleware using in-memory storage.
    Limits requests per IP address.
    """

    def __init__(
        self,
        app,
        requests: int = 15,
        period: int = 60,
        block_duration: int = 120
    ):
        super().__init__(app)
        self.requests = requests
        self.period = period
        self.block_duration = block_duration
        # {ip: [(timestamp, count), blocked_until]}
        self.rate_limit_data: Dict[str, Tuple[list, float]] = defaultdict(lambda: ([], 0))

    async def dispatch(self, request: Request, call_next):
        # Get client IP
        client_ip = (
            request.client.host
            if request.client and request.client.host
            else "unknown"
        )

        # Check if IP is currently blocked
        current_time = time.time()
        requests_list, blocked_until = self.rate_limit_data[client_ip]

        if blocked_until > current_time:
            # IP is blocked
            retry_after = int(blocked_until - current_time)
            return JSONResponse(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                content={
                    "detail": f"Rate limit exceeded. Try again in {retry_after} seconds.",
                    "retry_after": retry_after
                },
                headers={
                    "Retry-After": str(retry_after),
                    "X-RateLimit-Limit": str(self.requests),
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Reset": str(int(blocked_until))
                }
            )

        # Clean old requests outside the time window
        cutoff_time = current_time - self.period
        requests_list = [t for t in requests_list if t > cutoff_time]

        # Check rate limit
        if len(requests_list) >= self.requests:
            # Rate limit exceeded, block the IP
            blocked_until = current_time + self.block_duration
            self.rate_limit_data[client_ip] = (requests_list, blocked_until)

            logger.warning(f"Rate limit exceeded for IP {client_ip}. Blocked for {self.block_duration}s")

            return JSONResponse(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                content={
                    "detail": f"Rate limit exceeded. You are blocked for {self.block_duration} seconds.",
                    "retry_after": self.block_duration
                },
                headers={
                    "Retry-After": str(self.block_duration),
                    "X-RateLimit-Limit": str(self.requests),
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Reset": str(int(blocked_until))
                }
            )

        # Add current request
        requests_list.append(current_time)
        self.rate_limit_data[client_ip] = (requests_list, 0)

        # Add rate limit headers
        remaining = self.requests - len(requests_list)
        reset_time = int(current_time + self.period)

        response = await call_next(request)

        response.headers["X-RateLimit-Limit"] = str(self.requests)
        response.headers["X-RateLimit-Remaining"] = str(remaining)
        response.headers["X-RateLimit-Reset"] = str(reset_time)

        return response


async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    """
    Custom handler for HTTP exceptions.
    """
    logger.warning(f"HTTP {exc.status_code} on {request.url.path}: {exc.detail}")

    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": exc.detail,
            "status_code": exc.status_code,
            "path": str(request.url.path)
        }
    )


async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """
    Custom handler for Pydantic validation errors.
    """
    logger.warning(f"Validation error on {request.url.path}: {exc.errors()}")

    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={
            "error": "Validation error",
            "status_code": status.HTTP_422_UNPROCESSABLE_ENTITY,
            "path": str(request.url.path),
            "details": exc.errors()
        }
    )


async def general_exception_handler(request: Request, exc: Exception):
    """
    Custom handler for all unhandled exceptions.
    """
    logger.error(f"Unhandled exception on {request.url.path}: {exc}", exc_info=True)

    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "error": "Internal server error",
            "status_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
            "path": str(request.url.path),
            "message": "An unexpected error occurred. Please try again later."
        }
    )
