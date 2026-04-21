"""
Authentication service for user registration, login, and token management.
"""
import logging
import hashlib
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from models import WebUser, RefreshToken
from utils import PasswordHandler, JWTHandler
from config import settings

logger = logging.getLogger(__name__)


class AuthService:
    """Service for authentication operations"""

    def __init__(self, db_session: AsyncSession):
        self.db = db_session

    async def register_user(
        self,
        username: str,
        password: str,
        email: Optional[str] = None,
        first_name: Optional[str] = None,
        last_name: Optional[str] = None
    ) -> Tuple[WebUser, bool]:
        """
        Register a new user.

        Args:
            username: Username
            password: Plain text password
            email: Optional email
            first_name: Optional first name
            last_name: Optional last name

        Returns:
            Tuple of (user, is_new)

        Raises:
            ValueError: If username or email already exists
        """
        # Check if username exists
        stmt = select(WebUser).where(WebUser.username == username)
        result = await self.db.execute(stmt)
        existing_user = result.scalar_one_or_none()

        if existing_user:
            raise ValueError("Username already exists")

        # Check if email exists (if provided)
        if email:
            stmt = select(WebUser).where(WebUser.email == email)
            result = await self.db.execute(stmt)
            existing_email = result.scalar_one_or_none()
            if existing_email:
                raise ValueError("Email already exists")

        # Hash password
        password_hash = PasswordHandler.hash_password(password)

        # Create new user
        new_user = WebUser(
            username=username,
            password_hash=password_hash,
            email=email,
            first_name=first_name,
            last_name=last_name,
            balance=settings.new_user_initial_balance,
            free_requests_count=settings.new_user_free_requests,
            registration_date=datetime.now(timezone.utc)
        )

        self.db.add(new_user)
        await self.db.commit()
        await self.db.refresh(new_user)

        logger.info(f"New user registered: {username} (ID: {new_user.id})")
        return new_user, True

    async def authenticate_user(self, username: str, password: str) -> Tuple[Optional[WebUser], Optional[str]]:
        """
        Authenticate user with username and password.

        Args:
            username: Username
            password: Plain text password

        Returns:
            Tuple of (WebUser if authentication successful, error_code if failed)
            Error codes: "user_not_found", "user_blocked", "invalid_password"
        """
        stmt = select(WebUser).where(WebUser.username == username)
        result = await self.db.execute(stmt)
        user = result.scalar_one_or_none()

        if not user:
            logger.warning(f"Authentication failed: user not found - {username}")
            return None, "user_not_found"

        # Verify password first (before checking blocked/verified status for security)
        if not PasswordHandler.verify_password(password, user.password_hash):
            logger.warning(f"Authentication failed: invalid password - {username}")
            return None, "invalid_password"

        if user.is_blocked:
            logger.warning(f"Authentication failed: user blocked - {username}")
            return None, "user_blocked"

        # Update last login
        user.last_login = datetime.now(timezone.utc)
        await self.db.commit()

        logger.info(f"User authenticated successfully: {username}")
        return user, None

    async def create_tokens(
        self,
        user: WebUser,
        user_agent: Optional[str] = None,
        ip_address: Optional[str] = None
    ) -> Tuple[str, str]:
        """
        Create access and refresh tokens for user.

        Args:
            user: WebUser instance
            user_agent: Optional user agent string
            ip_address: Optional IP address

        Returns:
            Tuple of (access_token, refresh_token)
        """
        # Create access token
        access_token = JWTHandler.create_access_token(
            data={"sub": str(user.id), "username": user.username, "role": user.role.value}
        )

        # Create refresh token
        refresh_token = JWTHandler.create_refresh_token(
            data={"sub": str(user.id), "username": user.username}
        )

        # Store refresh token in database
        token_hash = hashlib.sha256(refresh_token.encode()).hexdigest()
        expires_at = datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_expire_days)

        refresh_token_record = RefreshToken(
            user_id=user.id,
            token_hash=token_hash,
            expires_at=expires_at,
            user_agent=user_agent,
            ip_address=ip_address
        )

        self.db.add(refresh_token_record)
        await self.db.commit()

        logger.info(f"Tokens created for user: {user.username}")
        return access_token, refresh_token

    async def refresh_access_token(self, refresh_token: str) -> Optional[str]:
        """
        Create new access token using refresh token.

        Args:
            refresh_token: Refresh token string

        Returns:
            New access token if successful, None otherwise
        """
        try:
            # Decode refresh token
            payload = JWTHandler.decode_token(refresh_token)
            JWTHandler.verify_token_type(payload, "refresh")

            user_id_str = payload.get("sub")
            if not user_id_str:
                logger.warning("Missing 'sub' in refresh token payload")
                return None
            user_id = int(user_id_str)
            username = payload.get("username")

            # Check if refresh token exists and is valid
            token_hash = hashlib.sha256(refresh_token.encode()).hexdigest()

            stmt = select(RefreshToken).where(
                RefreshToken.token_hash == token_hash,
                RefreshToken.user_id == user_id,
                RefreshToken.is_revoked.is_(False),
                RefreshToken.expires_at > datetime.now(timezone.utc)
            )
            result = await self.db.execute(stmt)
            token_record = result.scalar_one_or_none()

            if not token_record:
                logger.warning(f"Refresh token not found or expired for user: {username}")
                return None

            # Get user
            stmt = select(WebUser).where(WebUser.id == user_id)
            result = await self.db.execute(stmt)
            user = result.scalar_one_or_none()

            if not user or user.is_blocked:
                logger.warning(f"User not found or blocked during token refresh: {username}")
                return None

            # Create new access token
            access_token = JWTHandler.create_access_token(
                data={"sub": str(user.id), "username": user.username, "role": user.role.value}
            )

            logger.info(f"Access token refreshed for user: {username}")
            return access_token

        except Exception as e:
            logger.error(f"Error refreshing token: {e}")
            return None

    async def revoke_refresh_token(self, refresh_token: str) -> bool:
        """
        Revoke a refresh token (logout).

        Args:
            refresh_token: Refresh token to revoke

        Returns:
            True if successful, False otherwise
        """
        try:
            token_hash = hashlib.sha256(refresh_token.encode()).hexdigest()

            stmt = select(RefreshToken).where(RefreshToken.token_hash == token_hash)
            result = await self.db.execute(stmt)
            token_record = result.scalar_one_or_none()

            if token_record:
                token_record.is_revoked = True
                await self.db.commit()
                logger.info(f"Refresh token revoked for user: {token_record.user_id}")
                return True

            return False

        except Exception as e:
            logger.error(f"Error revoking token: {e}")
            return False

    async def get_user_by_id(self, user_id: int) -> Optional[WebUser]:
        """
        Get user by ID.

        Args:
            user_id: User ID

        Returns:
            WebUser if found, None otherwise
        """
        stmt = select(WebUser).where(WebUser.id == user_id)
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    async def create_user_by_admin(
        self,
        username: str,
        email: str,
        first_name: Optional[str] = None,
        last_name: Optional[str] = None,
        role: str = "user",
        temporary_password: Optional[str] = None
    ) -> Tuple[WebUser, str]:
        """
        Create a new user by admin with a temporary password.

        Args:
            username: Username
            email: Email address
            first_name: Optional first name
            last_name: Optional last name
            role: User role (user, moderator, admin)
            temporary_password: Optional temporary password (will be generated if not provided)

        Returns:
            Tuple of (user, temporary_password)

        Raises:
            ValueError: If username or email already exists
        """
        from models import UserRole

        # Check if username exists
        stmt = select(WebUser).where(WebUser.username == username)
        result = await self.db.execute(stmt)
        existing_user = result.scalar_one_or_none()

        if existing_user:
            raise ValueError("Username already exists")

        # Check if email exists
        stmt = select(WebUser).where(WebUser.email == email)
        result = await self.db.execute(stmt)
        existing_email = result.scalar_one_or_none()
        if existing_email:
            raise ValueError("Email already exists")

        # Generate temporary password if not provided
        if not temporary_password:
            temporary_password = PasswordHandler.generate_temporary_password()

        # Hash password
        password_hash = PasswordHandler.hash_password(temporary_password)

        # Validate and convert role
        try:
            user_role = UserRole[role]
        except KeyError:
            raise ValueError(f"Invalid role: {role}")

        # Create new user
        new_user = WebUser(
            username=username,
            password_hash=password_hash,
            email=email,
            first_name=first_name,
            last_name=last_name,
            role=user_role,
            balance=settings.new_user_initial_balance,
            free_requests_count=settings.new_user_free_requests,
            registration_date=datetime.now(timezone.utc)
        )

        self.db.add(new_user)
        await self.db.commit()
        await self.db.refresh(new_user)

        logger.info(f"Admin created new user: {username} (ID: {new_user.id}, Role: {role})")
        return new_user, temporary_password
