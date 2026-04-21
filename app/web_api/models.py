"""
Database models for Web API.
Extends existing models from telegram_bot with web-specific fields.
"""
from datetime import datetime
from decimal import Decimal
from typing import Optional, List
from uuid import UUID
from sqlalchemy import (
    Integer, String, Boolean, TIMESTAMP, Enum,
    ForeignKey, Numeric, func, BigInteger, Text
)
from sqlalchemy.dialects.postgresql import JSON
from sqlalchemy import Uuid
from sqlalchemy.orm import (
    Mapped, mapped_column, declarative_base,
    relationship
)
import enum

Base = declarative_base()


class UserRole(str, enum.Enum):
    """User role enum"""
    user = "user"
    moderator = "moderator"
    admin = "admin"


class RequestType(str, enum.Enum):
    """Request type enum — single source of truth for WebUserRequest.request_type values"""
    SEARCH_NAME = "search_name"
    SEARCH_PHONE = "search_phone"
    SEARCH_EMAIL = "search_email"
    SEARCH_ADDRESS = "search_address"
    SEARCH_ID = "search_id"
    SEARCH_VIN = "search_vin"
    SEARCH_LICENSE_PLATE = "search_license_plate"
    CASCADE_PHONE = "cascade_phone"
    CASCADE_NAME = "cascade_name"
    CASCADE_EMAIL = "cascade_email"
    DOSSIER = "dossier"


class PaymentStatus(str, enum.Enum):
    """Payment status enum"""
    pending = "pending"           # Ожидание оплаты
    processing = "processing"     # Обрабатывается
    completed = "completed"       # Завершено
    failed = "failed"            # Ошибка
    cancelled = "cancelled"       # Отменено
    expired = "expired"          # Истекло


class WebUser(Base):
    """
    Web API user model.
    Similar to telegram_bot User model but with web-specific authentication fields.
    """
    __tablename__ = "web_users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # Authentication fields
    username: Mapped[str] = mapped_column(String(30), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[Optional[str]] = mapped_column(String(254), unique=True, nullable=True, index=True)

    # Profile fields
    first_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    last_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)

    # Telegram integration fields (V2)
    telegram_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, unique=True, nullable=True, index=True
    )
    telegram_username: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    # Balance and requests
    balance: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), nullable=False, server_default="0.00"
    )
    free_requests_count: Mapped[int] = mapped_column(Integer, nullable=False, default=5)

    # Role and status
    role: Mapped[UserRole] = mapped_column(
        Enum(UserRole), nullable=False, default=UserRole.user
    )
    is_blocked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Timestamps
    registration_date: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=func.now()
    )
    last_login: Mapped[Optional[datetime]] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=True
    )

    # Telegram V2 fields
    password_set: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    requires_2fa: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    # Relationships
    requests: Mapped[List["WebUserRequest"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan"
    )
    registration_request: Mapped[Optional["RegistrationRequest"]] = relationship(
        back_populates="reviewed_admin",
        foreign_keys="RegistrationRequest.reviewed_by_admin_id"
    )
    twofa_sessions: Mapped[List["Telegram2FASession"]] = relationship(
        back_populates="web_user",
        cascade="all, delete-orphan"
    )
    crypto_payments: Mapped[List["CryptoPayment"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<WebUser(id={self.id}, username='{self.username}', role='{self.role}')>"


class WebUserRequest(Base):
    """
    Web API user request history model.
    Tracks all search and dossier requests made by users.
    """
    __tablename__ = "web_users_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("web_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True
    )

    # Request details
    request_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        comment="Type: search_name, search_phone, search_email, dossier"
    )
    request_cost: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        comment=(
            "Status: success (completed successfully), "
            "insufficient_funds (not enough balance), "
            "failed (system error, reserved for future use)"
        )
    )

    # Optional request parameters (for audit)
    search_query: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    results_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    result_snapshot: Mapped[Optional[dict]] = mapped_column(
        JSON,
        nullable=True,
        comment="Full search result snapshot returned to the user"
    )

    # Timestamps
    request_date: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True
    )

    # Relationships
    user: Mapped[WebUser] = relationship(back_populates="requests")

    def __repr__(self) -> str:
        return f"<WebUserRequest(id={self.id}, user_id={self.user_id}, type='{self.request_type}')>"


