"""
Dependencies for Admin Panel.
JWT authentication, admin role verification, and database session management.
"""
import logging
from typing import Optional, AsyncGenerator
from fastapi import Depends, HTTPException, status, Query
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
import httpx
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker

from config import settings
from jwt_handler import JWTHandler

logger = logging.getLogger(__name__)

security = HTTPBearer()

# Create async database engine for direct DB access with optimized pool settings
engine = create_async_engine(
    settings.db_url_async,
    echo=settings.debug,
    pool_size=10,  # Increased from 5 to handle more concurrent admin requests
    max_overflow=20,  # Increased from 10 to allow more overflow connections
    pool_pre_ping=True,  # Verify connections before using
    pool_timeout=60,  # Wait up to 60 seconds for a connection
    pool_recycle=3600,  # Recycle connections after 1 hour
)

# Create session maker
async_session_maker = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False
)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security)
) -> dict:
    """
    Проверяет JWT токен через Web API и возвращает данные пользователя.

    Args:
        credentials: Bearer token из заголовка Authorization

    Returns:
        dict с данными пользователя

    Raises:
        HTTPException: Если токен невалидный или пользователь не найден
    """
    token = credentials.credentials

    try:
        async with httpx.AsyncClient() as client:
            response = await client.get(
                f"{settings.web_api_url}/api/v1/users/profile",
                headers={"Authorization": f"Bearer {token}"},
                timeout=10.0
            )

            if response.status_code == 200:
                user_data = response.json()
                logger.info(f"User authenticated: {user_data.get('username')}")
                return user_data
            elif response.status_code == 401:
                logger.warning("Token expired or invalid")
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid or expired token",
                    headers={"WWW-Authenticate": "Bearer"},
                )
            else:
                logger.error(f"Auth service returned unexpected status: {response.status_code}")
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Authentication service error"
                )

    except httpx.RequestError as e:
        logger.error(f"Auth service network error: {e}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service unavailable"
        )


async def get_current_admin_user(
    current_user: dict = Depends(get_current_user)
) -> dict:
    """
    Проверяет что пользователь имеет роль admin.

    Args:
        current_user: Данные текущего пользователя

    Returns:
        dict с данными admin пользователя

    Raises:
        HTTPException: Если пользователь не admin
    """
    if current_user.get("role") != "admin":
        logger.warning(
            f"Access denied for user {current_user.get('username')}: "
            f"role={current_user.get('role')}"
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required"
        )

    return current_user


async def get_current_user_optional(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(HTTPBearer(auto_error=False))
) -> Optional[dict]:
    """
    Опциональная проверка JWT токена.
    Возвращает данные пользователя если токен есть, None если нет.

    Args:
        credentials: Bearer token из заголовка Authorization (опционально)

    Returns:
        dict с данными пользователя или None
    """
    if not credentials:
        return None

    try:
        token = credentials.credentials

        async with httpx.AsyncClient() as client:
            response = await client.get(
                f"{settings.web_api_url}/api/v1/users/profile",
                headers={"Authorization": f"Bearer {token}"},
                timeout=10.0
            )

            if response.status_code == 200:
                return response.json()
            else:
                return None

    except Exception as e:
        logger.warning(f"Optional auth failed: {e}")
        return None


def verify_token_string(token: str) -> dict:
    """
    Проверяет JWT токен локально (без HTTP запроса).
    Использует тот же secret key, что и Web API.

    Args:
        token: JWT токен строкой

    Returns:
        dict с данными пользователя

    Raises:
        HTTPException: Если токен невалидный
    """
    try:
        user_data = JWTHandler.get_user_data_from_token(token)
        return user_data
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to verify token: {e}")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token validation failed"
        )


def get_current_admin_user_sse(
    token: Optional[str] = Query(None, description="JWT token for SSE (EventSource doesn't support headers)"),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(HTTPBearer(auto_error=False))
) -> dict:
    """
    Проверяет JWT токен для SSE эндпоинтов (синхронная локальная проверка).
    Поддерживает токен в query параметре (?token=...) или в заголовке Authorization.

    EventSource API не поддерживает кастомные заголовки, поэтому токен можно передать в URL.

    Args:
        token: JWT токен из query параметра (приоритет)
        credentials: Bearer token из заголовка Authorization (fallback)

    Returns:
        dict с данными admin пользователя

    Raises:
        HTTPException: Если токен невалидный или пользователь не admin
    """
    user_data = None

    # Приоритет: query параметр > заголовок
    if token:
        user_data = verify_token_string(token)
    elif credentials:
        user_data = verify_token_string(credentials.credentials)
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Provide token in query parameter (?token=...) or Authorization header",
        )

    # Проверка роли admin
    if user_data.get("role") != "admin":
        logger.warning(
            f"SSE access denied for user {user_data.get('username')}: "
            f"role={user_data.get('role')}"
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required"
        )

    return user_data


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """
    Dependency for getting async database session.
    Provides direct database access for admin operations.

    Yields:
        AsyncSession instance
    """
    async with async_session_maker() as session:
        try:
            yield session
        except HTTPException:
            # Don't log HTTPExceptions as database errors - they are expected auth/validation errors
            raise
        except Exception as e:
            logger.error(f"Database session error: {e}")
            await session.rollback()
            raise
        finally:
            await session.close()
