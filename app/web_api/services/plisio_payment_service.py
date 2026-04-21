"""
Plisio Payment Service
Handles invoice creation, status checking, and balance crediting via Plisio API
"""
import logging
import secrets
import time
import hashlib
import hmac
import json
from decimal import Decimal
from typing import Optional, Tuple, Dict, Any
from datetime import datetime, timedelta
import httpx
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from models import CryptoPayment, PaymentStatus, WebUser, WebhookLog
from config import settings

logger = logging.getLogger(__name__)


def _convert_decimals_to_float(obj: Any) -> Any:
    """
    Recursively convert Decimal objects to float for JSON serialization
    """
    if isinstance(obj, Decimal):
        return float(obj)
    elif isinstance(obj, dict):
        return {key: _convert_decimals_to_float(value) for key, value in obj.items()}
    elif isinstance(obj, (list, tuple)):
        return [_convert_decimals_to_float(item) for item in obj]
    return obj


class PlisioPaymentService:
    """Service for Plisio payment operations"""

    def __init__(self, db_session: AsyncSession):
        self.db = db_session
        self.api_url = settings.plisio_api_url
        self.api_key = settings.plisio_api_key
        self.callback_secret = settings.plisio_api_key  # Plisio uses API key as secret

    def _generate_order_id(self, user_id: int) -> str:
        """
        Generate unique order ID
        Format: PLS_{user_id}_{timestamp}_{random}
        """
        timestamp = int(time.time())
        random_suffix = secrets.token_hex(4)
        return f"PLS_{user_id}_{timestamp}_{random_suffix}"

    async def _check_rate_limit(self, user_id: int) -> Tuple[bool, Optional[str]]:
        """
        Check if user exceeded payment creation rate limit
        Returns: (allowed, error_message)
        """
        one_hour_ago = datetime.utcnow() - timedelta(hours=1)
        stmt = select(func.count()).select_from(CryptoPayment).where(
            CryptoPayment.user_id == user_id,
            CryptoPayment.created_at >= one_hour_ago,
            CryptoPayment.status.in_([PaymentStatus.pending, PaymentStatus.processing])
        )
        result = await self.db.execute(stmt)
        count = result.scalar() or 0

        if count >= settings.payment_rate_limit_per_user:
            return False, f"Too many pending invoices. Please wait or complete existing payments."

        return True, None

    async def create_invoice(
        self,
        user_id: int,
        amount: Decimal,
        currency: str = "USD",
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None
    ) -> Tuple[Optional[CryptoPayment], Optional[str]]:
        """
        Create Plisio invoice via /invoices/new

        Args:
            user_id: User ID
            amount: Amount in fiat currency
            currency: Currency code (RUB or USD)
            ip_address: User IP address
            user_agent: User agent string

        Returns:
            Tuple of (CryptoPayment, error_message)
        """
        # Validate amount
        min_amount = Decimal(str(settings.payment_min_deposit_rub)) if currency == "RUB" else Decimal(str(settings.payment_min_deposit_usd))
        max_amount = Decimal(str(settings.payment_max_deposit_rub)) if currency == "RUB" else Decimal(str(settings.payment_max_deposit_usd))

        if amount < min_amount:
            return None, f"Minimum deposit is {min_amount} {currency}"
        if amount > max_amount:
            return None, f"Maximum deposit is {max_amount} {currency}"

        # Check rate limit
        allowed, error = await self._check_rate_limit(user_id)
        if not allowed:
            return None, error

        # Verify user exists
        stmt = select(WebUser).where(WebUser.id == user_id)
        result = await self.db.execute(stmt)
        user = result.scalar_one_or_none()
        if not user:
            return None, "User not found"

        # Generate order ID
        order_id = self._generate_order_id(user_id)

        # Create invoice via Plisio API
        try:
            # Build callback URL with json=true for JSON format
            callback_url = f"{settings.plisio_callback_url}?json=true"

            # Plisio API parameters
            params = {
                "api_key": self.api_key,
                "order_number": order_id,
                "order_name": f"Deposit {amount} {currency}",
                "source_currency": currency,
                "source_amount": float(amount),
                "callback_url": callback_url,
                "expire_min": settings.payment_invoice_ttl_minutes,
            }

            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.get(
                    f"{self.api_url}/invoices/new",
                    params=params
                )

                if response.status_code != 200:
                    logger.error(f"Plisio API error: {response.status_code} - {response.text}")
                    return None, "Payment gateway error. Please try again later."

                data = response.json()

                # Check for errors
                if data.get("status") != "success":
                    error_data = data.get("data", {})
                    error_msg = error_data.get("message") or error_data.get("name") or "Unknown error"
                    logger.error(f"Plisio API error response: {data}")
                    return None, f"Payment gateway error: {error_msg}"

                # Extract invoice data
                invoice_data = data.get("data", {})
                invoice_id = invoice_data.get("txn_id")
                payment_url = invoice_data.get("invoice_url")
                crypto_address = invoice_data.get("wallet_hash")

                # Parse expiration timestamp
                expire_utc = invoice_data.get("expire_utc")

                if not invoice_id or not payment_url:
                    logger.error(f"Invalid Plisio response: {data}")
                    return None, "Invalid payment gateway response"

                # Calculate expiration date
                if expire_utc:
                    try:
                        expires_at = datetime.utcfromtimestamp(int(expire_utc))
                    except (ValueError, TypeError):
                        expires_at = datetime.utcnow() + timedelta(minutes=settings.payment_invoice_ttl_minutes)
                else:
                    expires_at = datetime.utcnow() + timedelta(minutes=settings.payment_invoice_ttl_minutes)

                # Create payment record
                payment = CryptoPayment(
                    user_id=user_id,
                    provider="plisio",
                    invoice_id=invoice_id,
                    order_id=order_id,
                    amount_fiat=amount,
                    currency=currency,
                    status=PaymentStatus.pending,
                    payment_url=payment_url,
                    crypto_address=crypto_address,
                    expires_at=expires_at,
                    ip_address=ip_address,
                    user_agent=user_agent
                )

                self.db.add(payment)
                await self.db.commit()
                await self.db.refresh(payment)

                logger.info(
                    f"Plisio invoice created: order_id={order_id}, invoice_id={invoice_id}, "
                    f"user_id={user_id}, amount={amount} {currency}"
                )

                return payment, None

        except httpx.RequestError as e:
            logger.exception(f"Network error creating Plisio invoice: {e}")
            return None, "Network error. Please try again."
        except Exception as e:
            logger.exception(f"Unexpected error creating Plisio invoice: {e}")
            return None, "Unexpected error. Please contact support."

    async def get_payment(self, payment_id: int) -> Optional[CryptoPayment]:
        """Get payment by ID"""
        stmt = select(CryptoPayment).where(CryptoPayment.id == payment_id)
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    async def get_payment_by_order_id(self, order_id: str) -> Optional[CryptoPayment]:
        """Get payment by order_id (order_number in Plisio)"""
        stmt = select(CryptoPayment).where(
            CryptoPayment.order_id == order_id,
            CryptoPayment.provider == "plisio"
        )
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    async def get_payment_by_invoice_id(self, invoice_id: str) -> Optional[CryptoPayment]:
        """Get payment by Plisio invoice ID (txn_id)"""
        stmt = select(CryptoPayment).where(
            CryptoPayment.invoice_id == invoice_id,
            CryptoPayment.provider == "plisio"
        )
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    def verify_webhook_hash(self, payload: Dict[str, Any], received_hash: str) -> bool:
        """
        Verify Plisio webhook hash

        Plisio verification algorithm (for JSON callbacks):
        1. Remove verify_hash from payload
        2. Stringify the payload with JSON.stringify (sorted keys)
        3. Calculate HMAC-SHA1 hash with secret key (API key)
        4. Compare with received verify_hash

        Args:
            payload: Webhook payload dict
            received_hash: verify_hash from the webhook

        Returns:
            True if hash is valid
        """
        try:
            # Create copy without verify_hash
            data_copy = {k: v for k, v in payload.items() if k != "verify_hash"}

            # Stringify payload as JSON (matching Plisio's JSON.stringify)
            json_string = json.dumps(data_copy, separators=(',', ':'))

            # Calculate HMAC-SHA1 (not plain SHA1)
            calculated_hash = hmac.new(
                self.callback_secret.encode(),
                json_string.encode(),
                hashlib.sha1
            ).hexdigest()

            is_valid = calculated_hash == received_hash

            if not is_valid:
                logger.warning(
                    f"Plisio verify_hash mismatch. Received: {received_hash}, "
                    f"Calculated: {calculated_hash}, "
                    f"JSON payload: {json_string}"
                )

            return is_valid

        except Exception as e:
            logger.exception(f"Error verifying Plisio hash: {e}")
            return False

    async def process_webhook(
        self,
        txn_id: str,
        order_number: str,
        status: str,
        amount: Optional[Decimal],
        currency: Optional[str],
        verify_hash: str,
        full_payload: Dict[str, Any]
    ) -> Tuple[bool, Optional[str]]:
        """
        Process Plisio transaction notification webhook

        Args:
            txn_id: Plisio transaction ID (invoice ID)
            order_number: Our order_id
            status: Payment status (new, pending, completed, mismatch, expired, etc.)
            amount: Transaction amount in crypto
            currency: Cryptocurrency symbol
            verify_hash: Verification hash
            full_payload: Full webhook payload for logging

        Returns:
            Tuple of (success, error_message)
        """
        logger.info(f"Processing Plisio webhook for order={order_number}, txn_id={txn_id}, status={status}")
        logger.debug(f"Plisio webhook payload: {full_payload}")

        # Verify hash
        signature_valid = self.verify_webhook_hash(full_payload, verify_hash)

        # Log webhook
        webhook_log = WebhookLog(
            invoice_id=txn_id or order_number,
            status=status,
            payload=_convert_decimals_to_float(full_payload),
            signature_valid=signature_valid,
            processed=False,
            error_message=None if signature_valid else "Invalid verify_hash"
        )
        self.db.add(webhook_log)
        await self.db.commit()

        if not signature_valid:
            logger.warning(f"Plisio webhook with invalid hash for order={order_number}")
            return False, "Invalid verify_hash"

        # Find payment by order_number (primary) or txn_id (fallback)
        payment = None
        if order_number:
            payment = await self.get_payment_by_order_id(order_number)

        if not payment and txn_id:
            payment = await self.get_payment_by_invoice_id(txn_id)

        if not payment:
            logger.error(
                f"Payment not found for Plisio webhook. Order={order_number}, txn_id={txn_id}"
            )
            webhook_log.error_message = f"Payment not found for order: {order_number}"
            await self.db.commit()
            return False, "Payment not found"

        # Map Plisio status to our status
        # Plisio statuses: new, pending, completed, expired, error, mismatch, cancelled
        status_mapping = {
            "completed": PaymentStatus.completed,
            "pending": PaymentStatus.processing,
            "expired": PaymentStatus.expired,
            "cancelled": PaymentStatus.cancelled,
            "error": PaymentStatus.failed,
            "mismatch": PaymentStatus.failed,
        }

        new_status = status_mapping.get(status.lower(), PaymentStatus.processing)

        # Update payment status
        payment.status = new_status
        payment.amount_crypto = amount
        payment.crypto_currency = currency

        if new_status == PaymentStatus.completed:
            payment.paid_at = datetime.utcnow()
            payment.confirmed_at = datetime.utcnow()

            # Credit balance to user
            stmt = select(WebUser).where(WebUser.id == payment.user_id)
            result = await self.db.execute(stmt)
            user = result.scalar_one_or_none()

            if user:
                user.balance += payment.amount_fiat
                logger.info(
                    f"Balance credited (Plisio): user_id={user.id}, amount={payment.amount_fiat} {payment.currency}, "
                    f"new_balance={user.balance}, order_id={order_number}"
                )
            else:
                logger.error(f"User not found for Plisio payment: user_id={payment.user_id}")

        # Mark webhook as processed
        webhook_log.processed = True
        webhook_log.processed_at = datetime.utcnow()

        await self.db.commit()

        logger.info(f"Plisio webhook processed: order_id={order_number}, status={status}")
        return True, None