class RefreshToken(Base):
    """
    Refresh token storage for JWT authentication.
    Allows token revocation and session management.
    """
    __tablename__ = "refresh_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("web_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True
    )

    token_hash: Mapped[str] = mapped_column(
        String(64),
        unique=True,
        nullable=False,
        index=True,
        comment="SHA256 hash of the refresh token"
    )

    expires_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        index=True
    )

    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=func.now()
    )

    is_revoked: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        index=True
    )

    # Optional metadata
    user_agent: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    ip_address: Mapped[Optional[str]] = mapped_column(String(45), nullable=True)

    def __repr__(self) -> str:
        return f"<RefreshToken(id={self.id}, user_id={self.user_id}, revoked={self.is_revoked})>"


class PasswordResetToken(Base):
    """
    Password reset token storage.
    Stores tokens for password reset process.
    """
    __tablename__ = "password_reset_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("web_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True
    )

    token: Mapped[str] = mapped_column(
        String(64),
        unique=True,
        nullable=False,
        index=True,
        comment="Password reset token (random string)"
    )

    expires_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        index=True
    )

    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=func.now()
    )

    is_used: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        index=True
    )

    def __repr__(self) -> str:
        return f"<PasswordResetToken(id={self.id}, user_id={self.user_id}, used={self.is_used})>"


class Plan(Base):
    """
    Subscription plan model.
    Stores tariff plans with pricing and duration information.
    """
    __tablename__ = "plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # Plan details
    plan_name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        comment="Name of the plan"
    )
    price: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        nullable=False,
        comment="Price of the plan in RUB"
    )
    month: Mapped[Optional[int]] = mapped_column(
        Integer,
        nullable=True,
        comment="Duration of the plan in months (mutually exclusive with clicks)"
    )
    clicks: Mapped[Optional[int]] = mapped_column(
        Integer,
        nullable=True,
        comment="Number of clicks/requests included in the plan (mutually exclusive with month)"
    )

    # Status
    archived: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        index=True,
        comment="Whether the plan is archived (hidden from users)"
    )

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now()
    )

    def __repr__(self) -> str:
        plan_type = f"month={self.month}" if self.month else f"clicks={self.clicks}"
        return f"<Plan(id={self.id}, name='{self.plan_name}', price={self.price}, {plan_type}, archived={self.archived})>"


class CryptoPayment(Base):
    """Криптовалютные платежи через CryptoCloud/BitHide"""
    __tablename__ = "crypto_payments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("web_users.id", ondelete="CASCADE"),
        nullable=False, index=True
    )

    # Payment provider (cryptocloud, bithide)
    provider: Mapped[str] = mapped_column(String(50), nullable=False, default="cryptocloud", index=True)

    # Payment gateway identifiers
    invoice_id: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    order_id: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)

    # Суммы
    amount_fiat: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(10), nullable=False)
    amount_crypto: Mapped[Optional[Decimal]] = mapped_column(Numeric(20, 8), nullable=True)
    crypto_currency: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)

    # Статус
    status: Mapped[PaymentStatus] = mapped_column(
        Enum(PaymentStatus), nullable=False, default=PaymentStatus.pending, index=True
    )

    # Ссылки
    payment_url: Mapped[str] = mapped_column(Text, nullable=False)
    crypto_address: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    # Временные метки
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now(), index=True
    )
    expires_at: Mapped[Optional[datetime]] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    paid_at: Mapped[Optional[datetime]] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(TIMESTAMP(timezone=True), nullable=True)

    # Метаданные
    user_agent: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    ip_address: Mapped[Optional[str]] = mapped_column(String(45), nullable=True)

    # Связь
    user: Mapped[WebUser] = relationship(back_populates="crypto_payments")

    def __repr__(self) -> str:
        return f"<CryptoPayment(id={self.id}, invoice_id='{self.invoice_id}', status='{self.status}')>"


class WebhookLog(Base):
    """Лог webhook-вызовов от CryptoCloud"""
    __tablename__ = "crypto_webhook_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invoice_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(50), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    signature_valid: Mapped[bool] = mapped_column(Boolean, nullable=False)
    processed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    received_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now(), index=True
    )
    processed_at: Mapped[Optional[datetime]] = mapped_column(TIMESTAMP(timezone=True), nullable=True)

    def __repr__(self) -> str:
        return f"<WebhookLog(id={self.id}, invoice_id='{self.invoice_id}', processed={self.processed})>"


