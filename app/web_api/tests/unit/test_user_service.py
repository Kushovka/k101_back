"""
Unit tests for UserService.
Tests user management, balance operations, and payment logic (CRITICAL).
"""
import pytest
from decimal import Decimal
from datetime import datetime, timedelta, timezone
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import HTTPException

from services.user_service import UserService
from models import WebUser, WebUserRequest, UserRole
from config import settings


# ============================================================================
# Profile Management Tests
# ============================================================================

@pytest.mark.unit
@pytest.mark.asyncio
class TestUserProfile:
    """Test user profile operations."""

    async def test_get_user_profile_success(self, test_db_session: AsyncSession, test_user: WebUser):
        """Test retrieving existing user profile."""
        user_service = UserService(test_db_session)

        user = await user_service.get_user_profile(test_user.id)

        assert user is not None
        assert user.id == test_user.id
        assert user.username == test_user.username

    async def test_get_nonexistent_user_profile(self, test_db_session: AsyncSession):
        """Test retrieving non-existent user returns None."""
        user_service = UserService(test_db_session)

        user = await user_service.get_user_profile(99999)

        assert user is None

    async def test_update_profile_success(self, test_db_session: AsyncSession, test_user: WebUser):
        """Test successful profile update."""
        user_service = UserService(test_db_session)

        updated_user = await user_service.update_profile(
            user_id=test_user.id,
            email="updated@example.com",
            first_name="Updated",
            last_name="Name"
        )

        assert updated_user.email == "updated@example.com"
        assert updated_user.first_name == "Updated"
        assert updated_user.last_name == "Name"

    async def test_update_profile_partial(self, test_db_session: AsyncSession, test_user: WebUser):
        """Test partial profile update (only some fields)."""
        user_service = UserService(test_db_session)

        original_email = test_user.email

        updated_user = await user_service.update_profile(
            user_id=test_user.id,
            first_name="OnlyFirstName"
        )

        assert updated_user.first_name == "OnlyFirstName"
        assert updated_user.email == original_email  # Unchanged

    async def test_update_profile_duplicate_email(
        self,
        test_db_session: AsyncSession,
        test_user: WebUser,
        test_admin: WebUser
    ):
        """Test updating to duplicate email raises ValueError."""
        user_service = UserService(test_db_session)

        with pytest.raises(ValueError, match="Email already exists"):
            await user_service.update_profile(
                user_id=test_user.id,
                email=test_admin.email  # Admin's email
            )

    async def test_update_nonexistent_user(self, test_db_session: AsyncSession):
        """Test updating non-existent user returns None."""
        user_service = UserService(test_db_session)

        result = await user_service.update_profile(
            user_id=99999,
            first_name="Test"
        )

        assert result is None


# ============================================================================
# Balance Operations Tests (CRITICAL)
# ============================================================================

@pytest.mark.unit
@pytest.mark.payment
@pytest.mark.critical
@pytest.mark.asyncio
class TestBalanceOperations:
    """Test balance deposit and management (CRITICAL for payments)."""

    async def test_deposit_balance_success(self, test_db_session: AsyncSession, test_user: WebUser):
        """Test successful balance deposit."""
        user_service = UserService(test_db_session)

        original_balance = test_user.balance

        new_balance = await user_service.deposit_balance(
            user_id=test_user.id,
            amount=Decimal("50.00")
        )

        assert new_balance == original_balance + Decimal("50.00")

    async def test_deposit_balance_precision(self, test_db_session: AsyncSession, test_user: WebUser):
        """Test balance deposit maintains decimal precision."""
        user_service = UserService(test_db_session)

        new_balance = await user_service.deposit_balance(
            user_id=test_user.id,
            amount=Decimal("123.456")  # More than 2 decimal places
        )

        # Should maintain precision
        assert isinstance(new_balance, Decimal)

    async def test_deposit_negative_amount(self, test_db_session: AsyncSession, test_user: WebUser):
        """Test depositing negative amount raises ValueError."""
        user_service = UserService(test_db_session)

        with pytest.raises(ValueError, match="Amount must be positive"):
            await user_service.deposit_balance(
                user_id=test_user.id,
                amount=Decimal("-10.00")
            )

    async def test_deposit_zero_amount(self, test_db_session: AsyncSession, test_user: WebUser):
        """Test depositing zero amount raises ValueError."""
        user_service = UserService(test_db_session)

        with pytest.raises(ValueError, match="Amount must be positive"):
            await user_service.deposit_balance(
                user_id=test_user.id,
                amount=Decimal("0.00")
            )

    async def test_deposit_nonexistent_user(self, test_db_session: AsyncSession):
        """Test depositing to non-existent user returns None."""
        user_service = UserService(test_db_session)

        result = await user_service.deposit_balance(
            user_id=99999,
            amount=Decimal("50.00")
        )

        assert result is None


