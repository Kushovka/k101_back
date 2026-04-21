"""
Tests for admin panel user features:
- last_login field in user list and user detail
- GET /admin/users/{user_id}/requests endpoint
"""
import pytest
from datetime import datetime, timezone
from decimal import Decimal
from httpx import AsyncClient

from models import WebUser, WebUserRequest
from schemas import AdminUserListItem, AdminUserRequestItem, AdminUserRequestsResponse


# ============================================================================
# Schema Unit Tests (no DB required)
# ============================================================================

@pytest.mark.unit
class TestAdminUserListItemSchema:
    """AdminUserListItem must include last_login."""

    def test_last_login_field_is_present(self):
        item = AdminUserListItem(
            id=1,
            username="ivan",
            is_blocked=False,
            role="user",
            registration_date=datetime(2025, 1, 1, tzinfo=timezone.utc),
            last_login=datetime(2026, 4, 10, tzinfo=timezone.utc),
        )
        assert item.last_login == datetime(2026, 4, 10, tzinfo=timezone.utc)

    def test_last_login_defaults_to_none(self):
        item = AdminUserListItem(
            id=1,
            username="ivan",
            is_blocked=False,
            role="user",
            registration_date=datetime(2025, 1, 1, tzinfo=timezone.utc),
        )
        assert item.last_login is None


@pytest.mark.unit
class TestAdminUserRequestItemSchema:
    """AdminUserRequestItem: model_validate from ORM-like object."""

    def test_model_validate_from_orm(self):
        """model_validate must work because from_attributes=True is configured."""

        class FakeORM:
            id = 42
            request_type = "search_name"
            request_cost = Decimal("15.00")
            status = "success"
            search_query = "Иванов Иван"
            results_count = 3
            request_date = datetime(2026, 4, 10, 12, 0, 0, tzinfo=timezone.utc)

        item = AdminUserRequestItem.model_validate(FakeORM())
        assert item.id == 42
        assert item.request_type == "search_name"
        assert item.request_cost == Decimal("15.00")
        assert item.status == "success"
        assert item.search_query == "Иванов Иван"
        assert item.results_count == 3

    def test_optional_fields_can_be_none(self):
        item = AdminUserRequestItem(
            id=1,
            request_type="dossier",
            request_cost=Decimal("15.00"),
            status="success",
            request_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
        )
        assert item.search_query is None
        assert item.results_count is None


@pytest.mark.unit
class TestAdminUserRequestsResponseSchema:
    """AdminUserRequestsResponse pagination structure."""

    def test_structure(self):
        resp = AdminUserRequestsResponse(
            total=0,
            requests=[],
            page=1,
            page_size=20,
            total_pages=0,
        )
        assert resp.total == 0
        assert resp.requests == []
        assert resp.page == 1


# ============================================================================
# Endpoint Integration Tests
# ============================================================================

@pytest.mark.integration
@pytest.mark.asyncio
class TestUserListLastLogin:
    """GET /admin/users — last_login must appear in every item."""

    async def test_user_without_last_login(
        self, admin_client: AsyncClient, db_user: WebUser
    ):
        response = await admin_client.get("/admin/users")
        assert response.status_code == 200
        data = response.json()
        assert data["total"] >= 1
        user = next(u for u in data["users"] if u["id"] == db_user.id)
        assert "last_login" in user
        assert user["last_login"] is None

    async def test_user_with_last_login(
        self, admin_client: AsyncClient, db_user_with_login: WebUser
    ):
        response = await admin_client.get("/admin/users")
        assert response.status_code == 200
        data = response.json()
        user = next(u for u in data["users"] if u["id"] == db_user_with_login.id)
        assert user["last_login"] is not None
        # ISO string must be parseable
        parsed = datetime.fromisoformat(user["last_login"].replace("Z", "+00:00"))
        assert parsed.year == 2026


@pytest.mark.integration
@pytest.mark.asyncio
class TestGetUserRequests:
    """GET /admin/users/{user_id}/requests"""

    async def test_empty_history(self, admin_client: AsyncClient, db_user: WebUser):
        response = await admin_client.get(f"/admin/users/{db_user.id}/requests")
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 0
        assert data["requests"] == []
        assert data["page"] == 1
        assert data["total_pages"] == 0

    async def test_returns_requests_with_correct_fields(
        self, admin_client: AsyncClient, db_user_with_requests: WebUser
    ):
        response = await admin_client.get(f"/admin/users/{db_user_with_requests.id}/requests")
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 3
        req = data["requests"][0]
        assert "id" in req
        assert "request_type" in req
        assert "request_cost" in req
        assert "status" in req
        assert "search_query" in req
        assert "results_count" in req
        assert "request_date" in req

    async def test_ordered_newest_first(
        self, admin_client: AsyncClient, db_user_with_requests: WebUser
    ):
        response = await admin_client.get(f"/admin/users/{db_user_with_requests.id}/requests")
        assert response.status_code == 200
        data = response.json()
        dates = [r["request_date"] for r in data["requests"]]
        assert dates == sorted(dates, reverse=True)

    async def test_user_not_found_returns_404(self, admin_client: AsyncClient):
        response = await admin_client.get("/admin/users/999999/requests")
        assert response.status_code == 404

    async def test_pagination_page_size(
        self, admin_client: AsyncClient, db_user_with_requests: WebUser
    ):
        response = await admin_client.get(
            f"/admin/users/{db_user_with_requests.id}/requests",
            params={"page": 1, "page_size": 2},
        )
        assert response.status_code == 200
        data = response.json()
        assert len(data["requests"]) == 2
        assert data["total"] == 3
        assert data["total_pages"] == 2

    async def test_pagination_second_page(
        self, admin_client: AsyncClient, db_user_with_requests: WebUser
    ):
        response = await admin_client.get(
            f"/admin/users/{db_user_with_requests.id}/requests",
            params={"page": 2, "page_size": 2},
        )
        assert response.status_code == 200
        data = response.json()
        assert len(data["requests"]) == 1

    async def test_request_fields_values(
        self, admin_client: AsyncClient, db_user_with_requests: WebUser
    ):
        """Verify actual field values map correctly from DB."""
        response = await admin_client.get(f"/admin/users/{db_user_with_requests.id}/requests")
        assert response.status_code == 200
        data = response.json()
        # Newest request first: search_email with insufficient_funds
        latest = data["requests"][0]
        assert latest["request_type"] == "search_email"
        assert latest["status"] == "insufficient_funds"
        assert latest["results_count"] is None
