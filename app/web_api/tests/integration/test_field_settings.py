"""
Integration tests for field settings endpoints.

Tests:
- GET  /api/v1/files/{id}/field-settings
- PUT  /api/v1/files/{id}/field-settings
- GET  /api/v1/files/{id}/field-settings/status

Uses mocked DB (via dependency override) and mocked external services
(parser HTTP, OpenSearch).
"""
import pytest
import uuid
from unittest.mock import AsyncMock, MagicMock, patch
from httpx import AsyncClient, Response

from models import WebUser


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

FILE_ID = str(uuid.uuid4())
TASK_ID = "celery-task-abc123"

FILE_RECORD = {
    "id": FILE_ID,
    "file_name": "test_data.csv",
    "uploaded_by_user_id": None,  # filled per test
    "opensearch_verified": True,
    "processing_status": "completed",
}

MAPPINGS_IN_DB = [
    {
        "id": 1,
        "raw_file_id": FILE_ID,
        "original_field_name": "phone",
        "display_name": "Телефон",
        "is_additional": False,
        "target_field": None,
        "reindex_status": "not_needed",
        "reindex_task_id": None,
    },
    {
        "id": 2,
        "raw_file_id": FILE_ID,
        "original_field_name": "mobile",
        "display_name": "Мобильный",
        "is_additional": True,
        "target_field": "phone",
        "reindex_status": "done",
        "reindex_task_id": TASK_ID,
    },
]


def _auth_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# GET /field-settings
# ---------------------------------------------------------------------------