# ============================================================================
# Payment Logic Tests (MOST CRITICAL)
# ============================================================================

@pytest.mark.unit
@pytest.mark.payment
@pytest.mark.critical
@pytest.mark.asyncio
class TestPaymentLogic:
    """
    Test check_and_deduct_balance - THE MOST CRITICAL function.
    This function handles free request consumption and balance deduction.
    """

    async def test_deduct_from_free_requests_first(self, test_db_session: AsyncSession, test_user: WebUser):
        """Test that free requests are used before balance (PRIORITY)."""
        user_service = UserService(test_db_session)

        # User has 5 free requests and 100.00 balance
        original_free_requests = test_user.free_requests_count
        original_balance = test_user.balance

        success, error, _ = await user_service.check_and_deduct_balance(
            user_id=test_user.id,
            cost=Decimal("15.00"),
            request_type="search_name",
            search_query="test"
        )

        assert success is True
        assert error is None

        # Verify free request was used, balance unchanged
        await test_db_session.refresh(test_user)
        assert test_user.free_requests_count == original_free_requests - 1
        assert test_user.balance == original_balance

    async def test_deduct_from_balance_when_no_free_requests(
        self,
        test_db_session: AsyncSession,
        test_user_no_balance: WebUser
    ):
        """Test balance deduction when free requests exhausted."""
        user_service = UserService(test_db_session)

        # Give user some balance first
        test_user_no_balance.balance = Decimal("100.00")
        await test_db_session.commit()

        success, error, _ = await user_service.check_and_deduct_balance(
            user_id=test_user_no_balance.id,
            cost=Decimal("15.00"),
            request_type="search_name",
            search_query="test"
        )

        assert success is True
        assert error is None

        # Balance should be deducted
        await test_db_session.refresh(test_user_no_balance)
        assert test_user_no_balance.balance == Decimal("85.00")
        assert test_user_no_balance.free_requests_count == 0  # Still 0

    async def test_insufficient_funds_raises_402(
        self,
        test_db_session: AsyncSession,
        test_user_no_balance: WebUser
    ):
        """Test insufficient funds returns error."""
        user_service = UserService(test_db_session)

        # User has no balance and no free requests
        success, error, _ = await user_service.check_and_deduct_balance(
            user_id=test_user_no_balance.id,
            cost=Decimal("15.00"),
            request_type="search_name",
            search_query="test"
        )

        assert success is False
        assert error is not None
        assert "Insufficient funds" in error

    async def test_blocked_user_raises_403(
        self,
        test_db_session: AsyncSession,
        test_user_blocked: WebUser
    ):
        """Test blocked user returns error."""
        user_service = UserService(test_db_session)

        success, error, _ = await user_service.check_and_deduct_balance(
            user_id=test_user_blocked.id,
            cost=Decimal("15.00"),
            request_type="search_name",
            search_query="test"
        )

        assert success is False
        assert error is not None
        assert "blocked" in error.lower()

    async def test_request_logging(self, test_db_session: AsyncSession, test_user: WebUser):
        """Test that all requests are logged to database."""
        user_service = UserService(test_db_session)

        from sqlalchemy import select

        success, error, _ = await user_service.check_and_deduct_balance(
            user_id=test_user.id,
            cost=Decimal("15.00"),
            request_type="search_name",
            search_query="Иванов Иван"
        )

        assert success is True

        # Check request was logged
        stmt = select(WebUserRequest).where(WebUserRequest.user_id == test_user.id)
        result = await test_db_session.execute(stmt)
        requests = result.scalars().all()

        assert len(requests) == 1
        assert requests[0].request_type == "search_name"
        assert requests[0].search_query == "Иванов Иван"

    async def test_free_search_by_id(self, test_db_session: AsyncSession, test_user_no_balance: WebUser):
        """Test that search by ID is free (cost=0)."""
        user_service = UserService(test_db_session)

        # User has no balance and no free requests
        success, error, _ = await user_service.check_and_deduct_balance(
            user_id=test_user_no_balance.id,
            cost=Decimal("0.00"),  # Free
            request_type="search_id",
            search_query="some_id"
        )

        # Should succeed without balance
        assert success is True
        assert error is None

    async def test_decimal_precision_in_deduction(self, test_db_session: AsyncSession):
        """Test decimal precision is maintained in balance calculations."""
        user_service = UserService(test_db_session)

        # Create user with specific balance
        from models import WebUser, UserRole
        from utils.password import PasswordHandler

        user = WebUser(
            username="precisionuser",
            password_hash=PasswordHandler.hash_password("test"),
            balance=Decimal("15.01"),  # Specific amount
            free_requests_count=0,
            role=UserRole.user
        )
        test_db_session.add(user)
        await test_db_session.commit()
        await test_db_session.refresh(user)

        # Deduct exactly 15.00
        success, error, _ = await user_service.check_and_deduct_balance(
            user_id=user.id,
            cost=Decimal("15.00"),
            request_type="search_name",
            search_query="test"
        )

        assert success is True

        # Should have exactly 0.01 left
        await test_db_session.refresh(user)
        assert user.balance == Decimal("0.01")


