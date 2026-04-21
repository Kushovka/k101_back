"""
Rate limiting middleware to prevent API abuse.
Uses in-memory storage for simplicity. For production, use Redis.
"""
import logging
import time
from collections import defaultdict
from typing import Dict, Tuple
from fastapi import Request, HTTPException, status
from starlette.middleware.base import BaseHTTPMiddleware
from config import settings

logger = logging.getLogger(__name__)


class RateLimitMiddleware(BaseHTTPMiddleware):
    """
    Rate limiting middleware.
    Tracks requests per IP and blocks excessive requests.
    """

    def __init__(self, app, requests: int = 15, period: int = 60, block_duration: int = 120):
        super().__init__(app)
        self.requests = requests
        self.period = period
        self.block_duration = block_duration

        # Storage: {ip: [(timestamp, count), blocked_until]}
        self.storage: Dict[str, Tuple[list, float]] = defaultdict(lambda: ([], 0))

    async def dispatch(self, request: Request, call_next):
        """Process request with rate limiting"""

        if not settings.rate_limit_enabled:
            return await call_next(request)

        # Get client IP
        client_ip = request.client.host if request.client else "unknown"

        # Skip rate limiting for specific endpoints
        excluded_paths = ["/health", "/", "/docs", "/redoc", "/openapi.json"]

        # Skip health checks and docs
        if request.url.path in excluded_paths:
            return await call_next(request)

        # Skip ALL status/progress/monitoring endpoints (for SSE, polling, websockets)
        # These endpoints are used for real-time updates and should not be rate limited
        status_patterns = [
            "/status",      # File status polling
            "/progress",    # Progress monitoring
            "/sse",         # Server-Sent Events
            "/stream",      # Streaming endpoints
            "/ws",          # WebSocket endpoints
        ]

        # Check if path ends with any status pattern
        if any(request.url.path.endswith(pattern) for pattern in status_patterns):
            return await call_next(request)

        # Check if path contains /status/, /progress/, etc (for nested endpoints)
        if any(pattern in request.url.path for pattern in status_patterns):
            return await call_next(request)

        current_time = time.time()

        # Get or create storage for this IP
        requests_list, blocked_until = self.storage[client_ip]

        # Check if IP is currently blocked
        if blocked_until > current_time:
            remaining = int(blocked_until - current_time)
            logger.warning(f"Rate limit exceeded for IP {client_ip}. Blocked for {remaining}s more.")
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Too many requests. Please try again in {remaining} seconds."
            )

        # Clean up old requests (outside the time window)
        cutoff_time = current_time - self.period
        requests_list[:] = [ts for ts in requests_list if ts > cutoff_time]

        # Check if rate limit exceeded
        if len(requests_list) >= self.requests:
            # Block the IP
            blocked_until = current_time + self.block_duration
            self.storage[client_ip] = (requests_list, blocked_until)

            logger.warning(f"Rate limit exceeded for IP {client_ip}. Blocked for {self.block_duration}s.")
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Too many requests. Blocked for {self.block_duration} seconds."
            )

        # Add current request
        requests_list.append(current_time)
        self.storage[client_ip] = (requests_list, 0)

        # Process request
        response = await call_next(request)

        # Add rate limit headers
        response.headers["X-RateLimit-Limit"] = str(self.requests)
        response.headers["X-RateLimit-Remaining"] = str(self.requests - len(requests_list))
        response.headers["X-RateLimit-Reset"] = str(int(current_time + self.period))

        return response


# Cleanup task to remove old entries (should be run periodically)
def cleanup_rate_limit_storage(middleware: RateLimitMiddleware):
    """Remove old entries from rate limit storage"""
    current_time = time.time()
    old_ips = []

    for ip, (requests_list, blocked_until) in middleware.storage.items():
        # Remove if no recent requests and not blocked
        if not requests_list and blocked_until < current_time:
            old_ips.append(ip)

    for ip in old_ips:
        del middleware.storage[ip]

    logger.info(f"Cleaned up {len(old_ips)} old IPs from rate limit storage")
