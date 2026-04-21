"""
Client for Web API integration
Handles auth confirmation and link token creation
"""
import logging
from typing import Optional, Dict, Any
import httpx

from config import config

logger = logging.getLogger(__name__)


class WebAPIClient:
    """Client for calling Web API internal endpoints"""

    def __init__(self):
        self.base_url = config.WEB_API_URL
        self.api_key = config.INTERNAL_API_KEY

    def _get_headers(self) -> Dict[str, str]:
        """Get headers with Internal API Key"""
        return {"X-Internal-API-Key": self.api_key}

    async def confirm_auth(
        self,
        token: str,
        telegram_id: int,
        telegram_username: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Confirm Telegram authentication

        Called when user clicks deep link: t.me/bot?start=auth_{token}

        Args:
            token: Auth token from deep link
            telegram_id: Telegram user ID
            telegram_username: Telegram username

        Returns:
            Response from Web API:
            {
                "success": True,
                "web_user_id": 123,
                "telegram_id": 456,
                "created_new_user": False,
                "username": "user123",
                "email": "user@example.com"
            }

        Raises:
            httpx.HTTPStatusError: If request fails
        """
        url = f"{self.base_url}/api/v1/telegram/auth/confirm"
        payload = {
            "token": token,
            "telegram_id": telegram_id,
            "telegram_username": telegram_username
        }

        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                url,
                json=payload,
                headers=self._get_headers()
            )
            response.raise_for_status()
            return response.json()

    async def create_link_token(
        self,
        telegram_id: int,
        telegram_username: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Create linking token

        Called when user executes /link command

        Args:
            telegram_id: Telegram user ID
            telegram_username: Telegram username

        Returns:
            Response from Web API:
            {
                "token": "abc123...",
                "link_url": "https://yourapp.com/link?token=abc123",
                "expires_at": "2024-01-01T12:00:00",
                "expires_in_seconds": 900
            }

        Raises:
            httpx.HTTPStatusError: If request fails
        """
        url = f"{self.base_url}/api/v1/telegram/create-link-token"
        payload = {
            "telegram_id": telegram_id,
            "telegram_username": telegram_username
        }

        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                url,
                json=payload,
                headers=self._get_headers()
            )
            response.raise_for_status()
            return response.json()

    async def check_link_status(self, telegram_id: int) -> Dict[str, Any]:
        """
        Check if Telegram account is linked

        Args:
            telegram_id: Telegram user ID

        Returns:
            {
                "linked": True,
                "web_user_id": 123,
                "linked_at": "2024-01-01T12:00:00"
            }

        Raises:
            httpx.HTTPStatusError: If request fails
        """
        url = f"{self.base_url}/api/v1/telegram/link-status/{telegram_id}"

        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(
                url,
                headers=self._get_headers()
            )
            response.raise_for_status()
            return response.json()

    async def verify_link_token(
        self,
        token: str,
        telegram_id: int,
        telegram_username: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Verify link token and bind Telegram account to existing Web account.

        Called when user clicks deep link: t.me/bot?start=link_{token}

        Args:
            token: Link token from deep link
            telegram_id: Telegram user ID
            telegram_username: Telegram username

        Returns:
            Response from Web API:
            {
                "success": True,
                "message": "Telegram successfully linked to account 'username'!",
                "username": "username",
                "web_user_id": 123
            }

        Raises:
            httpx.HTTPStatusError: If request fails
        """
        url = f"{self.base_url}/api/v1/telegram/verify-link-token"
        payload = {
            "token": token,
            "telegram_id": telegram_id,
            "telegram_username": telegram_username
        }

        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                url,
                json=payload,
                headers=self._get_headers()
            )
            response.raise_for_status()
            return response.json()

    # ========================================================================
    # Telegram V2 Integration Methods
    # ========================================================================

    async def get_registration_status(self, telegram_id: int) -> Dict[str, Any]:
        """
        Get registration status for user (Telegram V2)

        Called by Telegram bot to check if user is approved before allowing
        access to protected features (search, payments, etc.)

        Args:
            telegram_id: Telegram user ID

        Returns:
            Response from Web API:
            {
                "status": "pending|approved|rejected|not_found",
                "rejection_reason": "..." (only for rejected)
            }

        Raises:
            httpx.HTTPStatusError: If request fails
        """
        url = f"{self.base_url}/internal/telegram/registration-status/{telegram_id}"

        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(
                url,
                headers=self._get_headers()
            )
            response.raise_for_status()
            return response.json()

    async def create_registration_request(
        self,
        telegram_id: int,
        telegram_username: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Create registration request (Telegram V2)

        Called when user executes /register command.
        Creates registration_request in web_api DB for admin moderation.

        Args:
            telegram_id: Telegram user ID
            telegram_username: Telegram username

        Returns:
            Response from Web API:
            {
                "success": True,
                "request_id": 123,
                "status": "pending",
                "message": "Registration request created"
            }

        Raises:
            httpx.HTTPStatusError: If request fails
        """
        url = f"{self.base_url}/internal/telegram/registration-request"
        payload = {
            "telegram_id": telegram_id,
            "telegram_username": telegram_username
        }

        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                url,
                json=payload,
                headers=self._get_headers()
            )
            response.raise_for_status()
            return response.json()

    async def send_2fa_code(
        self,
        telegram_id: int,
        code: str,
        session_id: int
    ) -> Dict[str, Any]:
        """
        Send 2FA code to user via Telegram (Telegram V2)

        Called by Web API when user initiates 2FA login.
        This method is called from web_api, bot receives code and sends to user.

        Note: This is called via internal_api.py endpoint, not directly.

        Args:
            telegram_id: Telegram user ID
            code: 6-digit 2FA code
            session_id: 2FA session ID

        Returns:
            {
                "success": True,
                "message": "2FA code sent"
            }
        """
        # This method is for documentation - actual implementation is in internal_api.py
        # Web API calls: POST /internal/send-2fa-code
        raise NotImplementedError(
            "This method is called via internal_api.py, not directly from WebAPIClient"
        )

    async def notify_registration_approved(
        self,
        telegram_id: int,
        username: str,
        temp_password: str
    ) -> Dict[str, Any]:
        """
        Notify user about approved registration (Telegram V2)

        Called by Admin Panel when admin approves registration request.
        This method is called from web_api, bot receives notification and sends to user.

        Note: This is called via internal_api.py endpoint, not directly.

        Args:
            telegram_id: Telegram user ID
            username: Created username
            temp_password: Temporary password

        Returns:
            {
                "success": True,
                "message": "Notification sent"
            }
        """
        # This method is for documentation - actual implementation is in internal_api.py
        # Web API calls: POST /internal/notify-registration-approved
        raise NotImplementedError(
            "This method is called via internal_api.py, not directly from WebAPIClient"
        )

    async def notify_registration_rejected(
        self,
        telegram_id: int,
        reason: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Notify user about rejected registration (Telegram V2)

        Called by Admin Panel when admin rejects registration request.

        Note: This is called via internal_api.py endpoint, not directly.

        Args:
            telegram_id: Telegram user ID
            reason: Optional rejection reason

        Returns:
            {
                "success": True,
                "message": "Notification sent"
            }
        """
        # This method is for documentation - actual implementation is in internal_api.py
        # Web API calls: POST /internal/notify-registration-rejected
        raise NotImplementedError(
            "This method is called via internal_api.py, not directly from WebAPIClient"
        )

    # ========================================================================
    # Payment Methods (CryptoCloud Integration)
    # ========================================================================

    async def create_payment_invoice_internal(
        self,
        telegram_id: int,
        amount: float,
        currency: str = "RUB",
        provider: str = "plisio"
    ) -> Dict[str, Any]:
        """
        Create payment invoice via Internal API

        Uses Internal API Key instead of user access token.
        Called directly from Telegram Bot without requiring user to link account.

        Args:
            telegram_id: Telegram user ID
            amount: Amount to deposit (in RUB or USD)
            currency: Currency code (RUB or USD)
            provider: Payment provider (plisio, cryptocloud, bithide)

        Returns:
            Response from Web API:
            {
                "success": True,
                "payment_id": 123,
                "invoice_id": "INV-abc123",
                "order_id": "PLS_123_1704629371_a1b2c3d4",
                "payment_url": "https://plisio.net/invoice/...",
                "amount": "100.00",
                "currency": "RUB",
                "expires_at": "2026-01-07T13:00:00",
                "message": "Invoice created..."
            }

        Raises:
            httpx.HTTPStatusError: If request fails
        """
        url = f"{self.base_url}/internal/telegram/create-payment-invoice"
        payload = {
            "telegram_id": telegram_id,
            "amount": amount,
            "currency": currency,
            "provider": provider
        }

        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                url,
                json=payload,
                headers=self._get_headers()
            )
            response.raise_for_status()
            return response.json()

    async def create_payment_invoice(
        self,
        access_token: str,
        amount: float,
        currency: str = "RUB"
    ) -> Dict[str, Any]:
        """
        Create CryptoCloud payment invoice

        Args:
            access_token: User's JWT access token
            amount: Amount to deposit (in RUB or USD)
            currency: Currency code (RUB or USD)

        Returns:
            Response from Web API:
            {
                "success": True,
                "payment_id": 123,
                "invoice_id": "INV-abc123",
                "order_id": "k101_123_1704629371",
                "payment_url": "https://cryptocloud.plus/pay/...",
                "amount": "100.00",
                "currency": "RUB",
                "expires_at": "2026-01-07T13:00:00",
                "message": "Invoice created..."
            }

        Raises:
            httpx.HTTPStatusError: If request fails
        """
        url = f"{self.base_url}/api/v1/payments/create-invoice"
        payload = {
            "amount": amount,
            "currency": currency
        }

        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                url,
                json=payload,
                headers={"Authorization": f"Bearer {access_token}"}
            )
            response.raise_for_status()
            return response.json()

    async def get_payment_status(
        self,
        access_token: str,
        payment_id: int
    ) -> Dict[str, Any]:
        """
        Get payment status

        Args:
            access_token: User's JWT access token
            payment_id: Payment ID

        Returns:
            Response from Web API:
            {
                "payment_id": 123,
                "invoice_id": "INV-abc123",
                "order_id": "k101_123_1704629371",
                "status": "pending",
                "amount_fiat": "100.00",
                "currency": "RUB",
                "amount_crypto": None,
                "crypto_currency": None,
                "payment_url": "https://cryptocloud.plus/pay/...",
                "created_at": "2026-01-07T12:00:00",
                "expires_at": "2026-01-07T13:00:00",
                "paid_at": None
            }

        Raises:
            httpx.HTTPStatusError: If request fails
        """
        url = f"{self.base_url}/api/v1/payments/{payment_id}"

        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(
                url,
                headers={"Authorization": f"Bearer {access_token}"}
            )
            response.raise_for_status()
            return response.json()

    async def get_payment_history(
        self,
        access_token: str,
        limit: int = 10
    ) -> Dict[str, Any]:
        """
        Get payment history

        Args:
            access_token: User's JWT access token
            limit: Maximum number of payments to return

        Returns:
            Response from Web API:
            {
                "payments": [
                    {
                        "payment_id": 123,
                        "invoice_id": "INV-abc123",
                        "status": "completed",
                        "amount_fiat": "100.00",
                        "currency": "RUB",
                        "created_at": "2026-01-07T12:00:00",
                        ...
                    }
                ],
                "total": 5
            }

        Raises:
            httpx.HTTPStatusError: If request fails
        """
        url = f"{self.base_url}/api/v1/payments/history?limit={limit}"

        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(
                url,
                headers={"Authorization": f"Bearer {access_token}"}
            )
            response.raise_for_status()
            return response.json()

    # ========================================================================
    # Password Setup (Telegram V2)
    # ========================================================================

    async def setup_password(
        self,
        telegram_id: int,
        password: str
    ) -> Dict[str, Any]:
        """
        Setup password for user after registration approval (Telegram V2)

        Called by Telegram Bot when user sets up their password after
        admin approves registration.

        Args:
            telegram_id: Telegram user ID
            password: User's chosen password

        Returns:
            Response from Web API:
            {
                "success": True,
                "username": "user123",
                "message": "Password set successfully"
            }

        Raises:
            httpx.HTTPStatusError: If request fails
        """
        url = f"{self.base_url}/api/v1/auth/setup-password"
        payload = {
            "telegram_id": telegram_id,
            "password": password
        }

        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                url,
                json=payload,
                headers=self._get_headers()
            )
            response.raise_for_status()
            return response.json()