# ============================================================================
# Request History Tests
# ============================================================================

@pytest.mark.unit
@pytest.mark.asyncio
class TestRequestHistory:
    """Test user request history retrieval."""

    async def test_get_user_requests_empty(self, test_db_session: AsyncSession, test_user: WebUser):
        """Test getting requests for user with no history."""
        user_service = UserService(test_db_session)

        total, requests, pages = await user_service.get_user_requests(
            user_id=test_user.id,
            page=1,
            page_size=10
        )

        assert len(requests) == 0
        assert total == 0
        assert pages == 0

    async def test_get_user_requests_pagination(self, test_db_session: AsyncSession, test_user: WebUser):
        """Test pagination of user requests."""
        user_service = UserService(test_db_session)

        # Create multiple requests
        for i in range(15):
            request = WebUserRequest(
                user_id=test_user.id,
                request_type="search_name",
                search_query=f"test query {i}",
                request_cost=Decimal("15.00"),
                status="success",
                results_count=i,
                request_date=datetime.now(timezone.utc)
            )
            test_db_session.add(request)
        await test_db_session.commit()

        # Get first page
        total, requests_page1, pages = await user_service.get_user_requests(
            user_id=test_user.id,
            page=1,
            page_size=10
        )

        assert len(requests_page1) == 10
        assert total == 15

        # Get second page
        total2, requests_page2, _ = await user_service.get_user_requests(
            user_id=test_user.id,
            page=2,
            page_size=10
        )

        assert len(requests_page2) == 5

    async def test_get_user_requests_ordering(self, test_db_session: AsyncSession, test_user: WebUser):
        """Test requests are ordered by date DESC (newest first)."""
        user_service = UserService(test_db_session)
        from datetime import timedelta

        # Create requests with different dates
        old_request = WebUserRequest(
            user_id=test_user.id,
            request_type="search_name",
            search_query="old",
            request_cost=Decimal("15.00"),
            status="success",
            request_date=datetime.now(timezone.utc) - timedelta(days=5)
        )
        new_request = WebUserRequest(
            user_id=test_user.id,
            request_type="search_phone",
            search_query="new",
            request_cost=Decimal("10.00"),
            status="success",
            request_date=datetime.now(timezone.utc)
        )
        test_db_session.add_all([old_request, new_request])
        await test_db_session.commit()

        total, requests, _ = await user_service.get_user_requests(
            user_id=test_user.id,
            page=1,
            page_size=10
        )

        # Newest should be first
        assert requests[0].search_query == "new"
        assert requests[1].search_query == "old"


# ============================================================================
# Statistics Tests
# ============================================================================

@pytest.mark.unit
@pytest.mark.asyncio
class TestUserStatistics:
    """Test user statistics calculation."""

    async def test_get_statistics_no_requests(self, test_db_session: AsyncSession, test_user: WebUser):
        """Test statistics for user with no requests."""
        user_service = UserService(test_db_session)

        stats = await user_service.get_user_statistics(test_user.id)

        assert stats["total_requests"] == 0
        assert stats["total_spent"] == Decimal("0.00")
        assert stats["current_balance"] == test_user.balance
        assert stats["free_requests_remaining"] == test_user.free_requests_count

    async def test_get_statistics_with_requests(self, test_db_session: AsyncSession, test_user: WebUser):
        """Test statistics calculation with multiple requests."""
        user_service = UserService(test_db_session)

        # Create some requests
        requests = [
            WebUserRequest(
                user_id=test_user.id,
                request_type="search_name",
                search_query="test1",
                request_cost=Decimal("15.00"),
                status="success",
                request_date=datetime.now(timezone.utc)
            ),
            WebUserRequest(
                user_id=test_user.id,
                request_type="search_phone",
                search_query="test2",
                request_cost=Decimal("10.00"),
                status="success",
                request_date=datetime.now(timezone.utc)
            ),
            WebUserRequest(
                user_id=test_user.id,
                request_type="search_id",
                search_query="test3",
                request_cost=Decimal("0.00"),  # Free
                status="success",
                request_date=datetime.now(timezone.utc)
            )
        ]
        test_db_session.add_all(requests)
        await test_db_session.commit()

        stats = await user_service.get_user_statistics(test_user.id)

        assert stats["total_requests"] == 3
        assert stats["total_spent"] == Decimal("25.00")  # 15 + 10 + 0
