"""
BitHide Payment Service
Handles invoice creation, status checking, and balance crediting via BitHide API
"""
import logging
import secrets
import time
import hashlib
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


class BitHidePaymentService:
    """Service for BitHide payment operations"""

    def __init__(self, db_session: AsyncSession):
        self.db = db_session
        self.api_url = settings.bithide_api_url
        self.api_key = settings.bithide_api_key
        self.callback_secret = settings.bithide_callback_secret

    def _generate_order_id(self, user_id: int) -> str:
        """
        Generate unique order ID
        Format: BH_{user_id}_{timestamp}_{random}
        """
        timestamp = int(time.time())
        random_suffix = secrets.token_hex(4)
        return f"BH_{user_id}_{timestamp}_{random_suffix}"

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
        Create BitHide invoice via PaymentPageApi/InvoiceInfo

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

        # Generate order ID (used as Label in BitHide)
        order_id = self._generate_order_id(user_id)

        # Create invoice via BitHide API
        try:
            # BitHide InvoiceInfo request
            # If Amount, Blockchain, Symbol provided -> invoice at AwaitingPayment step
            # If only Amount provided -> invoice at SelectCurrency step (user selects crypto)
            payload = {
                "ApiKey": self.api_key,
                "Amount": float(amount),
                "Label": order_id  # Our order_id stored in Label field
            }

            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(
                    f"{self.api_url}/PaymentPageApi/InvoiceInfo",
                    json=payload,
                    headers={"Content-Type": "application/json"}
                )

                if response.status_code != 200:
                    logger.error(f"BitHide API error: {response.status_code} - {response.text}")
                    return None, "Payment gateway error. Please try again later."

                data = response.json()

                # Check for errors
                if data.get("Status") != "Success":
                    error_msg = data.get("ErrorMessage") or data.get("ErrorCode") or "Unknown error"
                    logger.error(f"BitHide API error response: {data}")
                    return None, f"Payment gateway error: {error_msg}"

                # Extract invoice data
                invoice = data.get("Invoice", {})
                invoice_id = str(invoice.get("Id"))

                # BitHide payment page URL (constructed from project settings)
                # Format: https://{PaymentServiceHost}/invoice/{InvoiceId}
                # Or use the project's payment page if available
                payment_service_host = invoice.get("PaymentServiceHost") or "pay.bithide.io"
                payment_url = f"https://{payment_service_host}/invoice/{invoice_id}"

                crypto_address = invoice.get("Address")
                due_date = invoice.get("DueDate")

                if not invoice_id:
                    logger.error(f"Invalid BitHide response: {data}")
                    return None, "Invalid payment gateway response"

                # Parse expiration date
                expires_at = None
                if due_date:
                    try:
                        expires_at = datetime.fromisoformat(due_date.replace("Z", "+00:00"))
                    except (ValueError, AttributeError):
                        expires_at = datetime.utcnow() + timedelta(minutes=settings.payment_invoice_ttl_minutes)
                else:
                    expires_at = datetime.utcnow() + timedelta(minutes=settings.payment_invoice_ttl_minutes)

                # Create payment record
                payment = CryptoPayment(
                    user_id=user_id,
                    provider="bithide",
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
                    f"BitHide invoice created: order_id={order_id}, invoice_id={invoice_id}, "
                    f"user_id={user_id}, amount={amount} {currency}"
                )

                return payment, None

        except httpx.RequestError as e:
            logger.exception(f"Network error creating BitHide invoice: {e}")
            return None, "Network error. Please try again."
        except Exception as e:
            logger.exception(f"Unexpected error creating BitHide invoice: {e}")
            return None, "Unexpected error. Please contact support."

    async def get_payment(self, payment_id: int) -> Optional[CryptoPayment]:
        """Get payment by ID"""
        stmt = select(CryptoPayment).where(CryptoPayment.id == payment_id)
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    async def get_payment_by_order_id(self, order_id: str) -> Optional[CryptoPayment]:
        """Get payment by order_id (Label in BitHide)"""
        stmt = select(CryptoPayment).where(
            CryptoPayment.order_id == order_id,
            CryptoPayment.provider == "bithide"
        )
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    async def get_payment_by_invoice_id(self, invoice_id: str) -> Optional[CryptoPayment]:
        """Get payment by BitHide invoice ID"""
        stmt = select(CryptoPayment).where(
            CryptoPayment.invoice_id == invoice_id,
            CryptoPayment.provider == "bithide"
        )
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    def verify_webhook_checksum(self, payload: Dict[str, Any], received_checksum: str) -> bool:
        """
        Verify BitHide webhook checksum

        BitHide checksum algorithm:
        1. Concatenate all callback fields (except "null" values) into one string in the order they appear
        2. Add the callback secret key at the end
        3. Calculate SHA256 hash and compare with received checksum

        Args:
            payload: Webhook payload dict
            received_checksum: Checksum from the webhook

        Returns:
            True if checksum is valid
        """
        try:
            # Build string from all non-null values in order
            values = []
            for key, value in payload.items():
                if key == "Checksum":
                    continue  # Skip checksum field itself
                if value is not None and value != "null":
                    values.append(str(value))

            # Add secret key
            concat_string = "".join(values) + self.callback_secret

            # Calculate SHA256
            calculated_checksum = hashlib.sha256(concat_string.encode()).hexdigest()

            is_valid = calculated_checksum.lower() == received_checksum.lower()

            if not is_valid:
                logger.warning(
                    f"BitHide checksum mismatch. Received: {received_checksum}, "
                    f"Calculated: {calculated_checksum}"
                )

            return is_valid

        except Exception as e:
            logger.exception(f"Error verifying BitHide checksum: {e}")
            return False

    async def process_webhook(
        self,
        transaction_id: int,
        amount: Decimal,
        symbol: str,
        blockchain: str,
        address: str,
        label: Optional[str],
        tx_hash: Optional[str],
        checksum: str,
        full_payload: Dict[str, Any]
    ) -> Tuple[bool, Optional[str]]:
        """
        Process BitHide transaction notification webhook

        Args:
            transaction_id: BitHide internal transaction ID
            amount: Transaction amount in crypto
            symbol: Cryptocurrency symbol (e.g., USDT-TRC20)
            blockchain: Blockchain network
            address: Crypto address
            label: Invoice label (our order_id)
            tx_hash: Blockchain transaction hash
            checksum: Verification checksum
            full_payload: Full webhook payload for logging

        Returns:
            Tuple of (success, error_message)
        """
        logger.info(f"Processing BitHide webhook for label={label}, tx_id={transaction_id}")
        logger.debug(f"BitHide webhook payload: {full_payload}")

        # Verify checksum
        signature_valid = self.verify_webhook_checksum(full_payload, checksum)

        # Log webhook
        webhook_log = WebhookLog(
            invoice_id=label or str(transaction_id),
            status="deposit",
            payload=_convert_decimals_to_float(full_payload),
            signature_valid=signature_valid,
            processed=False,
            error_message=None if signature_valid else "Invalid checksum"
        )
        self.db.add(webhook_log)
        await self.db.commit()

        if not signature_valid:
            logger.warning(f"BitHide webhook with invalid checksum for label={label}")
            return False, "Invalid checksum"

        # Find payment by label (our order_id)
        payment = None
        if label:
            payment = await self.get_payment_by_order_id(label)

        if not payment:
            logger.error(
                f"Payment not found for BitHide webhook. Label={label}, tx_id={transaction_id}"
            )
            webhook_log.error_message = f"Payment not found for label: {label}"
            await self.db.commit()
            return False, "Payment not found"

        # Update payment status
        # BitHide sends webhook when transaction is detected/confirmed
        payment.status = PaymentStatus.completed
        payment.amount_crypto = amount
        payment.crypto_currency = symbol
        payment.crypto_address = address
        payment.paid_at = datetime.utcnow()
        payment.confirmed_at = datetime.utcnow()

        # Credit balance to user
        stmt = select(WebUser).where(WebUser.id == payment.user_id)
        result = await self.db.execute(stmt)
        user = result.scalar_one_or_none()

        if user:
            user.balance += payment.amount_fiat
            logger.info(
                f"Balance credited (BitHide): user_id={user.id}, amount={payment.amount_fiat} {payment.currency}, "
                f"new_balance={user.balance}, order_id={label}"
            )
        else:
            logger.error(f"User not found for BitHide payment: user_id={payment.user_id}")

        # Mark webhook as processed
        webhook_log.processed = True
        webhook_log.processed_at = datetime.utcnow()

        await self.db.commit()

        logger.info(f"BitHide webhook processed: order_id={label}, amount={amount} {symbol}")
        return True, None
