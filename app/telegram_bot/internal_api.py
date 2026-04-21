"""
Internal API for Telegram Bot
Provides endpoints for Web API to access bot data (balance, user info)
Protected with X-Internal-API-Key header
"""
import os
import logging
import asyncio
from typing import Optional
from decimal import Decimal
from fastapi import FastAPI, Depends, HTTPException, status, Header
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from pydantic import BaseModel
from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from models import User

logger = logging.getLogger(__name__)

# FastAPI app
app = FastAPI(
    title="Telegram Bot Internal API",
    description="Internal endpoints for Web API integration",
    version="1.0.0"
)

# Database setup
async_db_url = os.getenv("DB_URL_ASYNC")
if not async_db_url:
    raise RuntimeError("DB_URL_ASYNC environment variable is not set")

engine = create_async_engine(async_db_url, echo=False)
async_session_maker = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False
)

# Internal API Key
INTERNAL_API_KEY = os.getenv("INTERNAL_API_KEY", "change-this-in-production-to-secure-random-key")

# Bot instance for sending messages
BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN environment variable is not set")

bot = Bot(
    token=BOT_TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML)
)


# Schemas
class BalanceResponse(BaseModel):
    telegram_id: int
    balance: float
    free_requests_count: int = 0
    username: Optional[str] = None


class UserInfoResponse(BaseModel):
    telegram_id: int
    username: Optional[str]
    first_name: Optional[str]
    last_name: Optional[str]
    balance: float
    role: str
    is_blocked: bool
    registration_date: str


class ResetBalanceRequest(BaseModel):
    new_balance: float = 0.0


class ResetBalanceResponse(BaseModel):
    success: bool
    telegram_id: int
    old_balance: float
    new_balance: float


# Dependencies
async def get_db_session():
    """Database session dependency"""
    async with async_session_maker() as session:
        try:
            yield session
        except Exception as e:
            logger.error(f"Database session error: {e}")
            await session.rollback()
            raise
        finally:
            await session.close()


async def verify_internal_api_key(x_internal_api_key: Optional[str] = Header(None)):
    """Verify Internal API Key from header"""
    if not x_internal_api_key:
        logger.warning("Internal API call without X-Internal-API-Key header")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-Internal-API-Key header"
        )

    if x_internal_api_key != INTERNAL_API_KEY:
        logger.warning(f"Invalid Internal API Key attempt: {x_internal_api_key[:8]}...")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid Internal API Key"
        )


# Endpoints
@app.get(
    "/internal/balance/{telegram_id}",
    response_model=BalanceResponse,
    summary="Get user balance",
    description="Get Telegram user balance (called from Web API during linking)"
)
async def get_balance(
    telegram_id: int,
    db: AsyncSession = Depends(get_db_session),
    _: None = Depends(verify_internal_api_key)
):
    """
    Get user balance by telegram_id

    Security: Protected with Internal API Key

    Args:
        telegram_id: Telegram user ID

    Returns:
        Balance information

    Raises:
        404: User not found
    """
    query = select(User).where(User.user_telegram_id == telegram_id)
    result = await db.execute(query)
    user = result.scalar_one_or_none()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"User with telegram_id {telegram_id} not found"
        )

    logger.info(f"Balance retrieved for telegram_id={telegram_id}: balance={user.balance}, free_requests={user.free_requests_count}")

    return BalanceResponse(
        telegram_id=telegram_id,
        balance=float(user.balance),
        free_requests_count=user.free_requests_count,
        username=user.username
    )


