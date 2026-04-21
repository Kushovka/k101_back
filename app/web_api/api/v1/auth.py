"""
Authentication endpoints: register, login, refresh token, password reset.
"""
import logging
import httpx
import secrets
from decimal import Decimal
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, status, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from dependencies import get_db_session
from services import AuthService
from services.email_service import EmailService
from schemas import (
    RegisterRequest,
    RegisterResponse,
    LoginRequest,
    TokenResponse,
    RefreshTokenRequest,
    RequestPasswordResetRequest,
    ResetPasswordRequest,
    LoginResponse
)
from schemas.telegram_v2 import (
    SetupPasswordRequest,
    SetupPasswordResponse,
    Login2FARequest,
    Login2FAResponse,
    Verify2FARequest,
    Verify2FAResponse
)
from config import settings
from models import WebUser, Telegram2FASession, RegistrationRequest, UserRole
from utils import PasswordHandler

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post(
    "/register",
    response_model=RegisterResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register new user",
    description="Create a new user account. Username must be unique."
)
async def register(
    request: RegisterRequest,
    db: AsyncSession = Depends(get_db_session)
):
    """
    Register a new user.

    - **username**: Unique username (3-30 characters)
    - **password**: Password (min 8 characters, must contain letter and digit)
    - **email**: Optional email address
    - **first_name**: Optional first name
    - **last_name**: Optional last name

    Returns user information and initial free requests count.
    """
    auth_service = AuthService(db)

    try:
        user, is_new = await auth_service.register_user(
            username=request.username,
            password=request.password,
            email=request.email,
            first_name=request.first_name,
            last_name=request.last_name
        )

        if not is_new:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="User already exists"
            )

        logger.info(f"User registered successfully: {user.username}")

        message = f"Registration successful! You have been granted {user.free_requests_count} free requests."

        return RegisterResponse(
            user_id=user.id,
            username=user.username,
            email=user.email,
            free_requests_count=user.free_requests_count,
            message=message
        )

    except ValueError as e:
        logger.warning(f"Registration failed: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        logger.error(f"Registration error: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Registration failed"
        )


