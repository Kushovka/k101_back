"""
Telegram integration API endpoints
Protected with X-Internal-API-Key header

These endpoints are called by Telegram Bot for registration and linking flow.
"""
import logging
from typing import Optional
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, status, Header
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from pydantic import BaseModel, Field

from dependencies import get_db_session
from config import settings
from models import RegistrationRequest, WebUser, TelegramLinkToken

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/telegram", tags=["Telegram"])


# ============================================================================
# Schemas
# ============================================================================

class CreateLinkTokenRequest(BaseModel):
    """Request to create link token (registration request)"""
    telegram_id: int = Field(..., description="Telegram user ID")
    telegram_username: Optional[str] = Field(None, description="Telegram username")


class CreateLinkTokenResponse(BaseModel):
    """Response after creating/checking link token"""
    success: bool
    status: str = Field(..., description="Status: pending, approved, rejected")
    message: str
    request_id: int
    already_approved: Optional[bool] = None
    username: Optional[str] = None


class LinkStatusResponse(BaseModel):
    """Response for link status check"""
    linked: bool
    web_user_id: Optional[int] = None
    username: Optional[str] = None
    linked_at: Optional[datetime] = None
    registration_status: Optional[str] = None


class VerifyLinkTokenRequest(BaseModel):
    """Request to verify and complete Telegram link"""
    token: str = Field(..., description="Link token from deep link")
    telegram_id: int = Field(..., description="Telegram user ID")
    telegram_username: Optional[str] = Field(None, description="Telegram username")


class VerifyLinkTokenResponse(BaseModel):
    """Response after verifying link token"""
    success: bool
    message: str
    username: Optional[str] = None
    web_user_id: Optional[int] = None


# ============================================================================
# Dependencies
# ============================================================================

async def verify_internal_api_key(x_internal_api_key: Optional[str] = Header(None)):
    """Verify Internal API Key from header"""
    if not x_internal_api_key:
        logger.warning("Internal API call without X-Internal-API-Key header")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-Internal-API-Key header"
        )

    expected_key = settings.internal_api_key
    if x_internal_api_key != expected_key:
        logger.warning("Invalid Internal API Key attempt")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid Internal API Key"
        )


# ============================================================================
# Endpoints
# ============================================================================

@router.post(
    "/create-link-token",
    response_model=CreateLinkTokenResponse,
    summary="Create link token (registration request)",
    description="Create or check registration request. Called by Telegram bot when user executes /link command."
)
async def create_link_token(
    request: CreateLinkTokenRequest,
    db: AsyncSession = Depends(get_db_session),
    _: None = Depends(verify_internal_api_key)
):
    """
    Create link token (registration request)

    Flow:
    1. Check if RegistrationRequest exists for telegram_id
    2. If exists - return existing status
    3. If not exists - create new RegistrationRequest with status="pending"

    Note: This endpoint does NOT return link_url. The link is sent after admin approval.
    """
    telegram_id = request.telegram_id
    telegram_username = request.telegram_username

    logger.info(f"create_link_token called for telegram_id={telegram_id}")

    # Check if RegistrationRequest already exists
    result = await db.execute(
        select(RegistrationRequest).where(
            RegistrationRequest.telegram_id == telegram_id
        )
    )
    existing_request = result.scalar_one_or_none()

    if existing_request:
        # Request already exists
        logger.info(
            f"Registration request already exists: "
            f"telegram_id={telegram_id}, status={existing_request.status}"
        )

        if existing_request.status == "pending":
            return CreateLinkTokenResponse(
                success=True,
                status="pending",
                message="Registration request already submitted. Wait for admin approval.",
                request_id=existing_request.id
            )
        elif existing_request.status == "approved":
            # Check if user created account
            user_result = await db.execute(
                select(WebUser).where(WebUser.telegram_id == telegram_id)
            )
            user = user_result.scalar_one_or_none()

            if user:
                return CreateLinkTokenResponse(
                    success=False,
                    status="approved",
                    message="Your registration is already approved. Use /login to access your account.",
                    request_id=existing_request.id,
                    already_approved=True,
                    username=user.username
                )
            else:
                # Approved but user not created yet (token not used)
                return CreateLinkTokenResponse(
                    success=True,
                    status="approved",
                    message="Registration approved. Check your messages for the setup link.",
                    request_id=existing_request.id,
                    already_approved=True
                )
        elif existing_request.status == "rejected":
            return CreateLinkTokenResponse(
                success=False,
                status="rejected",
                message=f"Your registration was rejected: {existing_request.rejection_reason or 'No reason provided'}",
                request_id=existing_request.id
            )
        else:
            return CreateLinkTokenResponse(
                success=False,
                status=existing_request.status,
                message=f"Unknown status: {existing_request.status}",
                request_id=existing_request.id
            )

    # Create new RegistrationRequest
    new_request = RegistrationRequest(
        telegram_id=telegram_id,
        telegram_username=telegram_username,
        status="pending"
    )

    db.add(new_request)
    await db.commit()
    await db.refresh(new_request)

    logger.info(f"Created new registration request: id={new_request.id}, telegram_id={telegram_id}")

    return CreateLinkTokenResponse(
        success=True,
        status="pending",
        message="Registration request submitted. Wait for admin approval.",
        request_id=new_request.id
    )