class PricingConfig(Base):
    """
    Pricing configuration model.
    Stores search operation costs (admin-configurable).
    """
    __tablename__ = "pricing_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # Search costs (in RUB)
    search_cost_name: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, default=Decimal("15.00"))
    search_cost_phone: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, default=Decimal("10.00"))
    search_cost_email: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, default=Decimal("10.00"))
    search_cost_dossier: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, default=Decimal("15.00"))

    # New user settings
    new_user_free_requests: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    new_user_initial_balance: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, default=Decimal("0.00"))

    # Timestamps
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False,
        server_default=func.now(), onupdate=func.now()
    )
    updated_by_admin_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("web_users.id", ondelete="SET NULL"), nullable=True
    )

    def __repr__(self) -> str:
        return f"<PricingConfig(id={self.id}, search_name={self.search_cost_name}, search_phone={self.search_cost_phone})>"


class RegistrationRequest(Base):
    """
    Telegram registration request model (V2).
    Stores registration requests that require admin approval.
    """
    __tablename__ = "registration_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # Telegram user data
    telegram_id: Mapped[int] = mapped_column(
        BigInteger,
        unique=True,
        nullable=False,
        index=True,
        comment="Telegram user ID requesting registration"
    )
    telegram_username: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
        comment="Telegram username (optional)"
    )

    # Request status
    status: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        default="pending",
        index=True,
        comment="Status: pending, approved, rejected"
    )

    # Admin review
    reviewed_by_admin_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("web_users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="Admin who reviewed this request"
    )
    rejection_reason: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        comment="Reason for rejection (if rejected)"
    )

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True
    )
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=True
    )

    # Link token fields (for link-based registration flow)
    link_token: Mapped[Optional[str]] = mapped_column(
        String(64),
        unique=True,
        nullable=True,
        comment="Secure token for password setup link"
    )
    link_token_expires_at: Mapped[Optional[datetime]] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=True,
        comment="Link token expiration (24 hours)"
    )
    link_token_used: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
        comment="Whether link token was used"
    )

    # Relationship
    reviewed_admin: Mapped[Optional[WebUser]] = relationship(
        back_populates="registration_request",
        foreign_keys=[reviewed_by_admin_id]
    )

    def __repr__(self) -> str:
        return f"<RegistrationRequest(id={self.id}, telegram_id={self.telegram_id}, status='{self.status}')>"


class Telegram2FASession(Base):
    """
    Telegram 2FA session model (V2).
    Stores active 2FA sessions for login verification.
    """
    __tablename__ = "telegram_2fa_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # User reference
    web_user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("web_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="Web user attempting to login"
    )
    telegram_id: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        index=True,
        comment="Telegram ID for sending 2FA code"
    )

    # 2FA code
    code: Mapped[str] = mapped_column(
        String(6),
        nullable=False,
        index=True,
        comment="6-digit 2FA code"
    )

    # Request metadata
    ip_address: Mapped[Optional[str]] = mapped_column(String(45), nullable=True)
    user_agent: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Session status
    confirmed: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        index=True,
        comment="Whether code was confirmed"
    )

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        index=True,
        comment="Session expires in 5 minutes"
    )
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=True
    )

    # Relationship
    web_user: Mapped[WebUser] = relationship(back_populates="twofa_sessions")

    def __repr__(self) -> str:
        return f"<Telegram2FASession(id={self.id}, user_id={self.web_user_id}, confirmed={self.confirmed})>"


class CorrectionType(str, enum.Enum):
    """Correction type enum"""
    field_update = "field_update"
    remap = "remap"
    delete = "delete"
    bulk = "bulk"


class ComplaintStatus(str, enum.Enum):
    """Data complaint status enum"""
    pending = "pending"
    reviewed = "reviewed"
    resolved = "resolved"
    rejected = "rejected"