@app.post(
    "/internal/reset-balance/{telegram_id}",
    response_model=ResetBalanceResponse,
    summary="Reset user balance",
    description="Reset Telegram user balance to 0 (or specified value) after migration"
)
async def reset_balance(
    telegram_id: int,
    request: ResetBalanceRequest,
    db: AsyncSession = Depends(get_db_session),
    _: None = Depends(verify_internal_api_key)
):
    """
    Reset user balance (optional, for balance migration)

    Security: Protected with Internal API Key

    Args:
        telegram_id: Telegram user ID
        request: New balance value (default 0.0)

    Returns:
        Old and new balance

    Raises:
        404: User not found
    """
    query = select(User).where(User.user_telegram_id == telegram_id)
    result = await db.execute(query)
    user = result.scalar_one_or_none()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"User with telegram_id {telegram_id} not found"
        )

    old_balance = float(user.balance)
    user.balance = Decimal(str(request.new_balance))

    await db.commit()
    await db.refresh(user)

    logger.info(
        f"Balance reset for telegram_id={telegram_id}: "
        f"{old_balance} → {request.new_balance}"
    )

    return ResetBalanceResponse(
        success=True,
        telegram_id=telegram_id,
        old_balance=old_balance,
        new_balance=float(user.balance)
    )


@app.get(
    "/internal/user/{telegram_id}",
    response_model=UserInfoResponse,
    summary="Get user info",
    description="Get full Telegram user information"
)
async def get_user_info(
    telegram_id: int,
    db: AsyncSession = Depends(get_db_session),
    _: None = Depends(verify_internal_api_key)
):
    """
    Get full user information by telegram_id

    Security: Protected with Internal API Key

    Args:
        telegram_id: Telegram user ID

    Returns:
        Full user information

    Raises:
        404: User not found
    """
    query = select(User).where(User.user_telegram_id == telegram_id)
    result = await db.execute(query)
    user = result.scalar_one_or_none()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"User with telegram_id {telegram_id} not found"
        )

    logger.info(f"User info retrieved for telegram_id={telegram_id}")

    return UserInfoResponse(
        telegram_id=telegram_id,
        username=user.username,
        first_name=user.first_name,
        last_name=user.last_name,
        balance=float(user.balance),
        role=user.role.value,
        is_blocked=user.is_blocked,
        registration_date=user.registration_date.isoformat()
    )


@app.get("/health", summary="Health check")
async def health_check():
    """Health check endpoint"""
    return {"status": "ok", "service": "telegram_bot_internal_api"}


# ============================================================================
# Telegram V2 Integration - Notification Endpoints
# ============================================================================

class Send2FACodeRequest(BaseModel):
    telegram_id: int
    code: str
    session_id: int


class Send2FACodeResponse(BaseModel):
    success: bool
    message: str


class NotifyRegistrationApprovedRequest(BaseModel):
    telegram_id: int
    username: Optional[str]
    temp_password: Optional[str] = None
    link_url: Optional[str] = None 


class NotifyRegistrationApprovedResponse(BaseModel):
    success: bool
    message: str


class NotifyRegistrationRejectedRequest(BaseModel):
    telegram_id: int
    reason: Optional[str] = None


class NotifyRegistrationRejectedResponse(BaseModel):
    success: bool
    message: str


@app.post(
    "/internal/send-2fa-code",
    response_model=Send2FACodeResponse,
    summary="Send 2FA code to Telegram user",
    description="Send 2FA code via Telegram bot. Called by Web API during login."
)
async def send_2fa_code(
    request: Send2FACodeRequest,
    _: None = Depends(verify_internal_api_key)
):
    """
    Send 2FA code to Telegram user (Telegram V2)

    Called by Web API when user initiates 2FA login.
    Bot sends code to user's Telegram.

    Security: Protected with Internal API Key

    Args:
        request: telegram_id, code, session_id

    Returns:
        {
            "success": True,
            "message": "2FA code sent"
        }
    """
    try:
        message_text = (
            "🔐 <b>Код подтверждения 2FA</b>\n\n"
            f"Ваш код: <code>{request.code}</code>\n\n"
            "⏰ Код действителен 5 минут\n\n"
            "💡 Если вы не запрашивали этот код, проигнорируйте это сообщение."
        )

        await bot.send_message(
            chat_id=request.telegram_id,
            text=message_text,
            parse_mode="HTML"
        )

        logger.info(
            f"2FA code sent to telegram_id={request.telegram_id}, "
            f"session_id={request.session_id}"
        )

        return Send2FACodeResponse(
            success=True,
            message="2FA code sent successfully"
        )

    except Exception as e:
        logger.exception(f"Error sending 2FA code to telegram_id={request.telegram_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to send 2FA code: {str(e)}"
        )


