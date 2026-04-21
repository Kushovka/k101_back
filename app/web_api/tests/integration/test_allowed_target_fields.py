"""
Integration tests for /api/v1/allowed-target-fields endpoints.

Tests:
- GET  /api/v1/allowed-target-fields           — all auth'd users
- POST /api/v1/allowed-target-fields           — admin only
- PUT  /api/v1/allowed-target-fields/{id}      — admin only
- DELETE /api/v1/allowed-target-fields/{id}    — admin only
"""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from httpx import AsyncClient

from models import WebUser


def _auth_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


SAMPLE_FIELDS = [
    {"id": 1, "name": "phone",  "label": "Телефон",  "sort_order": 4, "is_active": True},
    {"id": 2, "name": "email",  "label": "Email",    "sort_order": 5, "is_active": True},
    {"id": 3, "name": "snils",  "label": "СНИЛС",    "sort_order": 11, "is_active": True},
]


def _make_db_result(rows: list) -> MagicMock:
    result = MagicMock()
    result.fetchall.return_value = [MagicMock(_mapping=r) for r in rows]
    result.fetchone.return_value = MagicMock(_mapping=rows[0]) if rows else None
    result.rowcount = len(rows)
    return result


# ---------------------------------------------------------------------------
# GET /allowed-target-fields
# ---------------------------------------------------------------------------

@pytest.mark.integration
@pytest.mark.asyncio
class TestListAllowedTargetFields:

    async def test_returns_active_fields(
        self,
        test_client: AsyncClient,
        test_user: WebUser,
        test_access_token: str,
    ):
        """Любой авторизованный пользователь получает список."""
        mock_db = AsyncMock()
        mock_db.execute = AsyncMock(return_value=_make_db_result(SAMPLE_FIELDS))

        from dependencies import get_db_session, get_current_active_user
        from main import app as fastapi_app

        async def override_db():
            yield mock_db

        async def override_user():
            return test_user

        fastapi_app.dependency_overrides[get_db_session] = override_db
        fastapi_app.dependency_overrides[get_current_active_user] = override_user

        response = await test_client.get(
            "/api/v1/allowed-target-fields",
            headers=_auth_headers(test_access_token),
        )

        fastapi_app.dependency_overrides.pop(get_db_session, None)
        fastapi_app.dependency_overrides.pop(get_current_active_user, None)

        assert response.status_code == 200
        data = response.json()
        assert len(data) == 3
        assert data[0]["name"] == "phone"
        assert data[0]["label"] == "Телефон"

    async def test_requires_auth(self, test_client: AsyncClient):
        response = await test_client.get("/api/v1/allowed-target-fields")
        assert response.status_code == 401


# ---------------------------------------------------------------------------
# POST /allowed-target-fields
# ---------------------------------------------------------------------------