class TelegramLinkToken(Base):
    """
    Telegram link token storage.
    Stores tokens for linking existing web accounts to Telegram.
    """
    __tablename__ = "telegram_link_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("web_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True
    )

    token: Mapped[str] = mapped_column(
        String(64),
        unique=True,
        nullable=False,
        index=True,
        comment="Secure token for Telegram linking"
    )

    expires_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        index=True
    )

    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=func.now()
    )

    is_used: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        index=True
    )

    # Telegram data (populated after linking)
    linked_telegram_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        nullable=True,
        comment="Telegram ID after successful linking"
    )
    linked_at: Mapped[Optional[datetime]] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=True
    )

    def __repr__(self) -> str:
        return f"<TelegramLinkToken(id={self.id}, user_id={self.user_id}, used={self.is_used})>"


class DocumentCorrection(Base):
    """
    Document correction audit model.
    Tracks all corrections made to parsed_files documents in OpenSearch.
    """
    __tablename__ = "document_corrections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # OpenSearch document ID
    doc_id: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        index=True,
        comment="Document ID in OpenSearch parsed_files index"
    )

    # Link to source file (optional)
    raw_file_id: Mapped[Optional[UUID]] = mapped_column(
        Uuid(as_uuid=True),
        nullable=True,
        index=True,
        comment="Source file UUID (optional)"
    )

    # Correction type
    correction_type: Mapped[CorrectionType] = mapped_column(
        Enum(CorrectionType),
        nullable=False,
        index=True,
        comment="Type: field_update, remap, delete, bulk"
    )

    # Single field change details
    field_name: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
        comment="Changed field name (for single operations)"
    )
    old_value: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        comment="Old field value"
    )
    new_value: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        comment="New field value"
    )

    # JSON with all changes (for bulk operations)
    changes_json: Mapped[Optional[dict]] = mapped_column(
        JSON,
        nullable=True,
        comment="JSON with all changes for bulk operations"
    )

    # Who made the correction
    corrected_by_user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("web_users.id", ondelete="SET NULL"),
        nullable=False,
        index=True,
        comment="User who made the correction"
    )

    # When corrected
    corrected_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,
        comment="Correction timestamp"
    )

    # Reason for correction
    reason: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        comment="Reason for correction"
    )

    # Additional metadata
    extra_metadata: Mapped[Optional[dict]] = mapped_column(
        JSON,
        nullable=True,
        comment="Additional metadata: batch_id, source, etc."
    )

    def __repr__(self) -> str:
        return f"<DocumentCorrection(id={self.id}, doc_id='{self.doc_id[:8]}...', type='{self.correction_type}')>"


class DataComplaint(Base):
    """
    Data complaint model.
    Users can report incorrect data in parsed documents.
    """
    __tablename__ = "data_complaints"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # OpenSearch document ID
    doc_id: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        index=True,
        comment="Document ID in OpenSearch parsed_files index"
    )

    # Optional field name (null = complaint about whole record)
    field_name: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
        comment="Specific field name, or null for whole record complaint"
    )

    # Who complained
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("web_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="User who submitted the complaint"
    )

    # Complaint description
    message: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        comment="Description of the problem"
    )

    # Status
    status: Mapped[ComplaintStatus] = mapped_column(
        Enum(ComplaintStatus),
        nullable=False,
        default=ComplaintStatus.pending,
        index=True,
        comment="Status: pending, reviewed, resolved, rejected"
    )

    # Admin review
    reviewed_by_admin_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("web_users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="Admin who reviewed this complaint"
    )
    admin_comment: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        comment="Admin comment on the complaint"
    )

    # Link to correction made (if any)
    correction_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("document_corrections.id", ondelete="SET NULL"),
        nullable=True,
        comment="Link to correction made to resolve this complaint"
    )

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True
    )
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=True
    )

    def __repr__(self) -> str:
        return f"<DataComplaint(id={self.id}, doc_id='{self.doc_id}', status='{self.status}')>"


class NewsCategory(str, enum.Enum):
    planned_update = "planned_update"   # Планируемое обновление
    release = "release"                 # Выпуск обновления
    hotfix = "hotfix"                   # Исправление (хотфикс)
    maintenance = "maintenance"         # Технические работы
    news = "news"                       # Новость платформы


class NewsStatus(str, enum.Enum):
    draft = "draft"           # Черновик (видит только admin)
    published = "published"   # Опубликовано
    archived = "archived"     # Архив