@pytest.mark.integration
@pytest.mark.asyncio
class TestGetFieldSettings:

    async def test_get_returns_actual_fields_and_allowed_targets(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        """GET возвращает реальные поля из OS + allowed_target_fields для дропдауна."""
        FILE_RECORD["uploaded_by_user_id"] = test_admin.id

        actual_fields = [
            {"name": "phone", "is_additional": False},
            {"name": "email", "is_additional": False},
            {"name": "mobile", "is_additional": True},
            {"name": "city_raw", "is_additional": True},
        ]
        allowed = [
            {"id": 1, "name": "phone", "label": "Телефон", "sort_order": 4},
            {"id": 2, "name": "email", "label": "Email", "sort_order": 5},
        ]

        with (
            patch("api.v1.files.FileService") as MockFS,
            patch("api.v1.files.FieldMappingService") as MockFMS,
        ):
            fs = MockFS.return_value
            fs.get_file_by_id = AsyncMock(return_value=FILE_RECORD)

            fms = MockFMS.return_value
            fms.get_mappings_for_file = AsyncMock(return_value=MAPPINGS_IN_DB)
            fms.get_actual_file_fields = AsyncMock(return_value=actual_fields)
            fms.get_allowed_target_fields = AsyncMock(return_value=allowed)

            response = await test_client.get(
                f"/api/v1/files/{FILE_ID}/field-settings",
                headers=_auth_headers(test_admin_token),
            )

        assert response.status_code == 200
        data = response.json()
        assert data["file_id"] == FILE_ID
        assert data["opensearch_available"] is True

        field_names = {f["original_field_name"] for f in data["fields"]}
        assert field_names == {"phone", "email", "mobile", "city_raw"}

        # display_name из маппинга
        phone_field = next(f for f in data["fields"] if f["original_field_name"] == "phone")
        assert phone_field["display_name"] == "Телефон"
        assert phone_field["is_additional"] is False

        mobile_field = next(f for f in data["fields"] if f["original_field_name"] == "mobile")
        assert mobile_field["is_additional"] is True
        assert mobile_field["target_field"] == "phone"
        assert mobile_field["reindex_status"] == "done"

        # allowed_target_fields присутствует в ответе
        assert len(data["allowed_target_fields"]) == 2
        assert data["allowed_target_fields"][0]["name"] == "phone"

    async def test_get_file_not_found_returns_404(
        self,
        test_client: AsyncClient,
        test_admin_token: str,
    ):
        with patch("api.v1.files.FileService") as MockFS:
            MockFS.return_value.get_file_by_id = AsyncMock(return_value=None)
            response = await test_client.get(
                f"/api/v1/files/{FILE_ID}/field-settings",
                headers=_auth_headers(test_admin_token),
            )
        assert response.status_code == 404

    async def test_get_forbidden_for_other_user(
        self,
        test_client: AsyncClient,
        test_user: WebUser,
        test_access_token: str,
    ):
        """Обычный пользователь не видит чужой файл."""
        record = {**FILE_RECORD, "uploaded_by_user_id": test_user.id + 999}

        with (
            patch("api.v1.files.FileService") as MockFS,
            patch("api.v1.files.FieldMappingService") as MockFMS,
        ):
            MockFS.return_value.get_file_by_id = AsyncMock(return_value=record)
            MockFMS.return_value.get_mappings_for_file = AsyncMock(return_value=[])

            response = await test_client.get(
                f"/api/v1/files/{FILE_ID}/field-settings",
                headers=_auth_headers(test_access_token),
            )

        assert response.status_code == 403

    async def test_get_no_opensearch_skips_actual_fields(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        """Если opensearch_verified=False — get_actual_file_fields не вызывается."""
        record = {**FILE_RECORD, "opensearch_verified": False, "uploaded_by_user_id": test_admin.id}

        with (
            patch("api.v1.files.FileService") as MockFS,
            patch("api.v1.files.FieldMappingService") as MockFMS,
        ):
            fms = MockFMS.return_value
            fms.get_mappings_for_file = AsyncMock(return_value=[])
            fms.get_actual_file_fields = AsyncMock(return_value=[])
            fms.get_allowed_target_fields = AsyncMock(return_value=[])
            MockFS.return_value.get_file_by_id = AsyncMock(return_value=record)

            response = await test_client.get(
                f"/api/v1/files/{FILE_ID}/field-settings",
                headers=_auth_headers(test_admin_token),
            )

        assert response.status_code == 200
        data = response.json()
        assert data["opensearch_available"] is False
        assert data["fields"] == []
        fms.get_actual_file_fields.assert_not_called()


# ---------------------------------------------------------------------------
# PUT /field-settings
# ---------------------------------------------------------------------------

@pytest.mark.integration
@pytest.mark.asyncio
class TestPutFieldSettings:

    FIELDS_ONLY_STANDARD = [
        {"original_field_name": "phone", "display_name": "Телефон", "is_additional": False, "target_field": None},
        {"original_field_name": "email", "display_name": "Email", "is_additional": False, "target_field": None},
    ]

    FIELDS_WITH_ADDITIONAL = [
        {"original_field_name": "phone", "display_name": "Телефон", "is_additional": False, "target_field": None},
        {"original_field_name": "mobile", "display_name": "Моб.", "is_additional": True, "target_field": "phone"},
    ]

    # Стандартный список allowed_target_fields для моков — покрывает все тесты
    ALLOWED_TARGETS = [
        {"id": 1,  "name": "first_name",  "label": "Имя",       "sort_order": 1},
        {"id": 2,  "name": "last_name",   "label": "Фамилия",   "sort_order": 2},
        {"id": 3,  "name": "middle_name", "label": "Отчество",  "sort_order": 3},
        {"id": 4,  "name": "phone",       "label": "Телефон",   "sort_order": 4},
        {"id": 5,  "name": "email",       "label": "Email",     "sort_order": 5},
        {"id": 6,  "name": "address",     "label": "Адрес",     "sort_order": 8},
        {"id": 7,  "name": "vin",         "label": "VIN",       "sort_order": 21},
        {"id": 8,  "name": "license_plate","label": "Госномер автомобиля", "sort_order": 20},
        {"id": 9,  "name": "company_name","label": "Название компании",    "sort_order": 30},
    ]

    def _make_fms(self, MockFMS, *, saved, stale_deleted=0, allowed=None):
        """Хелпер: настраивает fms-мок для PUT тестов."""
        fms = MockFMS.return_value
        fms.get_allowed_target_fields = AsyncMock(return_value=allowed or self.ALLOWED_TARGETS)
        fms.bulk_upsert_settings = AsyncMock(return_value=saved)
        fms.delete_stale_mappings_for_file = AsyncMock(return_value=stale_deleted)
        return fms

    @staticmethod
    def _make_http_mock(MockHTTP, task_id: str = TASK_ID):
        """Хелпер: настраивает мок httpx.AsyncClient для тестов с reindex."""
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_resp.json.return_value = {"task_id": task_id, "status": "queued"}
        mock_http_ctx = AsyncMock()
        mock_http_ctx.__aenter__ = AsyncMock(return_value=mock_http_ctx)
        mock_http_ctx.__aexit__ = AsyncMock(return_value=False)
        mock_http_ctx.post = AsyncMock(return_value=mock_resp)
        MockHTTP.return_value = mock_http_ctx
        return mock_http_ctx

    async def test_put_standard_only_no_reindex(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        """Только стандартные поля — reindex не запускается."""
        record = {**FILE_RECORD, "uploaded_by_user_id": test_admin.id}
        saved = [{"id": i + 1, "original_field_name": f["original_field_name"]} for i, f in enumerate(self.FIELDS_ONLY_STANDARD)]

        with (
            patch("api.v1.files.FileService") as MockFS,
            patch("api.v1.files.FieldMappingService") as MockFMS,
        ):
            MockFS.return_value.get_file_by_id = AsyncMock(return_value=record)
            self._make_fms(MockFMS, saved=saved)

            response = await test_client.put(
                f"/api/v1/files/{FILE_ID}/field-settings",
                headers=_auth_headers(test_admin_token),
                json={"fields": self.FIELDS_ONLY_STANDARD},
            )

        assert response.status_code == 200
        data = response.json()
        assert data["saved_count"] == 2
        assert data["task_id"] is None
        assert data["reindex_queued"] is False

    async def test_put_additional_queues_reindex(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        """Поля is_additional=True → запускается reindex через parser."""
        record = {**FILE_RECORD, "uploaded_by_user_id": test_admin.id}
        saved = [
            {"id": 1, "original_field_name": "phone"},
            {"id": 2, "original_field_name": "mobile"},
        ]
        parser_response = {"task_id": TASK_ID, "status": "queued"}

        with (
            patch("api.v1.files.FileService") as MockFS,
            patch("api.v1.files.FieldMappingService") as MockFMS,
            patch("api.v1.files.httpx.AsyncClient") as MockHTTP,
        ):
            MockFS.return_value.get_file_by_id = AsyncMock(return_value=record)
            self._make_fms(MockFMS, saved=saved)

            mock_resp = MagicMock()
            mock_resp.raise_for_status = MagicMock()
            mock_resp.json.return_value = parser_response
            mock_http_ctx = AsyncMock()
            mock_http_ctx.__aenter__ = AsyncMock(return_value=mock_http_ctx)
            mock_http_ctx.__aexit__ = AsyncMock(return_value=False)
            mock_http_ctx.post = AsyncMock(return_value=mock_resp)
            MockHTTP.return_value = mock_http_ctx

            response = await test_client.put(
                f"/api/v1/files/{FILE_ID}/field-settings",
                headers=_auth_headers(test_admin_token),
                json={"fields": self.FIELDS_WITH_ADDITIONAL},
            )

        assert response.status_code == 200
        data = response.json()
        assert data["saved_count"] == 2
        assert data["task_id"] == TASK_ID
        assert data["reindex_queued"] is True

        call_args = mock_http_ctx.post.call_args
        assert f"/files/{FILE_ID}/reindex-fields" in call_args[0][0]

    async def test_put_additional_no_opensearch_skips_reindex(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        """opensearch_verified=False → reindex не запускается даже для additional."""
        record = {**FILE_RECORD, "opensearch_verified": False, "uploaded_by_user_id": test_admin.id}
        saved = [{"id": 2, "original_field_name": "mobile"}]

        with (
            patch("api.v1.files.FileService") as MockFS,
            patch("api.v1.files.FieldMappingService") as MockFMS,
            patch("api.v1.files.httpx.AsyncClient") as MockHTTP,
        ):
            MockFS.return_value.get_file_by_id = AsyncMock(return_value=record)
            self._make_fms(MockFMS, saved=saved)

            response = await test_client.put(
                f"/api/v1/files/{FILE_ID}/field-settings",
                headers=_auth_headers(test_admin_token),
                json={"fields": self.FIELDS_WITH_ADDITIONAL},
            )

        assert response.status_code == 200
        assert response.json()["reindex_queued"] is False
        MockHTTP.assert_not_called()

    async def test_put_file_not_found(
        self,
        test_client: AsyncClient,
        test_admin_token: str,
    ):
        with patch("api.v1.files.FileService") as MockFS:
            MockFS.return_value.get_file_by_id = AsyncMock(return_value=None)
            response = await test_client.put(
                f"/api/v1/files/{FILE_ID}/field-settings",
                headers=_auth_headers(test_admin_token),
                json={"fields": self.FIELDS_ONLY_STANDARD},
            )
        assert response.status_code == 404

    async def test_put_empty_fields_saves_zero(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        record = {**FILE_RECORD, "uploaded_by_user_id": test_admin.id}

        with (
            patch("api.v1.files.FileService") as MockFS,
            patch("api.v1.files.FieldMappingService") as MockFMS,
        ):
            MockFS.return_value.get_file_by_id = AsyncMock(return_value=record)
            self._make_fms(MockFMS, saved=[])

            response = await test_client.put(
                f"/api/v1/files/{FILE_ID}/field-settings",
                headers=_auth_headers(test_admin_token),
                json={"fields": []},
            )

        assert response.status_code == 200
        assert response.json()["saved_count"] == 0

    async def test_put_removes_stale_mappings(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        """PUT удаляет маппинги, которых нет в новом списке полей."""
        record = {**FILE_RECORD, "uploaded_by_user_id": test_admin.id}
        saved = [{"id": 1, "original_field_name": "phone"}]

        with (
            patch("api.v1.files.FileService") as MockFS,
            patch("api.v1.files.FieldMappingService") as MockFMS,
        ):
            MockFS.return_value.get_file_by_id = AsyncMock(return_value=record)
            fms = self._make_fms(MockFMS, saved=saved, stale_deleted=1)

            response = await test_client.put(
                f"/api/v1/files/{FILE_ID}/field-settings",
                headers=_auth_headers(test_admin_token),
                json={"fields": [
                    {"original_field_name": "phone", "display_name": "Телефон",
                     "is_additional": False, "target_field": None}
                ]},
            )

        assert response.status_code == 200
        call_kwargs = fms.delete_stale_mappings_for_file.call_args[1]
        assert call_kwargs["keep_fields"] == ["phone"]

    # -------------------------------------------------------------------
    # Новые тесты: блокировка display_name при задании target_field
    # -------------------------------------------------------------------

    async def test_put_target_field_locks_display_name_to_standard_label(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        """
        Когда поле имеет target_field, display_name должен быть перезаписан
        стандартным label из allowed_target_fields — независимо от того,
        что прислал клиент.
        """
        record = {**FILE_RECORD, "uploaded_by_user_id": test_admin.id}
        saved = [{"id": 1, "original_field_name": "mob_tel"}]

        with (
            patch("api.v1.files.FileService") as MockFS,
            patch("api.v1.files.FieldMappingService") as MockFMS,
            patch("api.v1.files.httpx.AsyncClient") as MockHTTP,
        ):
            MockFS.return_value.get_file_by_id = AsyncMock(return_value=record)
            fms = self._make_fms(MockFMS, saved=saved)
            self._make_http_mock(MockHTTP)

            response = await test_client.put(
                f"/api/v1/files/{FILE_ID}/field-settings",
                headers=_auth_headers(test_admin_token),
                json={"fields": [
                    {
                        "original_field_name": "mob_tel",
                        "display_name": "Мобильный номер",  # клиент прислал кастомное
                        "is_additional": True,
                        "target_field": "phone",
                    }
                ]},
            )

        assert response.status_code == 200

        # Проверяем что bulk_upsert_settings получил locked display_name
        call_kwargs = fms.bulk_upsert_settings.call_args[1]
        saved_settings = call_kwargs["settings"]
        assert len(saved_settings) == 1
        # "phone" → "Телефон" из ALLOWED_TARGETS
        assert saved_settings[0]["display_name"] == "Телефон"
        assert saved_settings[0]["original_field_name"] == "mob_tel"

    async def test_put_target_field_vin_locks_to_vin_label(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        """VIN → display_name фиксируется в 'VIN' (поле из миграции 035)."""
        record = {**FILE_RECORD, "uploaded_by_user_id": test_admin.id}
        saved = [{"id": 1, "original_field_name": "vehicle_vin"}]

        with (
            patch("api.v1.files.FileService") as MockFS,
            patch("api.v1.files.FieldMappingService") as MockFMS,
            patch("api.v1.files.httpx.AsyncClient") as MockHTTP,
        ):
            MockFS.return_value.get_file_by_id = AsyncMock(return_value=record)
            fms = self._make_fms(MockFMS, saved=saved)
            self._make_http_mock(MockHTTP)

            response = await test_client.put(
                f"/api/v1/files/{FILE_ID}/field-settings",
                headers=_auth_headers(test_admin_token),
                json={"fields": [
                    {
                        "original_field_name": "vehicle_vin",
                        "display_name": "Идентификатор ТС",  # кастомное
                        "is_additional": True,
                        "target_field": "vin",
                    }
                ]},
            )

        assert response.status_code == 200
        saved_settings = fms.bulk_upsert_settings.call_args[1]["settings"]
        assert saved_settings[0]["display_name"] == "VIN"

    async def test_put_no_target_field_preserves_free_display_name(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        """
        Если target_field=None — display_name НЕ перезаписывается.
        Пользователь может назвать поле как хочет (например "Должность").
        """
        record = {**FILE_RECORD, "uploaded_by_user_id": test_admin.id}
        saved = [{"id": 1, "original_field_name": "chief_lawyer"}]

        with (
            patch("api.v1.files.FileService") as MockFS,
            patch("api.v1.files.FieldMappingService") as MockFMS,
            patch("api.v1.files.httpx.AsyncClient") as MockHTTP,
        ):
            MockFS.return_value.get_file_by_id = AsyncMock(return_value=record)
            fms = self._make_fms(MockFMS, saved=saved)
            self._make_http_mock(MockHTTP)

            response = await test_client.put(
                f"/api/v1/files/{FILE_ID}/field-settings",
                headers=_auth_headers(test_admin_token),
                json={"fields": [
                    {
                        "original_field_name": "chief_lawyer",
                        "display_name": "Должность",  # свободное имя
                        "is_additional": True,
                        "target_field": None,
                    }
                ]},
            )

        assert response.status_code == 200
        saved_settings = fms.bulk_upsert_settings.call_args[1]["settings"]
        # Свободное имя сохранено как есть
        assert saved_settings[0]["display_name"] == "Должность"

    async def test_put_unknown_target_field_preserves_original_display_name(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        """
        Если target_field задан но не найден в allowed_target_fields —
        display_name сохраняется как пришло (graceful fallback).
        """
        record = {**FILE_RECORD, "uploaded_by_user_id": test_admin.id}
        saved = [{"id": 1, "original_field_name": "some_field"}]

        with (
            patch("api.v1.files.FileService") as MockFS,
            patch("api.v1.files.FieldMappingService") as MockFMS,
            patch("api.v1.files.httpx.AsyncClient") as MockHTTP,
        ):
            MockFS.return_value.get_file_by_id = AsyncMock(return_value=record)
            fms = self._make_fms(MockFMS, saved=saved)
            self._make_http_mock(MockHTTP)

            response = await test_client.put(
                f"/api/v1/files/{FILE_ID}/field-settings",
                headers=_auth_headers(test_admin_token),
                json={"fields": [
                    {
                        "original_field_name": "some_field",
                        "display_name": "Мой реквизит",
                        "is_additional": True,
                        "target_field": "nonexistent_field",  # нет в allowed
                    }
                ]},
            )

        assert response.status_code == 200
        saved_settings = fms.bulk_upsert_settings.call_args[1]["settings"]
        assert saved_settings[0]["display_name"] == "Мой реквизит"

    async def test_put_mixed_fields_locks_only_targeted(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        """
        Смесь полей: с target_field и без.
        Только поля с target_field получают locked display_name.
        """
        record = {**FILE_RECORD, "uploaded_by_user_id": test_admin.id}
        saved = [
            {"id": 1, "original_field_name": "mob"},
            {"id": 2, "original_field_name": "position_raw"},
            {"id": 3, "original_field_name": "company_raw"},
        ]

        with (
            patch("api.v1.files.FileService") as MockFS,
            patch("api.v1.files.FieldMappingService") as MockFMS,
            patch("api.v1.files.httpx.AsyncClient") as MockHTTP,
        ):
            MockFS.return_value.get_file_by_id = AsyncMock(return_value=record)
            fms = self._make_fms(MockFMS, saved=saved)
            self._make_http_mock(MockHTTP)

            response = await test_client.put(
                f"/api/v1/files/{FILE_ID}/field-settings",
                headers=_auth_headers(test_admin_token),
                json={"fields": [
                    # target_field задан → display_name будет "Телефон"
                    {"original_field_name": "mob",          "display_name": "Моб.",    "is_additional": True,  "target_field": "phone"},
                    # target_field=None → display_name сохраняется
                    {"original_field_name": "position_raw", "display_name": "Должность", "is_additional": True,  "target_field": None},
                    # target_field задан → display_name будет "Название компании"
                    {"original_field_name": "company_raw",  "display_name": "Компания", "is_additional": True,  "target_field": "company_name"},
                ]},
            )

        assert response.status_code == 200
        saved_settings = fms.bulk_upsert_settings.call_args[1]["settings"]
        by_name = {s["original_field_name"]: s for s in saved_settings}

        assert by_name["mob"]["display_name"] == "Телефон"
        assert by_name["position_raw"]["display_name"] == "Должность"
        assert by_name["company_raw"]["display_name"] == "Название компании"

    async def test_put_get_allowed_target_fields_is_called(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        """get_allowed_target_fields вызывается при каждом PUT — даже без полей."""
        record = {**FILE_RECORD, "uploaded_by_user_id": test_admin.id}

        with (
            patch("api.v1.files.FileService") as MockFS,
            patch("api.v1.files.FieldMappingService") as MockFMS,
        ):
            MockFS.return_value.get_file_by_id = AsyncMock(return_value=record)
            fms = self._make_fms(MockFMS, saved=[])

            await test_client.put(
                f"/api/v1/files/{FILE_ID}/field-settings",
                headers=_auth_headers(test_admin_token),
                json={"fields": []},
            )

        fms.get_allowed_target_fields.assert_called_once()


# ---------------------------------------------------------------------------
# DELETE /field-settings (bulk)
# ---------------------------------------------------------------------------

@pytest.mark.integration
@pytest.mark.asyncio
class TestBulkDeleteFieldSettings:

    async def test_bulk_delete_returns_deleted_count(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        """DELETE /field-settings с телом → удаляет переданные поля."""
        record = {**FILE_RECORD, "uploaded_by_user_id": test_admin.id}

        with (
            patch("api.v1.files.FileService") as MockFS,
            patch("api.v1.files.FieldMappingService") as MockFMS,
        ):
            MockFS.return_value.get_file_by_id = AsyncMock(return_value=record)
            MockFMS.return_value.bulk_delete_mappings_for_file = AsyncMock(return_value=2)

            response = await test_client.request(
                "DELETE",
                f"/api/v1/files/{FILE_ID}/field-settings",
                headers=_auth_headers(test_admin_token),
                json={"fields": ["Имя", "Фамилия"]},
            )

        assert response.status_code == 200
        data = response.json()
        assert data["deleted"] == 2
        assert data["requested"] == 2

    async def test_bulk_delete_empty_list_returns_422(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        """Пустой fields[] → 422."""
        record = {**FILE_RECORD, "uploaded_by_user_id": test_admin.id}

        with patch("api.v1.files.FileService") as MockFS:
            MockFS.return_value.get_file_by_id = AsyncMock(return_value=record)

            response = await test_client.request(
                "DELETE",
                f"/api/v1/files/{FILE_ID}/field-settings",
                headers=_auth_headers(test_admin_token),
                json={"fields": []},
            )

        assert response.status_code == 422

    async def test_bulk_delete_file_not_found(
        self,
        test_client: AsyncClient,
        test_admin_token: str,
    ):
        with patch("api.v1.files.FileService") as MockFS:
            MockFS.return_value.get_file_by_id = AsyncMock(return_value=None)
            response = await test_client.request(
                "DELETE",
                f"/api/v1/files/{FILE_ID}/field-settings",
                headers=_auth_headers(test_admin_token),
                json={"fields": ["phone"]},
            )
        assert response.status_code == 404


# ---------------------------------------------------------------------------
# DELETE /field-settings/{original_field_name}
# ---------------------------------------------------------------------------

@pytest.mark.integration
@pytest.mark.asyncio
class TestDeleteSingleFieldSetting:

    async def test_delete_standard_field_removes_alias_only(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        """DELETE стандартного поля (phone) → удаляет только маппинг, reindex не нужен."""
        record = {**FILE_RECORD, "uploaded_by_user_id": test_admin.id}

        with (
            patch("api.v1.files.FileService") as MockFS,
            patch("api.v1.files.FieldMappingService") as MockFMS,
        ):
            MockFS.return_value.get_file_by_id = AsyncMock(return_value=record)
            MockFMS.return_value.delete_mapping_for_file_field = AsyncMock(return_value=True)

            response = await test_client.delete(
                f"/api/v1/files/{FILE_ID}/field-settings/phone",
                headers=_auth_headers(test_admin_token),
            )

        assert response.status_code == 200
        data = response.json()
        assert data["task_id"] is None
        assert data["reindex_queued"] is False
        assert data["original_field_name"] == "phone"

    async def test_delete_additional_field_queues_reindex(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        """DELETE поля из additional_data → ставит reindex-задачу на удаление из OS."""
        record = {**FILE_RECORD, "uploaded_by_user_id": test_admin.id}
        saved = [{"id": 42, "original_field_name": "autoMoney"}]
        parser_response = {"task_id": TASK_ID, "status": "queued"}

        with (
            patch("api.v1.files.FileService") as MockFS,
            patch("api.v1.files.FieldMappingService") as MockFMS,
            patch("api.v1.files.httpx.AsyncClient") as MockHTTP,
        ):
            MockFS.return_value.get_file_by_id = AsyncMock(return_value=record)
            fms = MockFMS.return_value
            fms.bulk_upsert_settings = AsyncMock(return_value=saved)

            mock_resp = MagicMock()
            mock_resp.raise_for_status = MagicMock()
            mock_resp.json.return_value = parser_response
            mock_http_ctx = AsyncMock()
            mock_http_ctx.__aenter__ = AsyncMock(return_value=mock_http_ctx)
            mock_http_ctx.__aexit__ = AsyncMock(return_value=False)
            mock_http_ctx.post = AsyncMock(return_value=mock_resp)
            MockHTTP.return_value = mock_http_ctx

            response = await test_client.delete(
                f"/api/v1/files/{FILE_ID}/field-settings/autoMoney",
                headers=_auth_headers(test_admin_token),
            )

        assert response.status_code == 200
        data = response.json()
        assert data["task_id"] == TASK_ID
        assert data["reindex_queued"] is True
        assert data["original_field_name"] == "autoMoney"

        call_args = mock_http_ctx.post.call_args
        assert f"/files/{FILE_ID}/reindex-fields" in call_args[0][0]
        sent_mappings = call_args[1]["json"]["field_mappings"]
        assert sent_mappings[0]["target_field"] == "__delete__"

    async def test_delete_additional_field_no_opensearch_removes_alias_only(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        """Если opensearch_verified=False — reindex не ставится, просто удаляем маппинг."""
        record = {**FILE_RECORD, "opensearch_verified": False, "uploaded_by_user_id": test_admin.id}

        with (
            patch("api.v1.files.FileService") as MockFS,
            patch("api.v1.files.FieldMappingService") as MockFMS,
            patch("api.v1.files.httpx.AsyncClient") as MockHTTP,
        ):
            MockFS.return_value.get_file_by_id = AsyncMock(return_value=record)
            MockFMS.return_value.delete_mapping_for_file_field = AsyncMock(return_value=False)

            response = await test_client.delete(
                f"/api/v1/files/{FILE_ID}/field-settings/autoMoney",
                headers=_auth_headers(test_admin_token),
            )

        assert response.status_code == 200
        assert response.json()["reindex_queued"] is False
        MockHTTP.assert_not_called()

    async def test_delete_field_file_not_found(
        self,
        test_client: AsyncClient,
        test_admin_token: str,
    ):
        with patch("api.v1.files.FileService") as MockFS:
            MockFS.return_value.get_file_by_id = AsyncMock(return_value=None)
            response = await test_client.delete(
                f"/api/v1/files/{FILE_ID}/field-settings/autoMoney",
                headers=_auth_headers(test_admin_token),
            )
        assert response.status_code == 404


# ---------------------------------------------------------------------------
# GET /field-settings/status
# ---------------------------------------------------------------------------

@pytest.mark.integration
@pytest.mark.asyncio
class TestFieldSettingsStatus:

    async def test_status_with_task_id_calls_parser(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        """?task_id= → проксируем GET /tasks/{id} к parser."""
        record = {**FILE_RECORD, "uploaded_by_user_id": test_admin.id}
        parser_progress = {
            "task_id": TASK_ID,
            "status": "PROGRESS",
            "progress": {"processed": 500, "total": 1000, "progress": 50},
        }

        with (
            patch("api.v1.files.FileService") as MockFS,
            patch("api.v1.files.httpx.AsyncClient") as MockHTTP,
        ):
            MockFS.return_value.get_file_by_id = AsyncMock(return_value=record)

            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = parser_progress
            mock_http_ctx = AsyncMock()
            mock_http_ctx.__aenter__ = AsyncMock(return_value=mock_http_ctx)
            mock_http_ctx.__aexit__ = AsyncMock(return_value=False)
            mock_http_ctx.get = AsyncMock(return_value=mock_resp)
            MockHTTP.return_value = mock_http_ctx

            response = await test_client.get(
                f"/api/v1/files/{FILE_ID}/field-settings/status?task_id={TASK_ID}",
                headers=_auth_headers(test_admin_token),
            )

        assert response.status_code == 200
        data = response.json()
        assert data["task_id"] == TASK_ID
        assert data["progress"]["status"] == "PROGRESS"

        get_call_args = mock_http_ctx.get.call_args
        assert f"/tasks/{TASK_ID}" in get_call_args[0][0]

    async def test_status_without_task_id_returns_db_status(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        """Без task_id → статус из field_mappings таблицы."""
        record = {**FILE_RECORD, "uploaded_by_user_id": test_admin.id}

        db_rows = [
            {"original_field_name": "mobile", "reindex_status": "done", "reindex_task_id": TASK_ID},
            {"original_field_name": "city_raw", "reindex_status": "done", "reindex_task_id": TASK_ID},
        ]

        mock_result = MagicMock()
        mock_result.fetchall.return_value = [
            MagicMock(_mapping=r) for r in db_rows
        ]

        mock_db = AsyncMock()
        mock_db.execute = AsyncMock(return_value=mock_result)

        from dependencies import get_db_session, get_current_active_user
        from main import app as fastapi_app

        async def override_db():
            yield mock_db

        async def override_user():
            return test_admin

        fastapi_app.dependency_overrides[get_db_session] = override_db
        fastapi_app.dependency_overrides[get_current_active_user] = override_user

        with (
            patch("api.v1.files.FileService") as MockFS,
            patch("api.v1.files.FieldMappingService"),
        ):
            MockFS.return_value.get_file_by_id = AsyncMock(return_value=record)

            response = await test_client.get(
                f"/api/v1/files/{FILE_ID}/field-settings/status",
                headers=_auth_headers(test_admin_token),
            )

        fastapi_app.dependency_overrides.pop(get_db_session, None)
        fastapi_app.dependency_overrides.pop(get_current_active_user, None)

        assert response.status_code == 200
        data = response.json()
        assert data["overall_status"] == "done"
        assert len(data["fields"]) == 2

    async def test_status_running_returns_running_overall(
        self,
        test_client: AsyncClient,
        test_admin: WebUser,
        test_admin_token: str,
    ):
        """overall_status = running если хоть одно поле running."""
        record = {**FILE_RECORD, "uploaded_by_user_id": test_admin.id}
        db_rows = [
            {"original_field_name": "mobile", "reindex_status": "running", "reindex_task_id": TASK_ID},
            {"original_field_name": "city_raw", "reindex_status": "done", "reindex_task_id": TASK_ID},
        ]
        mock_result = MagicMock()
        mock_result.fetchall.return_value = [MagicMock(_mapping=r) for r in db_rows]

        mock_db = AsyncMock()
        mock_db.execute = AsyncMock(return_value=mock_result)

        from dependencies import get_db_session, get_current_active_user
        from main import app as fastapi_app

        async def override_db():
            yield mock_db

        async def override_user():
            return test_admin

        fastapi_app.dependency_overrides[get_db_session] = override_db
        fastapi_app.dependency_overrides[get_current_active_user] = override_user

        with patch("api.v1.files.FileService") as MockFS:
            MockFS.return_value.get_file_by_id = AsyncMock(return_value=record)

            response = await test_client.get(
                f"/api/v1/files/{FILE_ID}/field-settings/status",
                headers=_auth_headers(test_admin_token),
            )

        fastapi_app.dependency_overrides.pop(get_db_session, None)
        fastapi_app.dependency_overrides.pop(get_current_active_user, None)

        assert response.status_code == 200
        assert response.json()["overall_status"] == "running"
