"""
Unit tests for AuthService.
Tests user registration, authentication, token management, and logout.
"""
import pytest
import hashlib
from datetime import datetime, timedelta
from sqlalchemy.ext.asyncio import AsyncSession

from services.auth_service import AuthService
from models import WebUser, UserRole, RefreshToken
from utils.password import PasswordHandler
from config import settings


# ============================================================================
# Registration Tests
# ============================================================================

@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
class TestUserRegistration:
    """Test user registration functionality."""

    async def test_register_new_user_success(self, test_db_session: AsyncSession):
        """Test successful user registration with all fields."""
        auth_service = AuthService(test_db_session)

        user, is_new = await auth_service.register_user(
            username="newuser",
            password="SecurePass123!",
            email="new@example.com",
            first_name="New",
            last_name="User"
        )

        assert is_new is True
        assert user.username == "newuser"
        assert user.email == "new@example.com"
        assert user.first_name == "New"
        assert user.last_name == "User"
        assert user.role == UserRole.user
        assert user.balance == settings.new_user_initial_balance
        assert user.free_requests_count == settings.new_user_free_requests
        assert user.is_blocked is False
        assert PasswordHandler.verify_password("SecurePass123!", user.password_hash)

    async def test_register_minimal_user(self, test_db_session: AsyncSession):
        """Test registration with only required fields (username, password)."""
        auth_service = AuthService(test_db_session)

        user, is_new = await auth_service.register_user(
            username="minimaluser",
            password="password123"
        )

        assert is_new is True
        assert user.username == "minimaluser"
        assert user.email is None
        assert user.first_name is None
        assert user.last_name is None

    async def test_register_duplicate_username(self, test_db_session: AsyncSession, test_user: WebUser):
        """Test registration with duplicate username raises ValueError."""
        auth_service = AuthService(test_db_session)

        with pytest.raises(ValueError, match="Username already exists"):
            await auth_service.register_user(
                username=test_user.username,
                password="somepassword"
            )

    async def test_register_duplicate_email(self, test_db_session: AsyncSession, test_user: WebUser):
        """Test registration with duplicate email raises ValueError."""
        auth_service = AuthService(test_db_session)

        with pytest.raises(ValueError, match="Email already exists"):
            await auth_service.register_user(
                username="uniqueusername",
                password="password123",
                email=test_user.email
            )

    async def test_register_password_hashing(self, test_db_session: AsyncSession):
        """Test that password is properly hashed during registration."""
        auth_service = AuthService(test_db_session)

        plain_password = "MySecretPassword123"
        user, _ = await auth_service.register_user(
            username="hashtest",
            password=plain_password
        )

        # Password hash should not equal plain password
        assert user.password_hash != plain_password
        # But should verify correctly
        assert PasswordHandler.verify_password(plain_password, user.password_hash)


# ============================================================================
# Authentication Tests
# ============================================================================

@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
class TestUserAuthentication:
    """Test user authentication functionality."""

    async def test_authenticate_valid_credentials(self, test_db_session: AsyncSession, test_user: WebUser):
        """Test successful authentication with valid credentials."""
        auth_service = AuthService(test_db_session)

        authenticated_user, error = await auth_service.authenticate_user(
            username="testuser",
            password="testpassword123"
        )

        assert authenticated_user is not None
        assert error is None
        assert authenticated_user.id == test_user.id
        assert authenticated_user.username == test_user.username
        assert authenticated_user.last_login is not None

    async def test_authenticate_invalid_password(self, test_db_session: AsyncSession, test_user: WebUser):
        """Test authentication fails with wrong password."""
        auth_service = AuthService(test_db_session)

        user, error = await auth_service.authenticate_user(
            username="testuser",
            password="wrongpassword"
        )

        assert user is None
        assert error == "invalid_password"

    async def test_authenticate_nonexistent_user(self, test_db_session: AsyncSession):
        """Test authentication fails for non-existent user."""
        auth_service = AuthService(test_db_session)

        user, error = await auth_service.authenticate_user(
            username="nonexistent",
            password="anypassword"
        )

        assert user is None
        assert error == "user_not_found"

    async def test_authenticate_blocked_user(self, test_db_session: AsyncSession, test_user_blocked: WebUser):
        """Test authentication fails for blocked user."""
        auth_service = AuthService(test_db_session)

        user, error = await auth_service.authenticate_user(
            username="blockeduser",
            password="blockedpass123"
        )

        assert user is None
        assert error == "user_blocked"

    async def test_authenticate_updates_last_login(self, test_db_session: AsyncSession, test_user: WebUser):
        """Test that successful authentication updates last_login timestamp."""
        auth_service = AuthService(test_db_session)

        original_last_login = test_user.last_login

        authenticated_user, error = await auth_service.authenticate_user(
            username="testuser",
            password="testpassword123"
        )

        assert error is None
        assert authenticated_user.last_login != original_last_login
        assert authenticated_user.last_login is not None


# ============================================================================
# Token Creation Tests
# ============================================================================

