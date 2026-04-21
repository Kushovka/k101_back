"""
Dependency injection functions for FastAPI.
Provides database sessions, authentication, and service instances.
"""
import logging
from typing import AsyncGenerator, Optional
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from config import settings
from utils import JWTHandler
from models import WebUser, UserRole
from services import AuthService

logger = logging.getLogger(__name__)

# Create async engine with optimized pool settings
engine = create_async_engine(
    settings.db_url_async,
    echo=settings.debug,
    pool_size=20,  # Increased from 10 to handle more concurrent connections
    max_overflow=30,  # Increased from 20 to allow more overflow connections
    pool_pre_ping=True,  # Verify connections before using
    pool_timeout=60,  # Wait up to 60 seconds for a connection
    pool_recycle=3600,  # Recycle connections after 1 hour to avoid stale connections
)

# Create session maker
async_session_maker = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False
)

# Security scheme
security = HTTPBearer()


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """
    Dependency for getting async database session.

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


async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: AsyncSession = Depends(get_db_session)
) -> WebUser:
    """
    Dependency for getting current authenticated user from JWT token.

    Args:
        credentials: HTTP Bearer token credentials
        db: Database session

    Returns:
        WebUser instance

    Raises:
        HTTPException: If token is invalid or user not found
    """
    token = credentials.credentials

    try:
        # Decode token
        payload = JWTHandler.decode_token(token)
        JWTHandler.verify_token_type(payload, "access")
        user_id_str = payload.get("sub")
        if not user_id_str:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token payload",
                headers={"WWW-Authenticate": "Bearer"},
            )
        user_id = int(user_id_str)

        # Get user from database
        auth_service = AuthService(db)
        user = await auth_service.get_user_by_id(user_id)

        if not user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found",
                headers={"WWW-Authenticate": "Bearer"},
            )

        if user.is_blocked:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User is blocked"
            )

        return user

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting current user: {e}")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )


async def get_current_active_user(
    current_user: WebUser = Depends(get_current_user)
) -> WebUser:
    """
    Dependency for getting current active (non-blocked) user.

    Args:
        current_user: Current user from get_current_user

    Returns:
        WebUser instance

    Raises:
        HTTPException: If user is blocked
    """
    if current_user.is_blocked:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is blocked"
        )
    return current_user


async def get_current_admin_user(
    current_user: WebUser = Depends(get_current_active_user)
) -> WebUser:
    """
    Dependency for getting current admin user.

    Args:
        current_user: Current active user

    Returns:
        WebUser instance if user is admin

    Raises:
        HTTPException: If user is not an admin
    """
    if current_user.role not in [UserRole.admin, UserRole.moderator]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not enough permissions. Admin access required."
        )
    return current_user


# Optional dependency for getting user ID from token without requiring valid user
async def get_optional_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security)
) -> Optional[int]:
    """
    Dependency for optionally getting user ID from token.
    Does not raise exception if token is invalid.

    Args:
        credentials: Optional HTTP Bearer token credentials

    Returns:
        User ID if token is valid, None otherwise
    """
    if not credentials:
        return None

    try:
        token = credentials.credentials
        payload = JWTHandler.decode_token(token)
        user_id_str = payload.get("sub")
        if not user_id_str:
            return None
        try:
            return int(user_id_str)
        except (ValueError, TypeError):
            logger.warning(f"Invalid user_id format in token: {user_id_str}")
            return None
    except Exception as e:
        logger.debug(f"Error decoding optional token: {e}")
        return None


async def verify_internal_api_key(
    x_internal_api_key: str = Depends(lambda request: request.headers.get("X-Internal-API-Key"))
) -> None:
    """
    Dependency for verifying Internal API Key.

    Used to protect internal endpoints that should only be called
    from Telegram Bot or other internal services.

    Args:
        x_internal_api_key: API key from X-Internal-API-Key header

    Raises:
        HTTPException: If API key is missing or invalid
    """
    if not x_internal_api_key:
        logger.warning("Internal API call without X-Internal-API-Key header")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-Internal-API-Key header"
        )

    if x_internal_api_key != settings.internal_api_key:
        logger.warning(f"Invalid Internal API Key attempt: {x_internal_api_key[:8]}...")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid Internal API Key"
        )

    # Success - do nothing, just verify