class NewsPost(Base):
    """
    Platform news and announcements.
    Created by admins, visible to all authenticated users.
    """
    __tablename__ = "news_posts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    title: Mapped[str] = mapped_column(
        String(300),
        nullable=False,
        comment="Post title"
    )
    content: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        comment="Post content (markdown supported)"
    )
    category: Mapped[NewsCategory] = mapped_column(
        Enum(NewsCategory),
        nullable=False,
        default=NewsCategory.news,
        index=True,
    )
    status: Mapped[NewsStatus] = mapped_column(
        Enum(NewsStatus),
        nullable=False,
        default=NewsStatus.draft,
        index=True,
    )
    pinned: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        comment="Pinned posts shown at the top"
    )

    # Scheduling: when to make it visible (None = immediate on publish)
    scheduled_at: Mapped[Optional[datetime]] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=True,
        comment="Planned date/time for the event described (e.g. update window)"
    )

    # Author
    created_by_admin_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("web_users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
    published_at: Mapped[Optional[datetime]] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=True,
        index=True,
        comment="When the post was published"
    )

    def __repr__(self) -> str:
        return f"<NewsPost(id={self.id}, title='{self.title[:30]}', status='{self.status}')>"


class NewsReactionType(str, enum.Enum):
    like = "like"       # 👍
    heart = "heart"     # ❤️
    fire = "fire"       # 🔥
    wow = "wow"         # 😮
    sad = "sad"         # 😢
    laugh = "laugh"     # 😂


REACTION_EMOJI = {
    "like": "👍",
    "heart": "❤️",
    "fire": "🔥",
    "wow": "😮",
    "sad": "😢",
    "laugh": "😂",
}


class NewsComment(Base):
    """User comment on a news post."""
    __tablename__ = "news_comments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    post_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("news_posts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("web_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    text: Mapped[str] = mapped_column(Text, nullable=False)
    is_deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    def __repr__(self) -> str:
        return f"<NewsComment(id={self.id}, post_id={self.post_id}, user_id={self.user_id})>"


class NewsReaction(Base):
    """User reaction to a news post. One reaction per user per post."""
    __tablename__ = "news_reactions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    post_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("news_posts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("web_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    reaction: Mapped[NewsReactionType] = mapped_column(
        Enum(NewsReactionType),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )

    def __repr__(self) -> str:
        return f"<NewsReaction(post_id={self.post_id}, user_id={self.user_id}, reaction='{self.reaction}')>"


class AppealCategory(str, enum.Enum):
    """User appeal category enum"""
    general = "general"         # Общий вопрос
    billing = "billing"         # Вопрос по оплате/балансу
    technical = "technical"     # Техническая проблема
    data_error = "data_error"   # Ошибка в данных
    other = "other"             # Другое


class AppealStatus(str, enum.Enum):
    """User appeal status enum"""
    new = "new"               # Новое
    in_progress = "in_progress"  # В обработке
    closed = "closed"         # Закрыто


class AppealSource(str, enum.Enum):
    """Where the appeal came from"""
    web = "web"
    telegram = "telegram"


class UserAppeal(Base):
    """
    User appeal model.
    General support tickets from users (not tied to specific documents).
    Can come from web interface or Telegram bot.
    """
    __tablename__ = "user_appeals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # Source: web user (linked) OR telegram-only user
    web_user_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("web_users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="Web user ID (if appeal from web or linked telegram user)"
    )
    telegram_user_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        nullable=True,
        index=True,
        comment="Telegram user ID (for bot users)"
    )
    telegram_username: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
        comment="Telegram username at the time of appeal"
    )

    # Classification
    category: Mapped[AppealCategory] = mapped_column(
        Enum(AppealCategory),
        nullable=False,
        default=AppealCategory.general,
        index=True,
        comment="Appeal category"
    )
    subject: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
        comment="Short subject of the appeal"
    )
    message: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        comment="Full appeal message"
    )

    # Linked entity (optional — user can attach a search result)
    entity_id: Mapped[Optional[str]] = mapped_column(
        String(64),
        nullable=True,
        comment="OpenSearch entity_id the appeal is about (e.g. data_error appeals)"
    )

    # Source
    source: Mapped[AppealSource] = mapped_column(
        Enum(AppealSource),
        nullable=False,
        default=AppealSource.web,
        comment="Where the appeal came from: web or telegram"
    )

    # Status
    status: Mapped[AppealStatus] = mapped_column(
        Enum(AppealStatus),
        nullable=False,
        default=AppealStatus.new,
        index=True,
        comment="Status: new, in_progress, closed"
    )

    # Admin response
    admin_reply: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        comment="Admin reply to the appeal"
    )
    reviewed_by_admin_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("web_users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="Admin who handled this appeal"
    )
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=True
    )

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now()
    )

    def __repr__(self) -> str:
        return f"<UserAppeal(id={self.id}, category='{self.category}', status='{self.status}')>"