@router.post(
    "/login",
    response_model=LoginResponse,
    summary="Login user",
    description="Authenticate user and return tokens or initiate 2FA flow."
)
async def login(
    login_request: LoginRequest,
    request: Request,
    db: AsyncSession = Depends(get_db_session)
):
    """
    Authenticate user with unified login flow.

    - **username**: Username
    - **password**: Password

    Returns:
    - If 2FA NOT required: JWT tokens + suggest_telegram_link flag
    - If 2FA required: session_id for 2FA verification (code sent to Telegram)

    Use /auth/verify-2fa to complete login when requires_2fa=true.
    """
    auth_service = AuthService(db)

    # Authenticate user
    user, error_code = await auth_service.authenticate_user(
        username=login_request.username,
        password=login_request.password
    )

    if not user:
        logger.warning(f"Login failed for username: {login_request.username}, error: {error_code}")

        if error_code == "user_blocked":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User account is blocked. Please contact support.",
            )
        else:
            # Generic error for user_not_found and invalid_password (security)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid username or password",
                headers={"WWW-Authenticate": "Bearer"},
            )

    # Get request metadata
    user_agent = request.headers.get("user-agent")
    ip_address = request.client.host if request.client else None

    # Check if 2FA is required
    if False and user.requires_2fa and user.telegram_id:  # 2FA disabled
        # Generate 6-digit code
        code = ''.join([str(secrets.randbelow(10)) for _ in range(6)])

        # Create 2FA session
        expires_at = datetime.now(timezone.utc) + timedelta(minutes=5)

        twofa_session = Telegram2FASession(
            web_user_id=user.id,
            telegram_id=user.telegram_id,
            code=code,
            ip_address=ip_address,
            user_agent=user_agent,
            expires_at=expires_at,
            confirmed=False
        )

        db.add(twofa_session)
        await db.commit()
        await db.refresh(twofa_session)

        # Send code to Telegram bot
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.post(
                    f"{settings.telegram_bot_url}/internal/send-2fa-code",
                    json={
                        "telegram_id": user.telegram_id,
                        "code": code,
                        "session_id": twofa_session.id
                    },
                    headers={"X-Internal-API-Key": settings.internal_api_key}
                )
                response.raise_for_status()
                logger.info(
                    f"2FA code sent to Telegram for user {user.username} (ID: {user.id}). "
                    f"Session ID: {twofa_session.id}"
                )
        except httpx.HTTPStatusError as e:
            logger.error(
                f"Failed to send 2FA code to Telegram: HTTP {e.response.status_code}. "
                f"User: {user.username}, Session: {twofa_session.id}"
            )
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Failed to send 2FA code. Please try again later."
            )
        except httpx.RequestError as e:
            logger.error(
                f"Failed to connect to Telegram bot service: {e}. "
                f"User: {user.username}, Session: {twofa_session.id}"
            )
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Telegram service unavailable. Please try again later."
            )

        return LoginResponse(
            requires_2fa=True,
            session_id=str(twofa_session.id),
            message="2FA code sent to your Telegram. Please check your messages."
        )

    # No 2FA required - create tokens directly
    access_token, refresh_token = await auth_service.create_tokens(
        user=user,
        user_agent=user_agent,
        ip_address=ip_address
    )

    logger.info(f"User logged in successfully: {user.username}")

    # Check if we should suggest Telegram linking
    suggest_telegram_link = not user.telegram_id
    telegram_bot_username = settings.telegram_bot_username if suggest_telegram_link else None

    return LoginResponse(
        requires_2fa=False,
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        expires_in=settings.access_token_expire_minutes * 60,
        suggest_telegram_link=suggest_telegram_link,
        telegram_bot_username=telegram_bot_username,
        role=user.role.value
    )


@router.post(
    "/refresh",
    response_model=TokenResponse,
    summary="Refresh access token",
    description="Get a new access token using refresh token."
)
async def refresh_token(
    refresh_request: RefreshTokenRequest,
    db: AsyncSession = Depends(get_db_session)
):
    """
    Refresh access token.

    - **refresh_token**: Valid refresh token

    Returns new JWT access token (30 min) and same refresh token.
    """
    auth_service = AuthService(db)

    new_access_token = await auth_service.refresh_access_token(
        refresh_token=refresh_request.refresh_token
    )

    if not new_access_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    logger.info("Access token refreshed successfully")

    return TokenResponse(
        access_token=new_access_token,
        refresh_token=refresh_request.refresh_token,
        token_type="bearer",
        expires_in=settings.access_token_expire_minutes * 60
    )


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Logout user",
    description="Revoke refresh token (logout user)."
)
async def logout(
    refresh_request: RefreshTokenRequest,
    db: AsyncSession = Depends(get_db_session)
):
    """
    Logout user by revoking refresh token.

    - **refresh_token**: Refresh token to revoke

    Returns 204 No Content on success.
    """
    auth_service = AuthService(db)

    revoked = await auth_service.revoke_refresh_token(
        refresh_token=refresh_request.refresh_token
    )

    if not revoked:
        logger.warning("Logout failed: refresh token not found")
        # Don't throw error for security reasons
        pass

    logger.info("User logged out successfully")
    return None