@router.get(
    "/link-status/{telegram_id}",
    response_model=LinkStatusResponse,
    summary="Check link status",
    description="Check if Telegram account is linked to Web account. Called by Telegram bot."
)
async def get_link_status(
    telegram_id: int,
    db: AsyncSession = Depends(get_db_session),
    _: None = Depends(verify_internal_api_key)
):
    """
    Check if Telegram account is linked to Web account

    Returns:
    - linked=True if WebUser exists with this telegram_id
    - linked=False if not linked, with registration_status if request exists
    """
    logger.info(f"get_link_status called for telegram_id={telegram_id}")

    # Check if user exists with telegram_id
    user_result = await db.execute(
        select(WebUser).where(WebUser.telegram_id == telegram_id)
    )
    user = user_result.scalar_one_or_none()

    if user:
        logger.info(f"User found for telegram_id={telegram_id}: username={user.username}")
        return LinkStatusResponse(
            linked=True,
            web_user_id=user.id,
            username=user.username,
            linked_at=user.registration_date
        )

    # Check registration request status
    req_result = await db.execute(
        select(RegistrationRequest).where(
            RegistrationRequest.telegram_id == telegram_id
        )
    )
    req = req_result.scalar_one_or_none()

    if req:
        logger.info(f"Registration request found for telegram_id={telegram_id}: status={req.status}")
        return LinkStatusResponse(
            linked=False,
            registration_status=req.status
        )

    # No user, no request - new user who hasn't registered yet
    logger.info(f"No user or registration request found for telegram_id={telegram_id}")
    return LinkStatusResponse(
        linked=False,
        registration_status=None
    )


@router.post(
    "/verify-link-token",
    response_model=VerifyLinkTokenResponse,
    summary="Verify and complete Telegram link",
    description="Verify link token and bind Telegram account to existing Web account. Called by Telegram bot."
)
async def verify_link_token(
    request: VerifyLinkTokenRequest,
    db: AsyncSession = Depends(get_db_session),
    _: None = Depends(verify_internal_api_key)
):
    """
    Verify link token and complete Telegram account linking.

    Flow:
    1. User generates link token via POST /users/link-telegram
    2. User clicks deep link and opens Telegram bot
    3. Telegram bot calls this endpoint with token and telegram_id
    4. This endpoint validates token and updates user's telegram_id

    Returns success status and user info.
    """
    token = request.token
    telegram_id = request.telegram_id
    telegram_username = request.telegram_username

    logger.info(f"verify_link_token called: telegram_id={telegram_id}, token={token[:8]}...")

    # Find token
    result = await db.execute(
        select(TelegramLinkToken).where(TelegramLinkToken.token == token)
    )
    link_token = result.scalar_one_or_none()

    if not link_token:
        logger.warning(f"Link token not found: {token[:8]}...")
        return VerifyLinkTokenResponse(
            success=False,
            message="Invalid link token. Please generate a new link."
        )

    # Check if token is already used
    if link_token.is_used:
        logger.warning(f"Link token already used: {token[:8]}...")
        return VerifyLinkTokenResponse(
            success=False,
            message="Link token already used. Please generate a new link."
        )

    # Check if token is expired
    now = datetime.now(timezone.utc)
    expires_at = link_token.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)

    if expires_at < now:
        logger.warning(f"Link token expired: {token[:8]}...")
        return VerifyLinkTokenResponse(
            success=False,
            message="Link token expired. Please generate a new link."
        )

    # Check if telegram_id is already linked to another user
    existing_user_result = await db.execute(
        select(WebUser).where(WebUser.telegram_id == telegram_id)
    )
    existing_user = existing_user_result.scalar_one_or_none()

    if existing_user:
        logger.warning(
            f"Telegram ID {telegram_id} already linked to user {existing_user.username}"
        )
        return VerifyLinkTokenResponse(
            success=False,
            message=f"This Telegram account is already linked to user '{existing_user.username}'."
        )

    # Get user to link
    user_result = await db.execute(
        select(WebUser).where(WebUser.id == link_token.user_id)
    )
    user = user_result.scalar_one_or_none()

    if not user:
        logger.error(f"User not found for link token: user_id={link_token.user_id}")
        return VerifyLinkTokenResponse(
            success=False,
            message="User not found. Please contact support."
        )

    # Check if user already has Telegram linked
    if user.telegram_id:
        logger.warning(f"User {user.username} already has Telegram linked: {user.telegram_id}")
        return VerifyLinkTokenResponse(
            success=False,
            message="Your account already has a Telegram account linked."
        )

    # Link Telegram to user
    user.telegram_id = telegram_id
    user.telegram_username = telegram_username

    # Mark token as used
    link_token.is_used = True
    link_token.linked_telegram_id = telegram_id
    link_token.linked_at = now

    await db.commit()

    logger.info(
        f"Successfully linked Telegram to user: "
        f"user={user.username} (ID: {user.id}), telegram_id={telegram_id}"
    )

    return VerifyLinkTokenResponse(
        success=True,
        message=f"Telegram successfully linked to account '{user.username}'!",
        username=user.username,
        web_user_id=user.id
    )