class AuditAction(str, enum.Enum):
    """Audit action types for GDPR compliance"""
    # Search operations
    SEARCH_NAME = "search_name"
    SEARCH_PHONE = "search_phone"
    SEARCH_EMAIL = "search_email"
    SEARCH_UNIVERSAL = "search_universal"

    # Data access
    VIEW_ENTITY = "view_entity"
    VIEW_DOSSIER = "view_dossier"
    DOWNLOAD_DOSSIER = "download_dossier"

    # Data modification
    CREATE_ENTITY = "create_entity"
    UPDATE_ENTITY = "update_entity"
    DELETE_ENTITY = "delete_entity"
    MERGE_ENTITIES = "merge_entities"

    # File operations
    UPLOAD_FILE = "upload_file"
    DELETE_FILE = "delete_file"
    DOWNLOAD_FILE = "download_file"

    # GDPR operations
    DATA_EXPORT = "data_export"
    DATA_DELETE_REQUEST = "data_delete_request"  # Right to be forgotten

    # Admin operations
    USER_CREATE = "user_create"
    USER_UPDATE = "user_update"
    USER_DELETE = "user_delete"
    ROLE_CHANGE = "role_change"

    # Authentication
    LOGIN = "login"
    LOGOUT = "logout"
    PASSWORD_CHANGE = "password_change"


class AuditLog(Base):
    """
    Audit log for GDPR compliance.
    Records all actions performed on personal data.

    CRITICAL: This table must be immutable (INSERT only, no UPDATE/DELETE)
    except for automated retention cleanup.
    """
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # Who performed the action
    user_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("web_users.id", ondelete="SET NULL"),
        nullable=True,  # Nullable for system actions
        index=True,
        comment="User who performed the action (NULL for system)"
    )
    username: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
        comment="Username snapshot (preserved even if user deleted)"
    )

    # What action was performed
    action: Mapped[AuditAction] = mapped_column(
        Enum(AuditAction),
        nullable=False,
        index=True,
        comment="Action type (search, view, delete, etc.)"
    )

    # What entity was affected
    entity_id: Mapped[Optional[str]] = mapped_column(
        String(64),
        nullable=True,
        index=True,
        comment="Entity ID (if applicable)"
    )

    # Additional identifiers
    raw_file_id: Mapped[Optional[str]] = mapped_column(
        String(64),
        nullable=True,
        index=True,
        comment="File ID (for file operations)"
    )

    # Search query (for search operations)
    search_query: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        comment="Search query text (for audit trail)"
    )

    # Results count (for searches)
    results_count: Mapped[Optional[int]] = mapped_column(
        Integer,
        nullable=True,
        comment="Number of results returned"
    )

    # Request metadata
    ip_address: Mapped[Optional[str]] = mapped_column(
        String(45),  # IPv6 max length
        nullable=True,
        index=True,
        comment="Client IP address"
    )
    user_agent: Mapped[Optional[str]] = mapped_column(
        String(512),
        nullable=True,
        comment="Client user agent"
    )

    # Timestamps
    timestamp: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,
        comment="Action timestamp"
    )

    # Additional metadata (JSON)
    extra_data: Mapped[Optional[dict]] = mapped_column(
        "metadata",
        JSON,
        nullable=True,
        comment="Additional metadata (endpoint, status_code, etc.)"
    )

    # Success/failure
    success: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        comment="Whether the action succeeded"
    )
    error_message: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        comment="Error message if failed"
    )

    def __repr__(self) -> str:
        return f"<AuditLog(id={self.id}, user={self.username}, action='{self.action}', timestamp='{self.timestamp}')>"