@router.post(
    "/request-password-reset",
    status_code=status.HTTP_200_OK,
    summary="Request password reset",
    description="Send password reset email to user's email address."
)
async def request_password_reset(
    request: RequestPasswordResetRequest,
    db: AsyncSession = Depends(get_db_session)
):
    """
    Запросить сброс пароля через email.

    - **email**: Email адрес пользователя

    Отправляет письмо со ссылкой для сброса пароля.
    По соображениям безопасности всегда возвращает успешный ответ,
    даже если пользователь с таким email не найден.
    """
    # Находим пользователя по email
    result = await db.execute(
        select(WebUser).where(WebUser.email == request.email)
    )
    user = result.scalar_one_or_none()

    # По соображениям безопасности не раскрываем существование email
    if not user:
        logger.info(f"Password reset requested for non-existent email: {request.email}")
        return {
            "message": "If the email exists in our system, a password reset link has been sent."
        }

    # Создаем токен сброса
    try:
        reset_token = await EmailService.create_password_reset_token(user.id, db)

        # Отправляем письмо
        sent = await EmailService.send_password_reset_email(user, reset_token)

        if not sent:
            logger.error(f"Failed to send password reset email to {user.email}")
            # Не раскрываем ошибку пользователю
        else:
            logger.info(f"Password reset email sent to {user.email}")

    except Exception as e:
        logger.error(f"Error processing password reset for {request.email}: {e}", exc_info=True)
        # Не раскрываем ошибку пользователю

    return {
        "message": "If the email exists in our system, a password reset link has been sent."
    }


@router.post(
    "/reset-password",
    status_code=status.HTTP_200_OK,
    summary="Reset password",
    description="Reset user password using token from email."
)
async def reset_password(
    request: ResetPasswordRequest,
    db: AsyncSession = Depends(get_db_session)
):
    """
    Сбросить пароль используя токен из письма.

    - **token**: Токен из письма
    - **new_password**: Новый пароль

    Изменяет пароль пользователя на новый.
    """
    # Проверяем токен
    user_id = await EmailService.verify_password_reset_token(request.token, db)

    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired password reset token"
        )

    # Находим пользователя
    result = await db.execute(
        select(WebUser).where(WebUser.id == user_id)
    )
    user = result.scalar_one_or_none()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    # Обновляем пароль
    new_password_hash = PasswordHandler.hash_password(request.new_password)
    user.password_hash = new_password_hash
    await db.commit()

    logger.info(f"Password reset successfully for user: {user.username}")

    return {
        "message": "Password has been reset successfully. You can now login with your new password.",
        "username": user.username
    }


# ============================================================================
# Telegram V2 Integration - 2FA Login Endpoints
# ============================================================================

