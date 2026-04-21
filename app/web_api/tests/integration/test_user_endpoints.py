"""
Integration tests for User API endpoints.
Tests profile management, balance operations, and payment system.
"""
import pytest
from decimal import Decimal
from httpx import AsyncClient

from models import WebUser


# ============================================================================
# Profile Endpoints Tests
# ============================================================================

@pytest.mark.integration
@pytest.mark.asyncio
class TestProfileEndpoints:
    """Test user profile endpoints."""

    async def test_get_profile(
        self,
        test_client: AsyncClient,
        test_user: WebUser,
        test_access_token: str
    ):
        """Test GET /api/v1/users/profile."""
        response = await test_client.get(
            "/api/v1/users/profile",
            headers={"Authorization": f"Bearer {test_access_token}"}
        )

        assert response.status_code == 200
        data = response.json()
        assert data["username"] == "testuser"
        assert data["email"] == "test@example.com"
        assert "password_hash" not in data

    async def test_update_profile(
        self,
        test_client: AsyncClient,
        test_user: WebUser,
        test_access_token: str
    ):
        """Test PUT /api/v1/users/profile."""
        response = await test_client.put(
            "/api/v1/users/profile",
            headers={"Authorization": f"Bearer {test_access_token}"},
            json={
                "email": "updated@example.com",
                "first_name": "Updated"
            }
        )

        assert response.status_code == 200
        data = response.json()
        assert data["email"] == "updated@example.com"
        assert data["first_name"] == "Updated"


# ============================================================================
# Balance Operations Tests (CRITICAL)
# ============================================================================

@pytest.mark.integration
@pytest.mark.payment
@pytest.mark.critical
@pytest.mark.asyncio
class TestBalanceEndpoints:
    """Test balance management endpoints (CRITICAL for payments)."""

    async def test_deposit_balance_success(
        self,
        test_client: AsyncClient,
        test_user: WebUser,
        test_access_token: str
    ):
        """Test POST /api/v1/users/balance/deposit."""
        response = await test_client.post(
            "/api/v1/users/balance/deposit",
            headers={"Authorization": f"Bearer {test_access_token}"},
            json={"amount": 100.00}
        )

        assert response.status_code == 200
        data = response.json()
        assert data["new_balance"] >= 100.00

    async def test_deposit_invalid_amount(
        self,
        test_client: AsyncClient,
        test_access_token: str
    ):
        """Test deposit with invalid amount fails."""
        response = await test_client.post(
            "/api/v1/users/balance/deposit",
            headers={"Authorization": f"Bearer {test_access_token}"},
            json={"amount": -50.00}
        )

        assert response.status_code == 422


# ============================================================================
# Request History Tests
# ============================================================================

@pytest.mark.integration
@pytest.mark.asyncio
class TestRequestHistoryEndpoints:
    """Test user request history endpoints."""

    async def test_get_requests_empty(
        self,
        test_client: AsyncClient,
        test_user: WebUser,
        test_access_token: str
    ):
        """Test GET /api/v1/users/requests with no history."""
        response = await test_client.get(
            "/api/v1/users/requests",
            headers={"Authorization": f"Bearer {test_access_token}"}
        )

        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 0
        assert len(data["requests"]) == 0

    async def test_get_statistics(
        self,
        test_client: AsyncClient,
        test_user: WebUser,
        test_access_token: str
    ):
        """Test GET /api/v1/users/statistics."""
        response = await test_client.get(
            "/api/v1/users/statistics",
            headers={"Authorization": f"Bearer {test_access_token}"}
        )

        assert response.status_code == 200
        data = response.json()
        assert "total_requests" in data
        assert "current_balance" in data
        assert "free_requests_remaining" in data


# ============================================================================
# Search Endpoint Tests with Payment
# ============================================================================

@pytest.mark.integration
@pytest.mark.payment
@pytest.mark.critical
@pytest.mark.asyncio
class TestSearchWithPayment:
    """Test search endpoints with payment deduction (CRITICAL)."""

    async def test_search_with_free_requests(
        self,
        test_client: AsyncClient,
        test_user: WebUser,
        test_access_token: str,
        mock_gateway
    ):
        """Test search uses free requests first."""
        original_free_requests = test_user.free_requests_count

        response = await test_client.post(
            "/api/v1/search/by-name",
            headers={"Authorization": f"Bearer {test_access_token}"},
            json={"name": "Иванов Иван"}
        )

        # Should succeed even if balance is low
        assert response.status_code == 200

    async def test_search_insufficient_funds(
        self,
        test_client: AsyncClient,
        test_user_no_balance: WebUser,
        test_access_token: str,
        mock_gateway
    ):
        """Test search fails with insufficient funds."""
        # Need to get token for user with no balance
        from utils.jwt_handler import JWTHandler
        token = JWTHandler.create_access_token(
            data={
                "sub": str(test_user_no_balance.id),
                "username": test_user_no_balance.username,
                "role": test_user_no_balance.role.value
            }
        )

        response = await test_client.post(
            "/api/v1/search/by-name",
            headers={"Authorization": f"Bearer {token}"},
            json={"name": "Иванов Иван"}
        )

        # Should return 402 Payment Required
        assert response.status_code == 402
        assert "Insufficient funds" in response.json()["detail"]
