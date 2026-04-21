"""
Audit Logging Middleware for K101
Logs all search queries and API actions for compliance and security auditing
"""

import logging
import time
import json
import re
from typing import Optional, Dict, Any
from datetime import datetime
from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.datastructures import Headers
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text

logger = logging.getLogger(__name__)


class AuditLoggerMiddleware(BaseHTTPMiddleware):
    """
    Middleware for logging audit trail of API requests.

    Logs:
    - Search queries (name, phone, email, cascade)
    - File uploads/downloads
    - User authentication actions
    - Admin actions
    """

    # Paths that should be audited
    AUDIT_PATHS = [
        "/api/v1/search",
        "/api/v1/cascade",
        "/api/v1/files/upload",
        "/api/v1/files/download",
        "/api/v1/auth/login",
        "/api/v1/auth/register",
        "/api/v1/users",
        "/api/v1/admin",
    ]

    # Paths to exclude from audit logging
    EXCLUDE_PATHS = [
        "/health",
        "/metrics",
        "/docs",
        "/redoc",
        "/openapi.json",
    ]

    def __init__(self, app, db_session_factory=None):
        super().__init__(app)
        self.db_session_factory = db_session_factory

    async def dispatch(self, request: Request, call_next):
        """Process request and log audit trail"""

        # Skip health checks and static files
        if self._should_skip_audit(request):
            return await call_next(request)

        # Capture request details
        start_time = time.time()
        user_id = await self._get_user_id(request)
        ip_address = self._get_client_ip(request)
        user_agent = request.headers.get("user-agent", "")

        # Get request body if applicable
        request_body = await self._get_request_body(request)

        # Process request
        response: Response = await call_next(request)

        # Calculate duration
        duration_ms = int((time.time() - start_time) * 1000)

        # Only log if path matches audit criteria
        if self._should_audit(request):
            await self._log_audit_event(
                request_method=request.method,
                request_path=str(request.url.path),
                request_params=dict(request.query_params),
                request_body=request_body,
                response_status=response.status_code,
                user_id=user_id,
                ip_address=ip_address,
                user_agent=user_agent,
                duration_ms=duration_ms,
            )

        return response

    def _should_skip_audit(self, request: Request) -> bool:
        """Check if request should skip audit logging"""
        path = str(request.url.path)
        return any(excluded in path for excluded in self.EXCLUDE_PATHS)

    def _should_audit(self, request: Request) -> bool:
        """Check if request path should be audited"""
        path = str(request.url.path)
        return any(audit_path in path for audit_path in self.AUDIT_PATHS)

    async def _get_user_id(self, request: Request) -> Optional[int]:
        """Extract user ID from request (JWT token or session)"""
        try:
            # Try to get from request state (set by auth dependency)
            if hasattr(request.state, "user"):
                return request.state.user.id

            # Try to parse JWT token
            auth_header = request.headers.get("authorization", "")
            if auth_header.startswith("Bearer "):
                # Token parsing would happen in auth dependency
                # Here we just check if it exists
                return None  # Will be set by auth dependency

        except Exception as e:
            logger.warning(f"Failed to extract user ID: {e}")

        return None

    def _get_client_ip(self, request: Request) -> str:
        """Get real client IP (handles proxies)"""
        # Check X-Forwarded-For header (from Nginx)
        forwarded_for = request.headers.get("x-forwarded-for")
        if forwarded_for:
            # Take first IP (real client)
            return forwarded_for.split(",")[0].strip()

        # Check X-Real-IP header
        real_ip = request.headers.get("x-real-ip")
        if real_ip:
            return real_ip

        # Fallback to direct client
        if request.client:
            return request.client.host

        return "unknown"

    async def _get_request_body(self, request: Request) -> Optional[Dict[str, Any]]:
        """Get and parse request body (for POST/PUT requests)"""
        if request.method not in ["POST", "PUT", "PATCH"]:
            return None

        try:
            # Get content type
            content_type = request.headers.get("content-type", "")

            if "application/json" in content_type:
                # Read body (need to cache it for downstream)
                body = await request.body()

                # Re-create request body for downstream handlers
                async def receive():
                    return {"type": "http.request", "body": body}

                request._receive = receive

                # Parse JSON
                if body:
                    return json.loads(body.decode("utf-8"))

        except Exception as e:
            logger.warning(f"Failed to parse request body: {e}")

        return None

    def _mask_sensitive_data(self, data: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Mask sensitive information in request data"""
        if not data:
            return None

        masked = data.copy()

        # Sensitive fields to mask
        sensitive_fields = [
            "password",
            "token",
            "secret",
            "api_key",
            "credit_card",
            "ssn",
        ]

        # Partially mask search queries (show first 3 chars for audit)
        search_fields = ["phone", "email", "name", "query"]

        for key, value in masked.items():
            key_lower = key.lower()

            # Full masking for passwords/tokens
            if any(sensitive in key_lower for sensitive in sensitive_fields):
                masked[key] = "***MASKED***"

            # Partial masking for search queries
            elif any(search in key_lower for search in search_fields):
                if isinstance(value, str) and len(value) > 3:
                    # Show first 3 chars, mask the rest
                    masked[key] = value[:3] + "*" * (len(value) - 3)

        return masked

    async def _log_audit_event(
        self,
        request_method: str,
        request_path: str,
        request_params: Dict[str, Any],
        request_body: Optional[Dict[str, Any]],
        response_status: int,
        user_id: Optional[int],
        ip_address: str,
        user_agent: str,
        duration_ms: int,
    ):
        """Write audit log entry to database"""
        try:
            # Mask sensitive data
            masked_body = self._mask_sensitive_data(request_body)

            # Determine action type
            action_type = self._classify_action(request_path, request_method)

            # Build audit entry
            audit_data = {
                "user_id": user_id,
                "action_type": action_type,
                "request_method": request_method,
                "request_path": request_path,
                "request_params": json.dumps(request_params) if request_params else None,
                "request_body": json.dumps(masked_body) if masked_body else None,
                "response_status": response_status,
                "ip_address": ip_address,
                "user_agent": user_agent[:500],  # Limit length
                "duration_ms": duration_ms,
                "created_at": datetime.utcnow(),
            }

            # Log to database
            if self.db_session_factory:
                await self._write_to_database(audit_data)
            else:
                # Fallback: log to file
                logger.info(f"AUDIT: {json.dumps(audit_data, default=str)}")

        except Exception as e:
            logger.error(f"Failed to write audit log: {e}", exc_info=True)

    def _classify_action(self, path: str, method: str) -> str:
        """Classify the type of action for audit log"""
        if "/search" in path:
            return "search"
        elif "/cascade" in path:
            return "cascade_search"
        elif "/upload" in path:
            return "file_upload"
        elif "/download" in path:
            return "file_download"
        elif "/login" in path:
            return "login"
        elif "/register" in path:
            return "register"
        elif "/users" in path and method == "POST":
            return "user_create"
        elif "/users" in path and method == "PUT":
            return "user_update"
        elif "/users" in path and method == "DELETE":
            return "user_delete"
        elif "/admin" in path:
            return "admin_action"
        else:
            return "other"

    async def _write_to_database(self, audit_data: Dict[str, Any]):
        """Write audit entry to PostgreSQL"""
        try:
            async with self.db_session_factory() as session:
                # Use raw SQL to avoid ORM dependency
                query = text("""
                    INSERT INTO audit_logs (
                        user_id, action_type, request_method, request_path,
                        request_params, request_body, response_status,
                        ip_address, user_agent, duration_ms, created_at
                    ) VALUES (
                        :user_id, :action_type, :request_method, :request_path,
                        :request_params, :request_body, :response_status,
                        :ip_address, :user_agent, :duration_ms, :created_at
                    )
                """)

                await session.execute(query, audit_data)
                await session.commit()

        except Exception as e:
            logger.error(f"Failed to write audit log to database: {e}")
            # Don't raise - audit logging should not break requests