@router.post(
    "/setup-password",
    response_model=SetupPasswordResponse,
    summary="Create account via link token",
    description="Complete registration by creating account with username and password (Telegram V2)."
)
async def setup_password(
    request: SetupPasswordRequest,
    db: AsyncSession = Depends(get_db_session)
):
    """
    Create account via link token (NEW FLOW).

    This endpoint is used when:
    1. Admin approved registration request
    2. User received link to frontend with token
    3. User enters username + password to create account

    - **token**: Link token from registration approval
    - **username**: Desired username (3-50 chars)
    - **password**: New password (min 8 characters)

    Returns success confirmation.
    """
    logger.info(f"Account creation requested with token")

    # 1. Find registration request by token
    reg_result = await db.execute(
        select(RegistrationRequest).where(
            RegistrationRequest.link_token == request.token
        )
    )
    reg_request = reg_result.scalar_one_or_none()

    # 2. Validate token
    if not reg_request:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invalid or expired token"
        )

    expires_at = reg_request.link_token_expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at < datetime.now(timezone.utc):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Token expired. Contact administrator."
        )

    if reg_request.link_token_used:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Token already used. Use /login."
        )

    if reg_request.status != "approved":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Registration not approved (status: {reg_request.status})"
        )

    # 3. Check that user with this telegram_id doesn't exist
    existing_user_result = await db.execute(
        select(WebUser).where(WebUser.telegram_id == reg_request.telegram_id)
    )
    if existing_user_result.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User already exists for this Telegram account"
        )

    # 4. Check that username isn't taken
    username_check = await db.execute(
        select(WebUser).where(WebUser.username == request.username)
    )
    if username_check.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Username '{request.username}' is already taken"
        )

    # 5. Get balance from Telegram Bot
    telegram_balance = Decimal("0.0")
    telegram_free_requests = settings.new_user_free_requests  # Use config value instead of 0

    try:
        telegram_bot_url = settings.telegram_bot_url
        balance_url = f"{telegram_bot_url}/internal/balance/{reg_request.telegram_id}"

        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(
                balance_url,
                headers={"X-Internal-API-Key": settings.internal_api_key}
            )
            if response.status_code == 200:
                balance_data = response.json()
                telegram_balance = Decimal(str(balance_data.get("balance", 0.0)))
                telegram_free_requests = balance_data.get("free_requests_count", settings.new_user_free_requests)
                logger.info(f"Retrieved Telegram balance for {reg_request.telegram_id}: {telegram_balance}, free_requests: {telegram_free_requests}")
    except Exception as e:
        logger.warning(f"Failed to retrieve Telegram balance: {e}. Using defaults: balance=0.0, free_requests={telegram_free_requests}")
        # Continue with default values if telegram bot unreachable

    # 6. CREATE WebUser with balance from Telegram
    new_user = WebUser(
        username=request.username,
        password_hash=PasswordHandler.hash_password(request.password),
        telegram_id=reg_request.telegram_id,
        telegram_username=reg_request.telegram_username,
        password_set=True,
        requires_2fa=True,  # Enable 2FA for telegram users
        role=UserRole.user,
        balance=telegram_balance,  # IMPORTANT: Use Telegram balance
        free_requests_count=telegram_free_requests,
        registration_date=datetime.now(timezone.utc)
    )

    db.add(new_user)

    # 7. Mark token as used
    reg_request.link_token_used = True

    await db.commit()
    await db.refresh(new_user)

    logger.info(
        f"User created via link token: {new_user.username} "
        f"(telegram_id={reg_request.telegram_id}, balance={telegram_balance})"
    )

    return SetupPasswordResponse(
        success=True,
        username=new_user.username,
        message="Account created successfully. You can now login with 2FA."
    )


@router.post(
    "/login-2fa",
    response_model=Login2FAResponse,
    summary="Login with 2FA (Telegram V2)",
    description="Authenticate with username + password, receive 2FA code via Telegram."
)
async def login_2fa(
    login_request: Login2FARequest,
    request: Request,
    db: AsyncSession = Depends(get_db_session)
):
    """
    Login with username + password (2FA via Telegram).

    Step 1 of 2FA login:
    1. Authenticate username + password
    2. Generate 6-digit 2FA code
    3. Send code to user's Telegram
    4. Return session_id for verification

    - **username**: Username
    - **password**: Password
    - **ip_address**: Optional IP address (auto-detected if not provided)
    - **user_agent**: Optional user agent (auto-detected if not provided)

    Returns session_id and message. User must verify code within 5 minutes.
    """
    auth_service = AuthService(db)

    # Authenticate user
    user, error_code = await auth_service.authenticate_user(
        username=login_request.username,
        password=login_request.password
    )

    if not user:
        logger.warning(f"2FA login failed for username: {login_request.username}, error: {error_code}")

        if error_code == "user_blocked":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User account is blocked. Please contact support.",
            )
        else:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid username or password",
                headers={"WWW-Authenticate": "Bearer"},
            )

    # Check if user requires 2FA
    if not user.requires_2fa:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="2FA is not enabled for this user. Use /auth/login instead."
        )

    # Check if user has telegram_id
    if not user.telegram_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User does not have Telegram linked. Cannot send 2FA code."
        )

    # Generate 6-digit code
    code = ''.join([str(secrets.randbelow(10)) for _ in range(6)])

    # Get request metadata
    ip_address = login_request.ip_address or (request.client.host if request.client else None)
    user_agent = login_request.user_agent or request.headers.get("user-agent")

    # Create 2FA session
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=5)

    twofa_session = Telegram2FASession(
        web_user_id=user.id,
        telegram_id=user.telegram_id,
        code=code,
        ip_address=ip_address,
        user_agent=user_agent,
        expires_at=expires_at,
        confirmed=False
    )

    db.add(twofa_session)
    await db.commit()
    await db.refresh(twofa_session)

    # Send code to Telegram bot
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                f"{settings.telegram_bot_url}/internal/send-2fa-code",
                json={
                    "telegram_id": user.telegram_id,
                    "code": code,
                    "session_id": twofa_session.id
                },
                headers={"X-Internal-API-Key": settings.internal_api_key}
            )
            response.raise_for_status()
            logger.info(
                f"2FA code sent to Telegram for user {user.username} (ID: {user.id}). "
                f"Session ID: {twofa_session.id}"
            )
    except httpx.HTTPStatusError as e:
        logger.error(
            f"Failed to send 2FA code to Telegram: HTTP {e.response.status_code}. "
            f"User: {user.username}, Session: {twofa_session.id}"
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Failed to send 2FA code. Please try again later."
        )
    except httpx.RequestError as e:
        logger.error(
            f"Failed to connect to Telegram bot service: {e}. "
            f"User: {user.username}, Session: {twofa_session.id}"
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Telegram service unavailable. Please try again later."
        )

    return Login2FAResponse(
        session_id=str(twofa_session.id),
        telegram_id=user.telegram_id,
        expires_in=300,  # 5 minutes
        message="2FA code sent to your Telegram. Please check your messages and verify the code."
    )


