"""
CryptoCloud Payment Service
Handles invoice creation, status checking, and balance crediting
"""
import logging
import secrets
import time
from decimal import Decimal
from typing import Optional, Tuple, Dict, Any
from datetime import datetime, timedelta
import httpx
import jwt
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


class CryptoPaymentService:
    """Service for CryptoCloud payment operations"""

    def __init__(self, db_session: AsyncSession):
        self.db = db_session
        self.api_url = settings.cryptocloud_api_url
        self.api_key = settings.cryptocloud_api_key
        self.shop_id = settings.cryptocloud_shop_id
        self.secret_key = settings.cryptocloud_secret_key

    def _generate_order_id(self, user_id: int) -> str:
        """
        Generate unique order ID
        Format: PAY_{user_id}_{timestamp}_{random}
        """
        timestamp = int(time.time())
        random_suffix = secrets.token_hex(4)
        return f"PAY_{user_id}_{timestamp}_{random_suffix}"

    def _get_headers(self) -> Dict[str, str]:
        """Get headers for CryptoCloud API"""
        return {
            "Authorization": f"Token {self.api_key}",
            "Content-Type": "application/json"
        }

    async def _check_rate_limit(self, user_id: int) -> Tuple[bool, Optional[str]]:
        """
        Check if user exceeded payment creation rate limit
        Returns: (allowed, error_message)
        """
        # Count pending/processing invoices created in last hour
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
        currency: str = "RUB",
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None
    ) -> Tuple[Optional[CryptoPayment], Optional[str]]:
        """
        Create CryptoCloud invoice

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

        # Create invoice via CryptoCloud API
        try:
            payload = {
                "shop_id": self.shop_id,
                "amount": float(amount),
                "currency": currency,
                "order_id": order_id
            }

            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(
                    f"{self.api_url}/invoice/create",
                    json=payload,
                    headers=self._get_headers()
                )

                if response.status_code != 200:
                    logger.error(f"CryptoCloud API error: {response.status_code} - {response.text}")
                    return None, "Payment gateway error. Please try again later."

                data = response.json()

                # Extract response data from result object
                result = data.get("result", {})
                invoice_id = result.get("uuid")
                payment_url = result.get("link")
                crypto_address = result.get("address")

                if not invoice_id or not payment_url:
                    logger.error(f"Invalid CryptoCloud response: {data}")
                    return None, "Invalid payment gateway response"

                # Create payment record
                expires_at = datetime.utcnow() + timedelta(minutes=settings.payment_invoice_ttl_minutes)

                payment = CryptoPayment(
                    user_id=user_id,
                    provider="cryptocloud",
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
                    f"Invoice created: order_id={order_id}, invoice_id={invoice_id}, "
                    f"user_id={user_id}, amount={amount} {currency}"
                )

                return payment, None

        except httpx.RequestError as e:
            logger.exception(f"Network error creating invoice: {e}")
            return None, "Network error. Please try again."
        except Exception as e:
            logger.exception(f"Unexpected error creating invoice: {e}")
            return None, "Unexpected error. Please contact support."

    async def get_payment(self, payment_id: int) -> Optional[CryptoPayment]:
        """Get payment by ID"""
        stmt = select(CryptoPayment).where(CryptoPayment.id == payment_id)
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    async def get_payment_by_invoice_id(self, invoice_id: str) -> Optional[CryptoPayment]:
        """Get payment by CryptoCloud invoice ID"""
        # Try exact match first
        stmt = select(CryptoPayment).where(CryptoPayment.invoice_id == invoice_id)
        result = await self.db.execute(stmt)
        payment = result.scalar_one_or_none()

        # If not found and invoice_id doesn't have INV- prefix, try with prefix
        if not payment and not invoice_id.startswith("INV-"):
            stmt = select(CryptoPayment).where(CryptoPayment.invoice_id == f"INV-{invoice_id}")
            result = await self.db.execute(stmt)
            payment = result.scalar_one_or_none()
            if payment:
                logger.info(f"Found payment with INV- prefix: INV-{invoice_id}")

        # If not found and invoice_id has INV- prefix, try without prefix
        elif not payment and invoice_id.startswith("INV-"):
            stmt = select(CryptoPayment).where(CryptoPayment.invoice_id == invoice_id[4:])
            result = await self.db.execute(stmt)
            payment = result.scalar_one_or_none()
            if payment:
                logger.info(f"Found payment without INV- prefix: {invoice_id[4:]}")

        return payment

    async def get_user_payments(
        self,
        user_id: int,
        limit: int = 10
    ) -> list[CryptoPayment]:
        """Get user's payment history"""
        stmt = (
            select(CryptoPayment)
            .where(CryptoPayment.user_id == user_id)
            .order_by(CryptoPayment.created_at.desc())
            .limit(limit)
        )
        result = await self.db.execute(stmt)
        return list(result.scalars().all())

    def verify_webhook_signature(self, token: str, expected_invoice_id: Optional[str] = None) -> Tuple[bool, Optional[Dict], Optional[str]]:
        """
        Verify webhook JWT signature

        Args:
            token: JWT token from webhook
            expected_invoice_id: Expected invoice_id to validate against token payload

        Returns:
            Tuple of (valid, payload_dict, error_message)
        """
        try:
            # Decode and verify JWT token
            payload = jwt.decode(
                token,
                self.secret_key,
                algorithms=["HS256"],
                options={"verify_exp": True}  # Verify expiration
            )

            logger.info(f"JWT token decoded successfully. Payload: {payload}")

            # Validate invoice_id if provided
            if expected_invoice_id:
                token_invoice_id = payload.get("invoice_id") or payload.get("uuid") or payload.get("id")
                if token_invoice_id != expected_invoice_id:
                    error_msg = f"Invoice ID mismatch: token={token_invoice_id}, expected={expected_invoice_id}"
                    logger.warning(error_msg)
                    return False, payload, error_msg

            return True, payload, None

        except jwt.ExpiredSignatureError as e:
            error_msg = f"JWT token expired: {e}"
            logger.warning(error_msg)
            return False, None, error_msg
        except jwt.InvalidSignatureError as e:
            error_msg = f"Invalid JWT signature: {e}"
            logger.warning(error_msg)
            return False, None, error_msg
        except jwt.DecodeError as e:
            error_msg = f"JWT decode error: {e}"
            logger.warning(error_msg)
            return False, None, error_msg
        except jwt.InvalidTokenError as e:
            error_msg = f"Invalid JWT token: {e}"
            logger.warning(error_msg)
            return False, None, error_msg
        except Exception as e:
            error_msg = f"Unexpected error verifying webhook signature: {e}"
            logger.exception(error_msg)
            return False, None, error_msg

    async def process_webhook(
        self,
        invoice_id: str,
        status: str,
        amount_crypto: Optional[Decimal],
        currency_crypto: Optional[str],
        token: str,
        full_payload: Dict[str, Any]
    ) -> Tuple[bool, Optional[str]]:
        """
        Process CryptoCloud webhook

        Args:
            invoice_id: CryptoCloud invoice UUID
            status: Payment status from webhook
            amount_crypto: Amount paid in crypto
            currency_crypto: Cryptocurrency used
            token: JWT signature token
            full_payload: Full webhook payload for logging

        Returns:
            Tuple of (success, error_message)
        """
        logger.info(f"Processing webhook for invoice {invoice_id}, status: {status}")
        logger.debug(f"Webhook payload: {full_payload}")

        # Verify signature
        signature_valid, jwt_payload, signature_error = self.verify_webhook_signature(token, invoice_id)

        # Log webhook - convert Decimals to float for JSON serialization
        webhook_log = WebhookLog(
            invoice_id=invoice_id,
            status=status,
            payload=_convert_decimals_to_float(full_payload),
            signature_valid=signature_valid,
            processed=False,
            error_message=signature_error if not signature_valid else None
        )
        self.db.add(webhook_log)
        await self.db.commit()

        if not signature_valid:
            error_msg = signature_error or "Invalid signature"
            logger.warning(f"Webhook with invalid signature for invoice {invoice_id}: {error_msg}")
            return False, error_msg

        # Get payment
        payment = await self.get_payment_by_invoice_id(invoice_id)
        if not payment:
            # Additional logging to help debug the issue
            logger.error(
                f"Payment not found for invoice {invoice_id}. "
                f"This may happen if: 1) Payment was created manually in CryptoCloud panel, "
                f"2) Invoice ID format mismatch, 3) Payment record was deleted. "
                f"JWT payload: {jwt_payload}"
            )

            # Check if there are any recent payments in the database
            recent_stmt = select(CryptoPayment).order_by(CryptoPayment.created_at.desc()).limit(5)
            recent_result = await self.db.execute(recent_stmt)
            recent_payments = list(recent_result.scalars().all())
            if recent_payments:
                logger.info(f"Recent invoice IDs in database: {[p.invoice_id for p in recent_payments]}")
            else:
                logger.warning("No payments found in database at all!")

            webhook_log.error_message = f"Payment not found. Invoice: {invoice_id}. Check if payment was created via API or manually in CryptoCloud panel."
            await self.db.commit()
            return False, "Payment not found"

        # Map CryptoCloud status to our status
        status_mapping = {
            "success": PaymentStatus.completed,
            "paid": PaymentStatus.completed,
            "partial": PaymentStatus.processing,
            "expired": PaymentStatus.expired,
            "cancelled": PaymentStatus.cancelled,
        }

        new_status = status_mapping.get(status, PaymentStatus.processing)

        # Update payment
        payment.status = new_status
        payment.amount_crypto = amount_crypto
        payment.crypto_currency = currency_crypto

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
                    f"Balance credited: user_id={user.id}, amount={payment.amount_fiat} {payment.currency}, "
                    f"new_balance={user.balance}, invoice_id={invoice_id}"
                )
            else:
                logger.error(f"User not found for payment: user_id={payment.user_id}")

        # Mark webhook as processed
        webhook_log.processed = True
        webhook_log.processed_at = datetime.utcnow()

        await self.db.commit()

        logger.info(f"Webhook processed: invoice={invoice_id}, status={status}, new_status={new_status}")
        return True, None
