"""
Integration tests for Authentication API endpoints.
Tests complete auth flow: registration, login, token refresh, logout.
"""
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from models import WebUser


# ============================================================================
# Registration Endpoint Tests
# ============================================================================

@pytest.mark.integration
@pytest.mark.auth
@pytest.mark.asyncio
class TestRegistrationEndpoint:
    """Test POST /api/v1/auth/register endpoint."""

    async def test_register_success(self, test_client: AsyncClient):
        """Test successful user registration."""
        response = await test_client.post(
            "/api/v1/auth/register",
            json={
                "username": "newuser",
                "password": "SecurePass123!",
                "email": "new@example.com",
                "first_name": "New",
                "last_name": "User"
            }
        )

        assert response.status_code == 201
        data = response.json()
        assert data["username"] == "newuser"
        assert data["email"] == "new@example.com"
        assert "password" not in data
        assert "password_hash" not in data

    async def test_register_minimal_data(self, test_client: AsyncClient):
        """Test registration with only required fields."""
        response = await test_client.post(
            "/api/v1/auth/register",
            json={
                "username": "minimaluser",
                "password": "password123"
            }
        )

        assert response.status_code == 201
        data = response.json()
        assert data["username"] == "minimaluser"

    async def test_register_duplicate_username(self, test_client: AsyncClient, test_user: WebUser):
        """Test registration with duplicate username fails."""
        response = await test_client.post(
            "/api/v1/auth/register",
            json={
                "username": "testuser",  # Already exists
                "password": "password123"
            }
        )

        assert response.status_code == 400
        assert "already exists" in response.json()["detail"].lower()

    async def test_register_invalid_data(self, test_client: AsyncClient):
        """Test registration with invalid data fails validation."""
        response = await test_client.post(
            "/api/v1/auth/register",
            json={
                "username": "ab",  # Too short
                "password": "123"  # Too short
            }
        )

        assert response.status_code == 422  # Validation error


# ============================================================================
# Login Endpoint Tests
# ============================================================================

@pytest.mark.integration
@pytest.mark.auth
@pytest.mark.asyncio
class TestLoginEndpoint:
    """Test POST /api/v1/auth/login endpoint."""

    async def test_login_success(self, test_client: AsyncClient, test_user: WebUser):
        """Test successful login returns tokens."""
        response = await test_client.post(
            "/api/v1/auth/login",
            json={
                "username": "testuser",
                "password": "testpassword123"
            }
        )

        assert response.status_code == 200
        data = response.json()
        assert "access_token" in data
        assert "refresh_token" in data
        assert data["token_type"] == "bearer"

    async def test_login_invalid_password(self, test_client: AsyncClient, test_user: WebUser):
        """Test login with wrong password fails."""
        response = await test_client.post(
            "/api/v1/auth/login",
            json={
                "username": "testuser",
                "password": "wrongpassword"
            }
        )

        assert response.status_code == 401
        data = response.json()
        assert "detail" in data
        assert "invalid" in data["detail"].lower()

    async def test_login_nonexistent_user(self, test_client: AsyncClient):
        """Test login with non-existent user fails."""
        response = await test_client.post(
            "/api/v1/auth/login",
            json={
                "username": "nonexistent",
                "password": "anypassword"
            }
        )

        assert response.status_code == 401

    async def test_login_blocked_user(self, test_client: AsyncClient, test_user_blocked: WebUser):
        """Test login blocked for blocked user."""
        response = await test_client.post(
            "/api/v1/auth/login",
            json={
                "username": "blockeduser",
                "password": "blockedpass123"
            }
        )

        assert response.status_code == 403


# ============================================================================
# Token Refresh Endpoint Tests
# ============================================================================

@pytest.mark.integration
@pytest.mark.auth
@pytest.mark.asyncio
class TestTokenRefreshEndpoint:
    """Test POST /api/v1/auth/refresh endpoint."""

    async def test_refresh_token_success(
        self,
        test_client: AsyncClient,
        test_user: WebUser,
        test_refresh_token: str
    ):
        """Test successful token refresh."""
        response = await test_client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": test_refresh_token}
        )

        assert response.status_code == 200
        data = response.json()
        assert "access_token" in data
        assert data["token_type"] == "bearer"

    async def test_refresh_token_invalid(self, test_client: AsyncClient):
        """Test refresh with invalid token fails."""
        response = await test_client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": "invalid_token"}
        )

        assert response.status_code == 401


# ============================================================================
# Protected Endpoint Tests
# ============================================================================

@pytest.mark.integration
@pytest.mark.auth
@pytest.mark.asyncio
class TestProtectedEndpoints:
    """Test authentication requirement on protected endpoints."""

    async def test_access_protected_with_token(
        self,
        test_client: AsyncClient,
        test_user: WebUser,
        test_access_token: str
    ):
        """Test accessing protected endpoint with valid token."""
        response = await test_client.get(
            "/api/v1/users/profile",
            headers={"Authorization": f"Bearer {test_access_token}"}
        )

        assert response.status_code == 200
        data = response.json()
        assert data["username"] == "testuser"

    async def test_access_protected_without_token(self, test_client: AsyncClient):
        """Test accessing protected endpoint without token fails."""
        response = await test_client.get("/api/v1/users/profile")

        assert response.status_code == 403

    async def test_access_protected_with_invalid_token(self, test_client: AsyncClient):
        """Test accessing protected endpoint with invalid token fails."""
        response = await test_client.get(
            "/api/v1/users/profile",
            headers={"Authorization": "Bearer invalid_token"}
        )

        assert response.status_code == 401

    async def test_access_protected_with_expired_token(
        self,
        test_client: AsyncClient,
        expired_token: str
    ):
        """Test accessing protected endpoint with expired token fails."""
        response = await test_client.get(
            "/api/v1/users/profile",
            headers={"Authorization": f"Bearer {expired_token}"}
        )

        assert response.status_code == 401