@router.post(
    "/verify-2fa",
    response_model=Verify2FAResponse,
    summary="Verify 2FA code and complete login",
    description="Verify 2FA code sent via Telegram and receive access tokens."
)
async def verify_2fa(
    verify_request: Verify2FARequest,
    request: Request,
    db: AsyncSession = Depends(get_db_session)
):
    """
    Verify 2FA code and complete login.

    Step 2 of 2FA login:
    1. Verify session_id exists and not expired
    2. Check 2FA code matches
    3. Create access + refresh tokens
    4. Return tokens

    - **session_id**: Session ID from /auth/login-2fa
    - **code**: 6-digit code from Telegram

    Returns JWT tokens (same as /auth/login).
    """
    # Find 2FA session
    result = await db.execute(
        select(Telegram2FASession).where(Telegram2FASession.id == int(verify_request.session_id))
    )
    twofa_session = result.scalar_one_or_none()

    if not twofa_session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="2FA session not found"
        )

    # Check if already confirmed
    if twofa_session.confirmed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="2FA code already used. Please login again."
        )

    # Check if expired
    now = datetime.now(timezone.utc)
    if twofa_session.expires_at < now:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="2FA code expired. Please login again."
        )

    # Verify code
    if twofa_session.code != verify_request.code:
        logger.warning(
            f"Invalid 2FA code for session {twofa_session.id}. "
            f"Expected: {twofa_session.code}, Got: {verify_request.code}"
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid 2FA code"
        )

    # Mark session as confirmed
    twofa_session.confirmed = True
    twofa_session.confirmed_at = now
    await db.commit()

    # Get user
    user_result = await db.execute(
        select(WebUser).where(WebUser.id == twofa_session.web_user_id)
    )
    user = user_result.scalar_one_or_none()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    # Create tokens
    auth_service = AuthService(db)
    user_agent = request.headers.get("user-agent")
    ip_address = request.client.host if request.client else None

    access_token, refresh_token = await auth_service.create_tokens(
        user=user,
        user_agent=user_agent,
        ip_address=ip_address
    )

    logger.info(f"User {user.username} successfully completed 2FA login (session {twofa_session.id})")

    return Verify2FAResponse(
        success=True,
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        expires_in=settings.access_token_expire_minutes * 60,
        role=user.role.value,
        message="2FA verification successful. You are now logged in."
    )
