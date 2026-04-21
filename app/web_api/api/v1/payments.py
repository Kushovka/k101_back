"""
Payment endpoints for CryptoCloud and BitHide integration
"""
import logging
from fastapi import APIRouter, Depends, HTTPException, status, Request
from sqlalchemy.ext.asyncio import AsyncSession

from dependencies import get_db_session, get_current_active_user
from models import WebUser
from services.crypto_payment_service import CryptoPaymentService
from services.bithide_payment_service import BitHidePaymentService
from services.plisio_payment_service import PlisioPaymentService
from schemas.payment import (
    CreateInvoiceRequest,
    CreateInvoiceResponse,
    PaymentStatusResponse,
    PaymentHistoryResponse,
    WebhookRequest,
    BitHideWebhookRequest,
    PlisioWebhookRequest,
    PaymentProvider
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/payments", tags=["Payments"])


@router.post(
    "/create-invoice",
    response_model=CreateInvoiceResponse,
    summary="Create payment invoice",
    description="Create payment invoice for depositing funds via CryptoCloud or BitHide"
)
async def create_invoice(
    request_data: CreateInvoiceRequest,
    request: Request,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Create payment invoice

    - **amount**: Amount to deposit (min 100 RUB or 1 USD)
    - **currency**: Currency code (RUB or USD)
    - **provider**: Payment provider (cryptocloud or bithide)

    Returns payment URL and invoice details
    """
    # Get client info
    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")

    # Route to appropriate payment service based on provider
    if request_data.provider == PaymentProvider.bithide:
        service = BitHidePaymentService(db)
        provider_name = "bithide"
    elif request_data.provider == PaymentProvider.plisio:
        service = PlisioPaymentService(db)
        provider_name = "plisio"
    else:
        service = CryptoPaymentService(db)
        provider_name = "cryptocloud"

    payment, error = await service.create_invoice(
        user_id=current_user.id,
        amount=request_data.amount,
        currency=request_data.currency,
        ip_address=ip_address,
        user_agent=user_agent
    )

    if error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=error
        )

    return CreateInvoiceResponse(
        success=True,
        payment_id=payment.id,
        invoice_id=payment.invoice_id,
        order_id=payment.order_id,
        payment_url=payment.payment_url,
        amount=payment.amount_fiat,
        currency=payment.currency,
        expires_at=payment.expires_at,
        message=f"Invoice created via {provider_name}. Please complete payment at the provided URL.",
        provider=provider_name
    )


@router.get(
    "/{payment_id}",
    response_model=PaymentStatusResponse,
    summary="Get payment status",
    description="Get payment status by ID"
)
async def get_payment_status(
    payment_id: int,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """Get payment status"""
    service = CryptoPaymentService(db)
    payment = await service.get_payment(payment_id)

    if not payment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Payment not found"
        )

    # Verify ownership
    if payment.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied"
        )

    return PaymentStatusResponse(
        payment_id=payment.id,
        invoice_id=payment.invoice_id,
        order_id=payment.order_id,
        status=payment.status.value,
        amount_fiat=payment.amount_fiat,
        currency=payment.currency,
        amount_crypto=payment.amount_crypto,
        crypto_currency=payment.crypto_currency,
        payment_url=payment.payment_url,
        created_at=payment.created_at,
        expires_at=payment.expires_at,
        paid_at=payment.paid_at
    )


@router.get(
    "/history",
    response_model=PaymentHistoryResponse,
    summary="Get payment history",
    description="Get user's payment history"
)
async def get_payment_history(
    limit: int = 10,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """Get payment history"""
    service = CryptoPaymentService(db)
    payments = await service.get_user_payments(current_user.id, limit=limit)

    return PaymentHistoryResponse(
        payments=[
            PaymentStatusResponse(
                payment_id=p.id,
                invoice_id=p.invoice_id,
                order_id=p.order_id,
                status=p.status.value,
                amount_fiat=p.amount_fiat,
                currency=p.currency,
                amount_crypto=p.amount_crypto,
                crypto_currency=p.crypto_currency,
                payment_url=p.payment_url,
                created_at=p.created_at,
                expires_at=p.expires_at,
                paid_at=p.paid_at
            )
            for p in payments
        ],
        total=len(payments)
    )


@router.post(
    "/webhook",
    summary="CryptoCloud webhook",
    description="Webhook endpoint for CryptoCloud payment notifications"
)
async def payment_webhook(
    webhook_data: WebhookRequest,
    db: AsyncSession = Depends(get_db_session)
):
    """
    CryptoCloud webhook handler

    Called by CryptoCloud when payment status changes
    """
    service = CryptoPaymentService(db)

    success, error = await service.process_webhook(
        invoice_id=webhook_data.invoice_id,
        status=webhook_data.status,
        amount_crypto=webhook_data.amount_crypto,
        currency_crypto=webhook_data.currency,
        token=webhook_data.token,
        full_payload=webhook_data.dict()
    )

    if not success:
        logger.warning(f"Webhook processing failed: {error}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=error or "Webhook processing failed"
        )

    return {"status": "ok"}


@router.post(
    "/webhook/bithide",
    summary="BitHide webhook",
    description="Webhook endpoint for BitHide transaction notifications"
)
async def bithide_webhook(
    webhook_data: BitHideWebhookRequest,
    db: AsyncSession = Depends(get_db_session)
):
    """
    BitHide webhook handler

    Called by BitHide when a transaction is detected/confirmed
    """
    service = BitHidePaymentService(db)

    success, error = await service.process_webhook(
        transaction_id=webhook_data.Id,
        amount=webhook_data.Amount,
        symbol=webhook_data.Symbol,
        blockchain=webhook_data.Blockchain,
        address=webhook_data.Address,
        label=webhook_data.Label,
        tx_hash=webhook_data.Hash,
        checksum=webhook_data.Checksum,
        full_payload=webhook_data.model_dump()
    )

    if not success:
        logger.warning(f"BitHide webhook processing failed: {error}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=error or "Webhook processing failed"
        )

    return {"status": "ok"}


@router.post(
    "/webhook/plisio",
    summary="Plisio webhook",
    description="Webhook endpoint for Plisio transaction notifications"
)
async def plisio_webhook(
    webhook_data: PlisioWebhookRequest,
    db: AsyncSession = Depends(get_db_session)
):
    """
    Plisio webhook handler

    Called by Plisio when payment status changes
    Note: callback_url must include json=true parameter
    """
    service = PlisioPaymentService(db)

    success, error = await service.process_webhook(
        txn_id=webhook_data.txn_id,
        order_number=webhook_data.order_number,
        status=webhook_data.status,
        amount=webhook_data.amount,
        currency=webhook_data.currency,
        verify_hash=webhook_data.verify_hash,
        full_payload=webhook_data.model_dump()
    )

    if not success:
        logger.warning(f"Plisio webhook processing failed: {error}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=error or "Webhook processing failed"
        )

    return {"status": "ok"}
