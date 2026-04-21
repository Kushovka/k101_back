"""
Internal API endpoints for Telegram Bot integration
Protected with X-Internal-API-Key header

These endpoints are called by Telegram Bot to interact with Web API.
"""
import logging
from typing import Optional
from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException, status, Header
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from pydantic import BaseModel

from dependencies import get_db_session
from config import settings
from models import RegistrationRequest, WebUser
from services.appeal_service import AppealService
from services.crypto_payment_service import CryptoPaymentService
from services.bithide_payment_service import BitHidePaymentService
from services.plisio_payment_service import PlisioPaymentService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/internal/telegram", tags=["Internal - Telegram"])


# ============================================================================
# Schemas
# ============================================================================

class CreateRegistrationRequestRequest(BaseModel):
    telegram_id: int
    telegram_username: Optional[str] = None


class CreateRegistrationRequestResponse(BaseModel):
    success: bool
    request_id: int
    status: str
    message: str
    rejection_reason: Optional[str] = None


class RegistrationStatusResponse(BaseModel):
    """Response for registration status check"""
    status: str  # "pending", "approved", "rejected", "not_found"
    rejection_reason: Optional[str] = None


class CreatePaymentInvoiceRequest(BaseModel):
    telegram_id: int
    amount: float
    currency: str = "RUB"
    provider: str = "plisio"  # cryptocloud, bithide or plisio


class CreatePaymentInvoiceResponse(BaseModel):
    success: bool
    payment_id: Optional[int] = None
    invoice_id: Optional[str] = None
    order_id: Optional[str] = None
    payment_url: Optional[str] = None
    amount: Optional[Decimal] = None
    currency: Optional[str] = None
    expires_at: Optional[str] = None
    message: str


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
        logger.warning(f"Invalid Internal API Key attempt")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid Internal API Key"
        )


# ============================================================================
# Endpoints
# ============================================================================

@router.post(
    "/registration-request",
    response_model=CreateRegistrationRequestResponse,
    summary="Create registration request (Telegram V2)",
    description="Create registration request for admin moderation. Called by Telegram bot."
)
async def create_registration_request(
    request: CreateRegistrationRequestRequest,
    db: AsyncSession = Depends(get_db_session),
    _: None = Depends(verify_internal_api_key)
):
    """
    Create registration request (Telegram V2)

    Called by Telegram bot when user executes /register command.
    Creates registration_request in DB for admin moderation.

    Security: Protected with Internal API Key

    Args:
        request: telegram_id and telegram_username
        db: Database session

    Returns:
        {
            "success": True,
            "request_id": 123,
            "status": "pending",
            "message": "Registration request created"
        }

    Raises:
        400: Request already exists
    """
    logger.info(f"Creating registration request for telegram_id={request.telegram_id}")

    # Check if registration request already exists
    existing_query = select(RegistrationRequest).where(
        RegistrationRequest.telegram_id == request.telegram_id
    )
    existing_result = await db.execute(existing_query)
    existing_request = existing_result.scalar_one_or_none()

    if existing_request:
        logger.info(
            f"Registration request already exists for telegram_id={request.telegram_id}, "
            f"status={existing_request.status}"
        )

        return CreateRegistrationRequestResponse(
            success=True,
            request_id=existing_request.id,
            status=existing_request.status,
            message=f"Registration request already exists with status: {existing_request.status}",
            rejection_reason=existing_request.rejection_reason if existing_request.status == "rejected" else None
        )

    # Create new registration request
    new_request = RegistrationRequest(
        telegram_id=request.telegram_id,
        telegram_username=request.telegram_username,
        status="pending"
    )

    db.add(new_request)
    await db.commit()
    await db.refresh(new_request)

    logger.info(
        f"Registration request created: ID={new_request.id}, "
        f"telegram_id={request.telegram_id}"
    )

    return CreateRegistrationRequestResponse(
        success=True,
        request_id=new_request.id,
        status="pending",
        message="Registration request created successfully"
    )


@router.get(
    "/registration-status/{telegram_id}",
    response_model=RegistrationStatusResponse,
    summary="Get registration status (Telegram Bot)",
    description="Get registration status for Telegram user. Called by Telegram bot to check if user is approved."
)
async def get_registration_status(
    telegram_id: int,
    db: AsyncSession = Depends(get_db_session),
    _: None = Depends(verify_internal_api_key)
):
    """
    Get registration status for Telegram user

    Called by Telegram bot to check if user is approved before allowing
    access to protected features (search, payments, etc.)

    Security: Protected with Internal API Key

    Args:
        telegram_id: Telegram user ID
        db: Database session

    Returns:
        {
            "status": "pending|approved|rejected|not_found",
            "rejection_reason": "..." (only for rejected)
        }
    """
    logger.info(f"Checking registration status for telegram_id={telegram_id}")

    query = select(RegistrationRequest).where(
        RegistrationRequest.telegram_id == telegram_id
    )
    result = await db.execute(query)
    registration_request = result.scalar_one_or_none()

    if not registration_request:
        logger.info(f"No registration request found for telegram_id={telegram_id}")
        return RegistrationStatusResponse(status="not_found")

    logger.info(
        f"Registration status for telegram_id={telegram_id}: {registration_request.status}"
    )

    return RegistrationStatusResponse(
        status=registration_request.status,
        rejection_reason=registration_request.rejection_reason if registration_request.status == "rejected" else None
    )


