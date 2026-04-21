"""
Pydantic schemas for Telegram Integration V2
Registration moderation and 2FA login
"""
from datetime import datetime
from typing import Optional, List
from pydantic import BaseModel, Field, field_validator


# ===== Registration Request Schemas =====

class RegistrationRequestSchema(BaseModel):
    """Schema for registration request"""
    id: int
    telegram_id: int
    telegram_username: Optional[str] = None
    status: str
    reviewed_by_admin_id: Optional[int] = None
    rejection_reason: Optional[str] = None
    created_at: datetime
    reviewed_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class RegistrationRequestsListResponse(BaseModel):
    """Response for list of registration requests"""
    total: int
    requests: List[RegistrationRequestSchema]
    page: int
    page_size: int
    total_pages: int


class ApproveRegistrationRequest(BaseModel):
    """Request to approve registration"""
    pass  # No additional fields needed, just POST to approve


class RejectRegistrationRequest(BaseModel):
    """Request to reject registration"""
    reason: Optional[str] = Field(
        None,
        description="Optional reason for rejection",
        max_length=500
    )


class ApproveRegistrationResponse(BaseModel):
    """Response after approving registration"""
    success: bool
    user_id: Optional[int] = None  # None until user creates account via link
    telegram_id: int
    username: Optional[str] = None  # None until user chooses username
    message: str


class RejectRegistrationResponse(BaseModel):
    """Response after rejecting registration"""
    success: bool
    telegram_id: int
    reason: Optional[str] = None
    message: str


# ===== 2FA Login Schemas =====

class SetupPasswordRequest(BaseModel):
    """Request to create account via link token"""
    token: str = Field(..., description="Link token from registration approval")
    username: str = Field(..., min_length=3, max_length=50, description="Desired username")
    password: str = Field(..., min_length=8, max_length=100, description="Password (min 8 chars)")

    @field_validator('username')
    @classmethod
    def validate_username(cls, v: str) -> str:
        if not v.replace('_', '').isalnum():
            raise ValueError('Username must contain only letters, numbers, and underscores')
        return v

    @field_validator('password')
    @classmethod
    def validate_password(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError('Password must be at least 8 characters')
        return v


class SetupPasswordResponse(BaseModel):
    """Response after setting up password"""
    success: bool
    username: str
    message: str


class Login2FARequest(BaseModel):
    """Request to login with 2FA"""
    username: str = Field(..., min_length=3, max_length=50)
    password: str = Field(..., min_length=8)
    ip_address: Optional[str] = Field(None, max_length=45)
    user_agent: Optional[str] = None


class Login2FAResponse(BaseModel):
    """Response after initiating 2FA login"""
    session_id: str = Field(..., description="2FA session ID for verification")
    telegram_id: int = Field(..., description="Telegram ID where code was sent")
    expires_in: int = Field(300, description="Session expiration in seconds (5 minutes)")
    message: str = Field(..., description="User-friendly message")


class Verify2FARequest(BaseModel):
    """Request to verify 2FA code"""
    session_id: str = Field(..., description="2FA session ID from login")
    code: str = Field(..., min_length=6, max_length=6, description="6-digit code")

    @field_validator('code')
    @classmethod
    def validate_code(cls, v: str) -> str:
        if not v.isdigit():
            raise ValueError('Code must contain only digits')
        if len(v) != 6:
            raise ValueError('Code must be exactly 6 digits')
        return v


class Verify2FAResponse(BaseModel):
    """Response after verifying 2FA"""
    success: bool = Field(True, description="Always true on success")
    access_token: str = Field(..., description="JWT access token")
    refresh_token: str = Field(..., description="JWT refresh token")
    token_type: str = Field("bearer", description="Token type")
    expires_in: int = Field(1800, description="Access token expiration in seconds")
    role: Optional[str] = Field(None, description="User role: user, moderator, admin")
    message: str = Field(..., description="Success message")


# ===== Telegram Bot Internal API Schemas =====

class CreateRegistrationRequestInternal(BaseModel):
    """Internal API: Create registration request from Telegram Bot"""
    telegram_id: int
    telegram_username: Optional[str] = None


class Send2FACodeInternal(BaseModel):
    """Internal API: Request to send 2FA code"""
    telegram_id: int
    code: str = Field(..., min_length=6, max_length=6)
    web_user_id: int


class CheckRegistrationStatusInternal(BaseModel):
    """Internal API: Check registration status"""
    telegram_id: int


class CheckRegistrationStatusResponse(BaseModel):
    """Response for registration status check"""
    exists: bool
    status: Optional[str] = None  # pending, approved, rejected
    approved: bool
    message: str