@app.post(
    "/internal/notify-registration-approved",
    response_model=NotifyRegistrationApprovedResponse,
    summary="Notify user about approved registration",
    description="Send approval notification via Telegram bot. Called by Admin Panel."
)
async def notify_registration_approved(
    request: NotifyRegistrationApprovedRequest,
    _: None = Depends(verify_internal_api_key)
):
    """
    Notify user about approved registration (Telegram V2)

    Called by Admin Panel when admin approves registration request.

    Security: Protected with Internal API Key

    Args:
        request: telegram_id, username, temp_password

    Returns:
        {
            "success": True,
            "message": "Notification sent"
        }
    """
    try:
        # Validate that link_url is provided
        if not request.link_url:
            logger.error(f"Invalid notification request: no link_url provided")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="link_url is required"
            )

        # User creates account via frontend link
        message_text = (
            "✅ <b>Ваша заявка на регистрацию одобрена!</b>\n\n"
            "🔗 <b>Завершите регистрацию по ссылке:</b>\n"
            f"{request.link_url}\n\n"
            "📝 <b>На странице регистрации вам нужно:</b>\n"
            "1️⃣ Придумать username (логин)\n"
            "2️⃣ Установить пароль (минимум 8 символов)\n\n"
            "⏰ <b>Важно:</b> Ссылка действительна 24 часа\n\n"
            "🔐 <b>После завершения регистрации:</b>\n"
            "• Войдите в Web портал с вашими данными\n"
            "• Пополните баланс через Plisio\n"
            "• Используйте все функции поиска\n\n"
            "💡 При входе будет отправлен 2FA код в этот чат для безопасности"
        )

        await bot.send_message(
            chat_id=request.telegram_id,
            text=message_text,
            parse_mode="HTML"
        )

        logger.info(
            f"Registration approval notification sent to telegram_id={request.telegram_id}, "
            f"username={request.username}"
        )

        return NotifyRegistrationApprovedResponse(
            success=True,
            message="Approval notification sent successfully"
        )

    except Exception as e:
        logger.exception(
            f"Error sending approval notification to telegram_id={request.telegram_id}: {e}"
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to send notification: {str(e)}"
        )


@app.post(
    "/internal/notify-registration-rejected",
    response_model=NotifyRegistrationRejectedResponse,
    summary="Notify user about rejected registration",
    description="Send rejection notification via Telegram bot. Called by Admin Panel."
)
async def notify_registration_rejected(
    request: NotifyRegistrationRejectedRequest,
    _: None = Depends(verify_internal_api_key)
):
    """
    Notify user about rejected registration (Telegram V2)

    Called by Admin Panel when admin rejects registration request.

    Security: Protected with Internal API Key

    Args:
        request: telegram_id, reason (optional)

    Returns:
        {
            "success": True,
            "message": "Notification sent"
        }
    """
    try:
        message_text = (
            "❌ <b>Ваш запрос на регистрацию отклонен</b>\n\n"
        )

        if request.reason:
            message_text += f"📝 Причина: {request.reason}\n\n"

        message_text += (
            "💡 Для уточнения деталей обратитесь к администратору.\n"
            "Вы можете отправить новый запрос позже."
        )

        await bot.send_message(
            chat_id=request.telegram_id,
            text=message_text,
            parse_mode="HTML"
        )

        logger.info(
            f"Registration rejection notification sent to telegram_id={request.telegram_id}"
        )

        return NotifyRegistrationRejectedResponse(
            success=True,
            message="Rejection notification sent successfully"
        )

    except Exception as e:
        logger.exception(
            f"Error sending rejection notification to telegram_id={request.telegram_id}: {e}"
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to send notification: {str(e)}"
        )


if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("INTERNAL_API_PORT", "8001"))
    uvicorn.run(app, host="0.0.0.0", port=port)