@router.post(
    "/create-payment-invoice",
    response_model=CreatePaymentInvoiceResponse,
    summary="Create payment invoice (Telegram Bot)",
    description="Create payment invoice for Telegram user via CryptoCloud or BitHide. Called by Telegram bot."
)
async def create_payment_invoice(
    request: CreatePaymentInvoiceRequest,
    db: AsyncSession = Depends(get_db_session),
    _: None = Depends(verify_internal_api_key)
):
    """
    Create payment invoice for Telegram user

    Called by Telegram bot when user wants to deposit funds.
    Creates invoice via CryptoCloud or BitHide and returns payment URL.

    Security: Protected with Internal API Key

    Args:
        request: telegram_id, amount, currency, provider
        db: Database session

    Returns:
        {
            "success": True,
            "payment_id": 123,
            "invoice_id": "CC-...",
            "payment_url": "https://...",
            "expires_at": "2026-01-07T12:00:00Z"
        }

    Raises:
        400: Invalid amount or user not found
        403: User is blocked
        500: Payment gateway API error
    """
    logger.info(
        f"Creating payment invoice for telegram_id={request.telegram_id}, "
        f"amount={request.amount} {request.currency}, provider={request.provider}"
    )

    # Find user by telegram_id
    user_query = select(WebUser).where(WebUser.telegram_id == request.telegram_id)
    user_result = await db.execute(user_query)
    user = user_result.scalar_one_or_none()

    if not user:
        logger.warning(f"User not found for telegram_id={request.telegram_id}")
        return CreatePaymentInvoiceResponse(
            success=False,
            message="User not found. Please link your Telegram account first using /link command."
        )

    # Check if user is blocked
    if user.is_blocked:
        logger.warning(f"Blocked user attempted payment: telegram_id={request.telegram_id}")
        return CreatePaymentInvoiceResponse(
            success=False,
            message="Your account is blocked. Please contact support."
        )

    # Select payment service based on provider
    if request.provider.lower() == "plisio":
        service = PlisioPaymentService(db)
    elif request.provider.lower() == "bithide":
        service = BitHidePaymentService(db)
    else:
        service = CryptoPaymentService(db)

    payment, error = await service.create_invoice(
        user_id=user.id,
        amount=request.amount,
        currency=request.currency,
        ip_address=None,  # Not available from internal API
        user_agent=f"TelegramBot/telegram_id={request.telegram_id}/provider={request.provider}"
    )

    if error:
        logger.error(
            f"Error creating payment for telegram_id={request.telegram_id}: {error}"
        )
        return CreatePaymentInvoiceResponse(
            success=False,
            message=error
        )

    logger.info(
        f"Payment invoice created: payment_id={payment.id}, "
        f"invoice_id={payment.invoice_id}, telegram_id={request.telegram_id}"
    )

    return CreatePaymentInvoiceResponse(
        success=True,
        payment_id=payment.id,
        invoice_id=payment.invoice_id,
        order_id=payment.order_id,
        payment_url=payment.payment_url,
        amount=payment.amount_fiat,
        currency=payment.currency,
        expires_at=payment.expires_at.isoformat() if payment.expires_at else None,
        message="Invoice created successfully"
    )


# ============================================================================
# Appeals (support tickets from Telegram bot)
# ============================================================================

class CreateAppealInternalRequest(BaseModel):
    telegram_id: int
    telegram_username: Optional[str] = None
    category: str = "general"  # general, billing, technical, data_error, other
    subject: str
    message: str


class CreateAppealInternalResponse(BaseModel):
    success: bool
    appeal_id: int
    message: str


@router.post(
    "/appeals",
    response_model=CreateAppealInternalResponse,
    summary="Create appeal from Telegram bot (internal)",
)
async def create_appeal_internal(
    request: CreateAppealInternalRequest,
    db: AsyncSession = Depends(get_db_session),
    x_internal_api_key: str = Header(..., alias="X-Internal-API-Key"),
):
    if x_internal_api_key != settings.internal_api_key:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid API key")

    # Try to find linked web user
    result = await db.execute(
        select(WebUser).where(WebUser.telegram_id == request.telegram_id)
    )
    web_user = result.scalar_one_or_none()

    service = AppealService(db)
    appeal = await service.create_appeal(
        category=request.category,
        subject=request.subject,
        message=request.message,
        web_user_id=web_user.id if web_user else None,
        telegram_user_id=request.telegram_id,
        telegram_username=request.telegram_username,
        source="telegram",
    )

    logger.info(
        f"Telegram appeal #{appeal.id} created: telegram_id={request.telegram_id}, "
        f"category={request.category}"
    )

    return CreateAppealInternalResponse(
        success=True,
        appeal_id=appeal.id,
        message="Appeal created successfully"
    )