@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
class TestTokenCreation:
    """Test access and refresh token creation."""

    async def test_create_tokens_success(self, test_db_session: AsyncSession, test_user: WebUser):
        """Test successful token creation."""
        auth_service = AuthService(test_db_session)

        access_token, refresh_token = await auth_service.create_tokens(
            user=test_user,
            user_agent="pytest",
            ip_address="127.0.0.1"
        )

        assert access_token is not None
        assert refresh_token is not None
        assert isinstance(access_token, str)
        assert isinstance(refresh_token, str)

    async def test_create_tokens_stores_refresh_token(self, test_db_session: AsyncSession, test_user: WebUser):
        """Test that refresh token is stored in database."""
        auth_service = AuthService(test_db_session)

        from sqlalchemy import select

        access_token, refresh_token = await auth_service.create_tokens(
            user=test_user,
            user_agent="pytest-agent",
            ip_address="192.168.1.1"
        )

        # Check database for refresh token
        token_hash = hashlib.sha256(refresh_token.encode()).hexdigest()
        stmt = select(RefreshToken).where(RefreshToken.token_hash == token_hash)
        result = await test_db_session.execute(stmt)
        stored_token = result.scalar_one_or_none()

        assert stored_token is not None
        assert stored_token.user_id == test_user.id
        assert stored_token.user_agent == "pytest-agent"
        assert stored_token.ip_address == "192.168.1.1"
        assert stored_token.is_revoked is False

    async def test_create_tokens_expiration(self, test_db_session: AsyncSession, test_user: WebUser):
        """Test that tokens have correct expiration times."""
        auth_service = AuthService(test_db_session)

        access_token, refresh_token = await auth_service.create_tokens(user=test_user)

        from utils.jwt_handler import JWTHandler

        # Decode access token
        access_payload = JWTHandler.decode_token(access_token)
        assert "exp" in access_payload
        assert "sub" in access_payload
        assert access_payload["sub"] == str(test_user.id)

        # Decode refresh token
        refresh_payload = JWTHandler.decode_token(refresh_token)
        assert "exp" in refresh_payload
        assert refresh_payload["type"] == "refresh"


# ============================================================================
# Token Refresh Tests
# ============================================================================

@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
class TestTokenRefresh:
    """Test refresh token functionality."""

    async def test_refresh_access_token_success(
        self,
        test_db_session: AsyncSession,
        test_user: WebUser,
        test_refresh_token: str
    ):
        """Test successful access token refresh."""
        auth_service = AuthService(test_db_session)

        new_access_token = await auth_service.refresh_access_token(test_refresh_token)

        assert new_access_token is not None
        assert isinstance(new_access_token, str)

        # Verify new access token
        from utils.jwt_handler import JWTHandler
        payload = JWTHandler.decode_token(new_access_token)
        assert payload["sub"] == str(test_user.id)
        assert payload["username"] == test_user.username

    async def test_refresh_with_invalid_token(self, test_db_session: AsyncSession):
        """Test refresh fails with invalid token."""
        auth_service = AuthService(test_db_session)

        result = await auth_service.refresh_access_token("invalid_token")

        assert result is None

    async def test_refresh_with_revoked_token(
        self,
        test_db_session: AsyncSession,
        test_user: WebUser,
        test_refresh_token: str
    ):
        """Test refresh fails with revoked token."""
        auth_service = AuthService(test_db_session)

        # Revoke the token
        await auth_service.revoke_refresh_token(test_refresh_token)

        # Try to refresh
        result = await auth_service.refresh_access_token(test_refresh_token)

        assert result is None

    async def test_refresh_with_blocked_user(
        self,
        test_db_session: AsyncSession,
        test_user: WebUser,
        test_refresh_token: str
    ):
        """Test refresh fails if user is blocked."""
        auth_service = AuthService(test_db_session)

        # Block the user
        test_user.is_blocked = True
        await test_db_session.commit()

        # Try to refresh
        result = await auth_service.refresh_access_token(test_refresh_token)

        assert result is None


# ============================================================================
# Token Revocation Tests
# ============================================================================

@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
class TestTokenRevocation:
    """Test token revocation (logout) functionality."""

    async def test_revoke_refresh_token_success(
        self,
        test_db_session: AsyncSession,
        test_user: WebUser,
        test_refresh_token: str
    ):
        """Test successful token revocation."""
        auth_service = AuthService(test_db_session)

        result = await auth_service.revoke_refresh_token(test_refresh_token)

        assert result is True

        # Verify token is marked as revoked
        from sqlalchemy import select
        token_hash = hashlib.sha256(test_refresh_token.encode()).hexdigest()
        stmt = select(RefreshToken).where(RefreshToken.token_hash == token_hash)
        db_result = await test_db_session.execute(stmt)
        token_record = db_result.scalar_one_or_none()

        assert token_record is not None
        assert token_record.is_revoked is True

    async def test_revoke_nonexistent_token(self, test_db_session: AsyncSession):
        """Test revoking non-existent token returns False."""
        auth_service = AuthService(test_db_session)

        result = await auth_service.revoke_refresh_token("nonexistent_token")

        assert result is False


# ============================================================================
# Get User By ID Tests
# ============================================================================

@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
class TestGetUserById:
    """Test get_user_by_id functionality."""

    async def test_get_existing_user(self, test_db_session: AsyncSession, test_user: WebUser):
        """Test retrieving existing user by ID."""
        auth_service = AuthService(test_db_session)

        user = await auth_service.get_user_by_id(test_user.id)

        assert user is not None
        assert user.id == test_user.id
        assert user.username == test_user.username

    async def test_get_nonexistent_user(self, test_db_session: AsyncSession):
        """Test retrieving non-existent user returns None."""
        auth_service = AuthService(test_db_session)

        user = await auth_service.get_user_by_id(99999)

        assert user is None
