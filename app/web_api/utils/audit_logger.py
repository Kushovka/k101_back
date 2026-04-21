"""
Audit logging utility for GDPR compliance.
Records all operations on personal data.
"""
import logging
from typing import Optional, Dict, Any
from datetime import datetime
from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import insert

from models import AuditLog, AuditAction, WebUser

logger = logging.getLogger(__name__)


class AuditLogger:
    """
    Audit logger for GDPR compliance.

    Usage:
        audit = AuditLogger(db, request)
        await audit.log_search(user, "phone", query="+79001234567", results_count=3)
        await audit.log_view_entity(user, entity_id="abc123")
    """

    def __init__(self, db: AsyncSession, request: Optional[Request] = None):
        self.db = db
        self.request = request

    def _get_client_ip(self) -> Optional[str]:
        """Extract client IP from request"""
        if not self.request:
            return None

        # Check X-Forwarded-For header (if behind proxy/Nginx)
        forwarded = self.request.headers.get("X-Forwarded-For")
        if forwarded:
            return forwarded.split(",")[0].strip()

        # Check X-Real-IP header
        real_ip = self.request.headers.get("X-Real-IP")
        if real_ip:
            return real_ip

        # Fallback to direct client
        if self.request.client:
            return self.request.client.host

        return None

    def _get_user_agent(self) -> Optional[str]:
        """Extract user agent from request"""
        if not self.request:
            return None
        return self.request.headers.get("User-Agent", "Unknown")[:512]

    async def _log(
        self,
        action: AuditAction,
        user: Optional[WebUser] = None,
        entity_id: Optional[str] = None,
        raw_file_id: Optional[str] = None,
        search_query: Optional[str] = None,
        results_count: Optional[int] = None,
        metadata: Optional[Dict[str, Any]] = None,
        success: bool = True,
        error_message: Optional[str] = None
    ):
        """Internal method to write audit log"""
        try:
            # Prepare log entry
            log_entry = {
                "user_id": user.id if user else None,
                "username": user.username if user else "SYSTEM",
                "action": action,
                "entity_id": entity_id,
                "raw_file_id": raw_file_id,
                "search_query": search_query,
                "results_count": results_count,
                "ip_address": self._get_client_ip(),
                "user_agent": self._get_user_agent(),
                "timestamp": datetime.utcnow(),
                "metadata": metadata or {},
                "success": success,
                "error_message": error_message
            }

            # Add request metadata if available
            if self.request:
                log_entry["metadata"]["endpoint"] = str(self.request.url.path)
                log_entry["metadata"]["method"] = self.request.method

            # Insert into database
            await self.db.execute(insert(AuditLog).values(**log_entry))
            await self.db.commit()

        except Exception as e:
            logger.error(f"Failed to write audit log: {e}", exc_info=True)
            # Don't raise - audit logging should not break main flow

    # ============================================
    # Search Operations
    # ============================================

    async def log_search(
        self,
        user: WebUser,
        search_type: str,  # "name", "phone", "email", "universal"
        query: str,
        results_count: int = 0,
        metadata: Optional[Dict] = None
    ):
        """Log search operation"""
        action_map = {
            "name": AuditAction.SEARCH_NAME,
            "phone": AuditAction.SEARCH_PHONE,
            "email": AuditAction.SEARCH_EMAIL,
            "universal": AuditAction.SEARCH_UNIVERSAL
        }

        action = action_map.get(search_type, AuditAction.SEARCH_UNIVERSAL)

        await self._log(
            action=action,
            user=user,
            search_query=query,
            results_count=results_count,
            metadata=metadata
        )

    # ============================================
    # Data Access Operations
    # ============================================

    async def log_view_entity(
        self,
        user: WebUser,
        entity_id: str,
        metadata: Optional[Dict] = None
    ):
        """Log entity view"""
        await self._log(
            action=AuditAction.VIEW_ENTITY,
            user=user,
            entity_id=entity_id,
            metadata=metadata
        )

    async def log_view_dossier(
        self,
        user: WebUser,
        entity_id: str,
        metadata: Optional[Dict] = None
    ):
        """Log dossier view"""
        await self._log(
            action=AuditAction.VIEW_DOSSIER,
            user=user,
            entity_id=entity_id,
            metadata=metadata
        )

    async def log_download_dossier(
        self,
        user: WebUser,
        entity_id: str,
        metadata: Optional[Dict] = None
    ):
        """Log dossier download"""
        await self._log(
            action=AuditAction.DOWNLOAD_DOSSIER,
            user=user,
            entity_id=entity_id,
            metadata=metadata
        )

    # ============================================
    # Data Modification Operations
    # ============================================

    async def log_delete_entity(
        self,
        user: WebUser,
        entity_id: str,
        metadata: Optional[Dict] = None
    ):
        """Log entity deletion"""
        await self._log(
            action=AuditAction.DELETE_ENTITY,
            user=user,
            entity_id=entity_id,
            metadata=metadata
        )

    # ============================================
    # File Operations
    # ============================================

    async def log_upload_file(
        self,
        user: WebUser,
        raw_file_id: str,
        metadata: Optional[Dict] = None
    ):
        """Log file upload"""
        await self._log(
            action=AuditAction.UPLOAD_FILE,
            user=user,
            raw_file_id=raw_file_id,
            metadata=metadata
        )

    async def log_delete_file(
        self,
        user: WebUser,
        raw_file_id: str,
        metadata: Optional[Dict] = None
    ):
        """Log file deletion"""
        await self._log(
            action=AuditAction.DELETE_FILE,
            user=user,
            raw_file_id=raw_file_id,
            metadata=metadata
        )

    # ============================================
    # GDPR Operations
    # ============================================

    async def log_data_export(
        self,
        user: WebUser,
        entity_id: Optional[str] = None,
        metadata: Optional[Dict] = None
    ):
        """Log data export request (GDPR right to data portability)"""
        await self._log(
            action=AuditAction.DATA_EXPORT,
            user=user,
            entity_id=entity_id,
            metadata=metadata
        )

    async def log_data_delete_request(
        self,
        user: WebUser,
        entity_id: Optional[str] = None,
        metadata: Optional[Dict] = None
    ):
        """Log data deletion request (GDPR right to be forgotten)"""
        await self._log(
            action=AuditAction.DATA_DELETE_REQUEST,
            user=user,
            entity_id=entity_id,
            metadata=metadata
        )

    # ============================================
    # Authentication Operations
    # ============================================

    async def log_login(
        self,
        user: WebUser,
        success: bool = True,
        error_message: Optional[str] = None
    ):
        """Log login attempt"""
        await self._log(
            action=AuditAction.LOGIN,
            user=user,
            success=success,
            error_message=error_message
        )

    async def log_logout(self, user: WebUser):
        """Log logout"""
        await self._log(
            action=AuditAction.LOGOUT,
            user=user
        )


# ============================================
# Dependency for FastAPI
# ============================================

def get_audit_logger(db: AsyncSession, request: Request) -> AuditLogger:
    """Dependency to inject AuditLogger into endpoints"""
    return AuditLogger(db, request)
