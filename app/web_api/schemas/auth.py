"""
Authentication schemas for request and response validation.
"""
from pydantic import BaseModel, Field, field_validator
from typing import Optional
from utils.validators import InputValidator


class RegisterRequest(BaseModel):
    """User registration request"""
    username: str = Field(..., description="Username (3-30 characters, alphanumeric with - and _)")
    email: Optional[str] = Field(default=None, description="Email address (optional)")
    password: str = Field(..., description="Password (min 8 characters, must contain letter and digit)")
    first_name: Optional[str] = Field(default=None, description="First name")
    last_name: Optional[str] = Field(default=None, description="Last name")

    @field_validator("username")
    @classmethod
    def validate_username(cls, v: str) -> str:
        is_valid, error = InputValidator.validate_username(v)
        if not is_valid:
            raise ValueError(error)
        return v.strip()

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        is_valid, error = InputValidator.validate_email(v)
        if not is_valid:
            raise ValueError(error)
        return v.strip().lower()

    @field_validator("password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        is_valid, error = InputValidator.validate_password(v)
        if not is_valid:
            raise ValueError(error)
        return v

    class Config:
        json_schema_extra = {
            "example": {
                "username": "ivan_petrov",
                "email": "ivan@example.com",
                "password": "SecurePass123",
                "first_name": "Иван",
                "last_name": "Петров"
            }
        }


class LoginRequest(BaseModel):
    """User login request"""
    username: str = Field(..., description="Username")
    password: str = Field(..., description="Password")

    class Config:
        json_schema_extra = {
            "example": {
                "username": "ivan_petrov",
                "password": "SecurePass123"
            }
        }


class TokenResponse(BaseModel):
    """Token response after successful authentication"""
    access_token: str = Field(..., description="JWT access token")
    refresh_token: str = Field(..., description="JWT refresh token")
    token_type: str = Field(default="bearer", description="Token type")
    expires_in: int = Field(..., description="Access token expiration in seconds")

    class Config:
        json_schema_extra = {
            "example": {
                "access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
                "refresh_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
                "token_type": "bearer",
                "expires_in": 1800
            }
        }


class RefreshTokenRequest(BaseModel):
    """Refresh token request"""
    refresh_token: str = Field(..., description="Refresh token")

    class Config:
        json_schema_extra = {
            "example": {
                "refresh_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."
            }
        }


class RegisterResponse(BaseModel):
    """User registration response"""
    user_id: int = Field(..., description="User ID")
    username: str = Field(..., description="Username")
    email: Optional[str] = Field(default=None, description="Email address")
    free_requests_count: int = Field(..., description="Number of free requests")
    message: str = Field(..., description="Success message")

    class Config:
        json_schema_extra = {
            "example": {
                "user_id": 123,
                "username": "ivan_petrov",
                "email": "ivan@example.com",
                "free_requests_count": 5,
                "message": "Registration successful! You have been granted 5 free requests."
            }
        }


class RequestPasswordResetRequest(BaseModel):
    """Request password reset (send email with reset link)"""
    email: str = Field(..., description="User email address")

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        is_valid, error = InputValidator.validate_email(v)
        if not is_valid:
            raise ValueError(error)
        return v.strip().lower()

    class Config:
        json_schema_extra = {
            "example": {
                "email": "ivan@example.com"
            }
        }


class ResetPasswordRequest(BaseModel):
    """Reset password using token from email"""
    token: str = Field(..., description="Password reset token from email")
    new_password: str = Field(..., description="New password (min 8 characters, must contain letter and digit)")

    @field_validator("new_password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        is_valid, error = InputValidator.validate_password(v)
        if not is_valid:
            raise ValueError(error)
        return v

    class Config:
        json_schema_extra = {
            "example": {
                "token": "random_secure_token_here",
                "new_password": "NewSecurePass123"
            }
        }


class LoginResponse(BaseModel):
    """
    Unified login response supporting both direct login and 2FA flow.

    If requires_2fa = False: Contains tokens for immediate login
    If requires_2fa = True: Contains session_id for 2FA verification
    """
    requires_2fa: bool = Field(..., description="Whether 2FA verification is required")

    # Tokens (when requires_2fa = False)
    access_token: Optional[str] = Field(None, description="JWT access token")
    refresh_token: Optional[str] = Field(None, description="JWT refresh token")
    token_type: Optional[str] = Field(None, description="Token type (bearer)")
    expires_in: Optional[int] = Field(None, description="Access token expiration in seconds")

    # Telegram linking suggestion (when requires_2fa = False and no Telegram linked)
    suggest_telegram_link: Optional[bool] = Field(
        None,
        description="True if user should link Telegram for 2FA"
    )
    telegram_bot_username: Optional[str] = Field(
        None,
        description="Telegram bot username for linking"
    )

    # User role
    role: Optional[str] = Field(None, description="User role: user, moderator, admin")

    # 2FA session info (when requires_2fa = True)
    session_id: Optional[str] = Field(None, description="2FA session ID for verification")
    message: Optional[str] = Field(None, description="Message for user (e.g. 'Code sent to Telegram')")

    class Config:
        json_schema_extra = {
            "examples": [
                {
                    "summary": "Direct login (no 2FA)",
                    "value": {
                        "requires_2fa": False,
                        "access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
                        "refresh_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
                        "token_type": "bearer",
                        "expires_in": 1800,
                        "suggest_telegram_link": True,
                        "telegram_bot_username": "k101_bot"
                    }
                },
                {
                    "summary": "2FA required",
                    "value": {
                        "requires_2fa": True,
                        "session_id": "12345",
                        "message": "2FA code sent to your Telegram"
                    }
                }
            ]
        }


class TelegramLinkResponse(BaseModel):
    """Response for Telegram link generation"""
    deep_link: str = Field(..., description="Deep link URL for Telegram bot")
    expires_in: int = Field(..., description="Link expiration time in seconds")
    message: str = Field(..., description="Instruction message for user")

    class Config:
        json_schema_extra = {
            "example": {
                "deep_link": "https://t.me/k101_bot?start=link_abc123def456",
                "expires_in": 900,
                "message": "Click the link to open Telegram and link your account"
            }
        }
