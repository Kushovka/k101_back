"""
Payment schemas for request/response validation
"""
from pydantic import BaseModel, Field, field_validator
from typing import Optional, Literal
from datetime import datetime
from decimal import Decimal
from enum import Enum


class PaymentProvider(str, Enum):
    """Supported payment providers"""
    cryptocloud = "cryptocloud"
    bithide = "bithide"
    plisio = "plisio"


class CreateInvoiceRequest(BaseModel):
    """Create payment invoice request"""
    amount: Decimal = Field(..., gt=0, description="Amount to deposit")
    currency: str = Field(default="RUB", description="Currency: RUB or USD")
    provider: PaymentProvider = Field(default=PaymentProvider.cryptocloud, description="Payment provider: cryptocloud or bithide")

    @field_validator("currency")
    @classmethod
    def validate_currency(cls, v: str) -> str:
        if v.upper() not in ["RUB", "USD"]:
            raise ValueError("Currency must be RUB or USD")
        return v.upper()

    @field_validator("amount")
    @classmethod
    def validate_amount(cls, v: Decimal) -> Decimal:
        if v <= 0:
            raise ValueError("Amount must be positive")
        return round(v, 2)


class CreateInvoiceResponse(BaseModel):
    """Create payment invoice response"""
    success: bool
    payment_id: int
    invoice_id: str
    order_id: str
    payment_url: str
    amount: Decimal
    currency: str
    expires_at: datetime
    message: str
    provider: str = "cryptocloud"


class PaymentStatusResponse(BaseModel):
    """Payment status response"""
    payment_id: int
    invoice_id: str
    order_id: str
    status: str
    amount_fiat: Decimal
    currency: str
    amount_crypto: Optional[Decimal] = None
    crypto_currency: Optional[str] = None
    payment_url: str
    created_at: datetime
    expires_at: Optional[datetime] = None
    paid_at: Optional[datetime] = None


class PaymentHistoryResponse(BaseModel):
    """Payment history response"""
    payments: list[PaymentStatusResponse]
    total: int


class WebhookRequest(BaseModel):
    """CryptoCloud webhook request"""
    invoice_id: str
    status: str
    amount_crypto: Optional[Decimal] = None
    currency: Optional[str] = None
    order_id: str
    token: str  # JWT signature


class BitHideWebhookRequest(BaseModel):
    """BitHide transaction notification webhook"""
    Id: int = Field(..., description="Internal transaction ID in BitHide")
    Hash: Optional[str] = Field(None, description="Blockchain transaction hash")
    Amount: Decimal = Field(..., description="Transaction amount")
    Symbol: str = Field(..., description="Cryptocurrency symbol (e.g., USDT-TRC20)")
    Blockchain: str = Field(..., description="Blockchain network")
    Address: str = Field(..., description="Crypto address")
    Label: Optional[str] = Field(None, description="Invoice label (our order_id)")
    RequestId: Optional[str] = Field(None, description="Withdrawal request ID (for withdrawals)")
    Checksum: str = Field(..., description="SHA256 checksum for verification")


class PlisioWebhookRequest(BaseModel):
    """Plisio transaction notification webhook"""
    txn_id: str = Field(..., description="Plisio transaction ID (invoice ID)")
    order_number: Optional[str] = Field(None, description="Our order_id")
    status: str = Field(..., description="Payment status: new, pending, completed, expired, error, mismatch, cancelled")
    amount: Optional[Decimal] = Field(None, description="Transaction amount in crypto")
    currency: Optional[str] = Field(None, description="Cryptocurrency symbol")
    source_currency: Optional[str] = Field(None, description="Fiat currency (USD, RUB, etc.)")
    source_amount: Optional[Decimal] = Field(None, description="Amount in fiat currency")
    wallet_hash: Optional[str] = Field(None, description="Crypto wallet address")
    psys_cid: Optional[str] = Field(None, description="Payment system currency ID")
    verify_hash: str = Field(..., description="HMAC-SHA1 verification hash")