@pytest.mark.integration
@pytest.mark.asyncio
class TestCreateAllowedTargetField:

    async def test_admin_can_create(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        new_row = {"id": 10, "name": "vin", "label": "VIN", "sort_order": 20, "is_active": True}
        mock_db = AsyncMock()
        mock_db.execute = AsyncMock(return_value=_make_db_result([new_row]))
        mock_db.commit = AsyncMock()

        from dependencies import get_db_session, get_current_active_user
        from main import app as fastapi_app

        async def override_db():
            yield mock_db

        async def override_user():
            return test_admin

        fastapi_app.dependency_overrides[get_db_session] = override_db
        fastapi_app.dependency_overrides[get_current_active_user] = override_user

        response = await test_client.post(
            "/api/v1/allowed-target-fields",
            headers=_auth_headers(test_admin_token),
            json={"name": "vin", "label": "VIN", "sort_order": 20},
        )

        fastapi_app.dependency_overrides.pop(get_db_session, None)
        fastapi_app.dependency_overrides.pop(get_current_active_user, None)

        assert response.status_code == 201
        data = response.json()
        assert data["name"] == "vin"
        assert data["label"] == "VIN"

    async def test_non_admin_is_forbidden(
        self,
        test_client: AsyncClient,
        test_user: WebUser,
        test_access_token: str,
    ):
        from dependencies import get_current_active_user
        from main import app as fastapi_app

        async def override_user():
            return test_user

        fastapi_app.dependency_overrides[get_current_active_user] = override_user

        response = await test_client.post(
            "/api/v1/allowed-target-fields",
            headers=_auth_headers(test_access_token),
            json={"name": "vin", "label": "VIN"},
        )

        fastapi_app.dependency_overrides.pop(get_current_active_user, None)

        assert response.status_code == 403

    async def test_duplicate_returns_409(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        from sqlalchemy.exc import IntegrityError
        mock_db = AsyncMock()
        mock_db.execute = AsyncMock(side_effect=IntegrityError("unique", {}, Exception("unique")))
        mock_db.rollback = AsyncMock()

        from dependencies import get_db_session, get_current_active_user
        from main import app as fastapi_app

        async def override_db():
            yield mock_db

        async def override_user():
            return test_admin

        fastapi_app.dependency_overrides[get_db_session] = override_db
        fastapi_app.dependency_overrides[get_current_active_user] = override_user

        response = await test_client.post(
            "/api/v1/allowed-target-fields",
            headers=_auth_headers(test_admin_token),
            json={"name": "phone", "label": "Телефон"},
        )

        fastapi_app.dependency_overrides.pop(get_db_session, None)
        fastapi_app.dependency_overrides.pop(get_current_active_user, None)

        assert response.status_code == 409


# ---------------------------------------------------------------------------
# PUT /allowed-target-fields/{id}
# ---------------------------------------------------------------------------

@pytest.mark.integration
@pytest.mark.asyncio
class TestUpdateAllowedTargetField:

    async def test_admin_can_update_label(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        updated_row = {"id": 1, "name": "phone", "label": "Мобильный", "sort_order": 4, "is_active": True}
        mock_db = AsyncMock()
        mock_db.execute = AsyncMock(return_value=_make_db_result([updated_row]))
        mock_db.commit = AsyncMock()

        from dependencies import get_db_session, get_current_active_user
        from main import app as fastapi_app

        async def override_db():
            yield mock_db

        async def override_user():
            return test_admin

        fastapi_app.dependency_overrides[get_db_session] = override_db
        fastapi_app.dependency_overrides[get_current_active_user] = override_user

        response = await test_client.put(
            "/api/v1/allowed-target-fields/1",
            headers=_auth_headers(test_admin_token),
            json={"label": "Мобильный"},
        )

        fastapi_app.dependency_overrides.pop(get_db_session, None)
        fastapi_app.dependency_overrides.pop(get_current_active_user, None)

        assert response.status_code == 200
        assert response.json()["label"] == "Мобильный"

    async def test_update_not_found_returns_404(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        mock_db = AsyncMock()
        result = MagicMock()
        result.fetchone.return_value = None
        mock_db.execute = AsyncMock(return_value=result)
        mock_db.commit = AsyncMock()

        from dependencies import get_db_session, get_current_active_user
        from main import app as fastapi_app

        async def override_db():
            yield mock_db

        async def override_user():
            return test_admin

        fastapi_app.dependency_overrides[get_db_session] = override_db
        fastapi_app.dependency_overrides[get_current_active_user] = override_user

        response = await test_client.put(
            "/api/v1/allowed-target-fields/999",
            headers=_auth_headers(test_admin_token),
            json={"label": "X"},
        )

        fastapi_app.dependency_overrides.pop(get_db_session, None)
        fastapi_app.dependency_overrides.pop(get_current_active_user, None)

        assert response.status_code == 404

    async def test_empty_body_returns_400(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        from dependencies import get_current_active_user
        from main import app as fastapi_app

        async def override_user():
            return test_admin

        fastapi_app.dependency_overrides[get_current_active_user] = override_user

        response = await test_client.put(
            "/api/v1/allowed-target-fields/1",
            headers=_auth_headers(test_admin_token),
            json={},
        )

        fastapi_app.dependency_overrides.pop(get_current_active_user, None)

        assert response.status_code == 400


# ---------------------------------------------------------------------------
# DELETE /allowed-target-fields/{id}
# ---------------------------------------------------------------------------

@pytest.mark.integration
@pytest.mark.asyncio
class TestDeleteAllowedTargetField:

    async def test_admin_can_delete(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        mock_db = AsyncMock()
        result = MagicMock()
        result.rowcount = 1
        mock_db.execute = AsyncMock(return_value=result)
        mock_db.commit = AsyncMock()

        from dependencies import get_db_session, get_current_active_user
        from main import app as fastapi_app

        async def override_db():
            yield mock_db

        async def override_user():
            return test_admin

        fastapi_app.dependency_overrides[get_db_session] = override_db
        fastapi_app.dependency_overrides[get_current_active_user] = override_user

        response = await test_client.delete(
            "/api/v1/allowed-target-fields/3",
            headers=_auth_headers(test_admin_token),
        )

        fastapi_app.dependency_overrides.pop(get_db_session, None)
        fastapi_app.dependency_overrides.pop(get_current_active_user, None)

        assert response.status_code == 204

    async def test_delete_not_found_returns_404(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        mock_db = AsyncMock()
        result = MagicMock()
        result.rowcount = 0
        mock_db.execute = AsyncMock(return_value=result)
        mock_db.commit = AsyncMock()

        from dependencies import get_db_session, get_current_active_user
        from main import app as fastapi_app

        async def override_db():
            yield mock_db

        async def override_user():
            return test_admin

        fastapi_app.dependency_overrides[get_db_session] = override_db
        fastapi_app.dependency_overrides[get_current_active_user] = override_user

        response = await test_client.delete(
            "/api/v1/allowed-target-fields/999",
            headers=_auth_headers(test_admin_token),
        )

        fastapi_app.dependency_overrides.pop(get_db_session, None)
        fastapi_app.dependency_overrides.pop(get_current_active_user, None)

        assert response.status_code == 404

    async def test_non_admin_is_forbidden(
        self,
        test_client: AsyncClient,
        test_user: WebUser,
        test_access_token: str,
    ):
        from dependencies import get_current_active_user
        from main import app as fastapi_app

        async def override_user():
            return test_user

        fastapi_app.dependency_overrides[get_current_active_user] = override_user

        response = await test_client.delete(
            "/api/v1/allowed-target-fields/1",
            headers=_auth_headers(test_access_token),
        )

        fastapi_app.dependency_overrides.pop(get_current_active_user, None)

        assert response.status_code == 403
