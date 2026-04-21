"""
Service for managing Telegram registration requests (V2)
"""
import logging
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict, Any
from sqlalchemy import select, func, or_
from sqlalchemy.ext.asyncio import AsyncSession
from models import RegistrationRequest, WebUser, UserRole
from passlib.context import CryptContext

logger = logging.getLogger(__name__)

# Password hashing
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


class RegistrationService:
    """Service for managing registration requests"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_registration_requests(
        self,
        page: int = 1,
        page_size: int = 20,
        status_filter: Optional[str] = None,
        search: Optional[str] = None
    ) -> tuple[List[Dict[str, Any]], int]:
        """
        Get list of registration requests with filters.

        Args:
            page: Page number (1-indexed)
            page_size: Results per page
            status_filter: Filter by status (pending, approved, rejected)
            search: Search in telegram_username

        Returns:
            Tuple of (list of requests, total count)
        """
        # Build query
        query = select(RegistrationRequest)

        # Apply filters
        if status_filter:
            query = query.where(RegistrationRequest.status == status_filter)

        if search:
            query = query.where(
                RegistrationRequest.telegram_username.ilike(f"%{search}%")
            )

        # Get total count
        count_query = select(func.count()).select_from(query.subquery())
        result = await self.db.execute(count_query)
        total_count = result.scalar() or 0

        # Apply ordering and pagination
        query = query.order_by(RegistrationRequest.created_at.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        # Execute
        result = await self.db.execute(query)
        requests = result.scalars().all()

        # Convert to dicts
        requests_data = [
            {
                "id": req.id,
                "telegram_id": req.telegram_id,
                "telegram_username": req.telegram_username,
                "status": req.status,
                "reviewed_by_admin_id": req.reviewed_by_admin_id,
                "rejection_reason": req.rejection_reason,
                "created_at": req.created_at,
                "reviewed_at": req.reviewed_at
            }
            for req in requests
        ]

        return requests_data, total_count

    async def approve_request(
        self,
        request_id: int,
        admin_id: int
    ) -> tuple[bool, Optional[str], Optional[int], Optional[int]]:
        """
        Approve registration request and create web_user.

        Args:
            request_id: ID of registration request
            admin_id: ID of admin approving the request

        Returns:
            Tuple of (success, error_message, user_id, telegram_id)
        """
        # Get request
        query = select(RegistrationRequest).where(RegistrationRequest.id == request_id)
        result = await self.db.execute(query)
        reg_request = result.scalar_one_or_none()

        if not reg_request:
            return False, "Registration request not found", None, None

        if reg_request.status != "pending":
            return False, f"Request already {reg_request.status}", None, None

        # Check if telegram_id already has a user
        existing_user_query = select(WebUser).where(
            WebUser.telegram_id == reg_request.telegram_id
        )
        result = await self.db.execute(existing_user_query)
        existing_user = result.scalar_one_or_none()

        if existing_user:
            return False, "User with this Telegram ID already exists", None, None

        # Generate link token for account creation on frontend
        import secrets
        link_token = secrets.token_urlsafe(32)
        link_token_expires_at = datetime.now(timezone.utc) + timedelta(hours=24)  # 24 hours

        # Update request status and set link token
        reg_request.status = "approved"
        reg_request.reviewed_by_admin_id = admin_id
        reg_request.reviewed_at = datetime.now(timezone.utc)
        reg_request.link_token = link_token
        reg_request.link_token_expires_at = link_token_expires_at
        reg_request.link_token_used = False

        try:
            await self.db.commit()
            await self.db.refresh(reg_request)
            logger.info(
                f"Registration approved: request_id={request_id}, "
                f"telegram_id={reg_request.telegram_id}, link_token generated"
            )
            # Return: success, message (link_token), None (no user_id yet), telegram_id
            return True, link_token, None, reg_request.telegram_id

        except Exception as e:
            await self.db.rollback()
            logger.error(f"Error approving registration: {e}", exc_info=True)
            return False, f"Database error: {str(e)}", None, None

    async def reject_request(
        self,
        request_id: int,
        admin_id: int,
        reason: Optional[str] = None
    ) -> tuple[bool, Optional[str], Optional[int]]:
        """
        Reject registration request.

        Args:
            request_id: ID of registration request
            admin_id: ID of admin rejecting the request
            reason: Optional rejection reason

        Returns:
            Tuple of (success, error_message, telegram_id)
        """
        # Get request
        query = select(RegistrationRequest).where(RegistrationRequest.id == request_id)
        result = await self.db.execute(query)
        reg_request = result.scalar_one_or_none()

        if not reg_request:
            return False, "Registration request not found", None

        if reg_request.status != "pending":
            return False, f"Request already {reg_request.status}", None

        # Update request status
        reg_request.status = "rejected"
        reg_request.reviewed_by_admin_id = admin_id
        reg_request.reviewed_at = datetime.now(timezone.utc)
        reg_request.rejection_reason = reason

        try:
            await self.db.commit()
            logger.info(
                f"Registration rejected: request_id={request_id}, "
                f"telegram_id={reg_request.telegram_id}, reason={reason}"
            )
            return True, None, reg_request.telegram_id

        except Exception as e:
            await self.db.rollback()
            logger.error(f"Error rejecting registration: {e}", exc_info=True)
            return False, f"Database error: {str(e)}", None

    async def get_request_by_telegram_id(
        self,
        telegram_id: int
    ) -> Optional[RegistrationRequest]:
        """
        Get registration request by telegram_id.

        Args:
            telegram_id: Telegram user ID

        Returns:
            RegistrationRequest or None
        """
        query = select(RegistrationRequest).where(
            RegistrationRequest.telegram_id == telegram_id
        )
        result = await self.db.execute(query)
        return result.scalar_one_or_none()
