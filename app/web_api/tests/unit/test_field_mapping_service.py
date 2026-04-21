"""
Unit tests for FieldMappingService — bulk_upsert_settings and get_mappings_for_file.

Uses AsyncMock to simulate SQLAlchemy AsyncSession without a real DB.
"""
import pytest
import uuid
from unittest.mock import AsyncMock, MagicMock, call

from services.field_mapping_service import FieldMappingService


FILE_ID = uuid.uuid4()
USER_ID = 1


def _make_row(data: dict) -> MagicMock:
    """Имитирует строку из SQLAlchemy result."""
    row = MagicMock()
    row._mapping = data
    return row


def _make_result(rows: list) -> MagicMock:
    result = MagicMock()
    result.fetchall.return_value = [_make_row(r) for r in rows]
    result.fetchone.return_value = _make_row(rows[0]) if rows else None
    return result


# ---------------------------------------------------------------------------
# bulk_upsert_settings
# ---------------------------------------------------------------------------

@pytest.mark.unit
@pytest.mark.asyncio
class TestBulkUpsertSettings:

    async def test_upsert_single_standard_field(self):
        """Сохранение одного стандартного поля."""
        saved_row = {
            "id": 1, "raw_file_id": str(FILE_ID),
            "original_field_name": "phone", "display_name": "Телефон",
            "is_additional": False, "target_field": None,
            "reindex_status": "not_needed", "reindex_task_id": None,
        }
        db = AsyncMock()
        db.execute = AsyncMock(return_value=_make_result([saved_row]))
        db.commit = AsyncMock()

        svc = FieldMappingService(db)
        result = await svc.bulk_upsert_settings(
            raw_file_id=FILE_ID,
            settings=[{
                "original_field_name": "phone",
                "display_name": "Телефон",
                "is_additional": False,
                "target_field": None,
                "reindex_status": "not_needed",
            }],
            created_by_user_id=USER_ID,
        )

        assert len(result) == 1
        assert result[0]["display_name"] == "Телефон"
        assert result[0]["reindex_status"] == "not_needed"
        db.commit.assert_called_once()

    async def test_upsert_additional_field_with_target(self):
        """Поле из additional_data с target_field."""
        saved_row = {
            "id": 2, "raw_file_id": str(FILE_ID),
            "original_field_name": "mobile", "display_name": "Моб.",
            "is_additional": True, "target_field": "phone",
            "reindex_status": "pending", "reindex_task_id": None,
        }
        db = AsyncMock()
        db.execute = AsyncMock(return_value=_make_result([saved_row]))
        db.commit = AsyncMock()

        svc = FieldMappingService(db)
        result = await svc.bulk_upsert_settings(
            raw_file_id=FILE_ID,
            settings=[{
                "original_field_name": "mobile",
                "display_name": "Моб.",
                "is_additional": True,
                "target_field": "phone",
                "reindex_status": "pending",
            }],
            created_by_user_id=USER_ID,
        )

        assert result[0]["is_additional"] is True
        assert result[0]["target_field"] == "phone"
        assert result[0]["reindex_status"] == "pending"

    async def test_upsert_multiple_fields_commits_once(self):
        """Несколько полей — один commit в конце."""
        fields = [
            {"original_field_name": "phone", "display_name": "Тел.", "is_additional": False,
             "target_field": None, "reindex_status": "not_needed"},
            {"original_field_name": "email", "display_name": "Email", "is_additional": False,
             "target_field": None, "reindex_status": "not_needed"},
            {"original_field_name": "city_raw", "display_name": "Город", "is_additional": True,
             "target_field": None, "reindex_status": "pending"},
        ]
        saved = [{"id": i + 1, "original_field_name": f["original_field_name"],
                  "display_name": f["display_name"], "is_additional": f["is_additional"],
                  "target_field": f["target_field"], "reindex_status": f["reindex_status"],
                  "reindex_task_id": None, "raw_file_id": str(FILE_ID)}
                 for i, f in enumerate(fields)]

        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[_make_result([s]) for s in saved])
        db.commit = AsyncMock()

        svc = FieldMappingService(db)
        result = await svc.bulk_upsert_settings(
            raw_file_id=FILE_ID, settings=fields, created_by_user_id=USER_ID,
        )

        assert len(result) == 3
        assert db.execute.call_count == 3
        db.commit.assert_called_once()  # один commit на весь batch

    async def test_upsert_empty_list_returns_empty(self):
        db = AsyncMock()
        svc = FieldMappingService(db)
        result = await svc.bulk_upsert_settings(FILE_ID, [], USER_ID)
        assert result == []
        db.execute.assert_not_called()
        db.commit.assert_not_called()

    async def test_upsert_db_error_raises(self):
        """При ошибке БД — пробрасывается исключение."""
        db = AsyncMock()
        db.execute = AsyncMock(side_effect=Exception("DB connection lost"))

        svc = FieldMappingService(db)
        with pytest.raises(Exception, match="DB connection lost"):
            await svc.bulk_upsert_settings(
                FILE_ID,
                [{"original_field_name": "phone", "display_name": "Тел.",
                  "is_additional": False, "target_field": None, "reindex_status": "not_needed"}],
                USER_ID,
            )

    async def test_upsert_uses_field_name_as_display_name_fallback(self):
        """Если display_name не передан — используется original_field_name."""
        saved_row = {
            "id": 1, "raw_file_id": str(FILE_ID),
            "original_field_name": "vin", "display_name": "vin",
            "is_additional": False, "target_field": None,
            "reindex_status": "not_needed", "reindex_task_id": None,
        }
        db = AsyncMock()
        db.execute = AsyncMock(return_value=_make_result([saved_row]))
        db.commit = AsyncMock()

        svc = FieldMappingService(db)
        result = await svc.bulk_upsert_settings(
            FILE_ID,
            [{"original_field_name": "vin", "is_additional": False,
              "reindex_status": "not_needed"}],  # display_name не передан
            USER_ID,
        )
        # проверяем что execute был вызван с display_name="vin" (fallback)
        call_params = db.execute.call_args[0][1]
        assert call_params["display_name"] == "vin"


# ---------------------------------------------------------------------------
# get_mappings_for_file
# ---------------------------------------------------------------------------

@pytest.mark.unit
@pytest.mark.asyncio
class TestGetMappingsForFile:

    async def test_returns_new_columns(self):
        """get_mappings_for_file включает target_field, is_additional, reindex_status."""
        rows = [
            {
                "id": 1, "raw_file_id": str(FILE_ID),
                "original_field_name": "phone", "display_name": "Тел.",
                "field_type": None, "description": None,
                "is_global": False, "created_by_user_id": USER_ID,
                "created_at": None, "updated_at": None,
                "target_field": None, "is_additional": False,
                "reindex_status": "not_needed", "reindex_task_id": None,
            },
            {
                "id": 2, "raw_file_id": str(FILE_ID),
                "original_field_name": "mobile", "display_name": "Моб.",
                "field_type": None, "description": None,
                "is_global": False, "created_by_user_id": USER_ID,
                "created_at": None, "updated_at": None,
                "target_field": "phone", "is_additional": True,
                "reindex_status": "done", "reindex_task_id": "task-abc",
            },
        ]
        db = AsyncMock()
        db.execute = AsyncMock(return_value=_make_result(rows))

        svc = FieldMappingService(db)
        result = await svc.get_mappings_for_file(FILE_ID)

        assert len(result) == 2

        phone = next(r for r in result if r["original_field_name"] == "phone")
        assert phone["is_additional"] is False
        assert phone["reindex_status"] == "not_needed"
        assert phone["target_field"] is None

        mobile = next(r for r in result if r["original_field_name"] == "mobile")
        assert mobile["is_additional"] is True
        assert mobile["target_field"] == "phone"
        assert mobile["reindex_status"] == "done"
        assert mobile["reindex_task_id"] == "task-abc"

    async def test_returns_empty_list_when_no_mappings(self):
        db = AsyncMock()
        db.execute = AsyncMock(return_value=_make_result([]))

        svc = FieldMappingService(db)
        result = await svc.get_mappings_for_file(FILE_ID)
        assert result == []

    async def test_passes_file_id_as_string_to_query(self):
        """UUID конвертируется в строку при передаче в запрос."""
        db = AsyncMock()
        db.execute = AsyncMock(return_value=_make_result([]))

        svc = FieldMappingService(db)
        await svc.get_mappings_for_file(FILE_ID)

        call_params = db.execute.call_args[0][1]
        assert call_params["file_id"] == str(FILE_ID)


# ---------------------------------------------------------------------------
# get_additional_data_keys
# ---------------------------------------------------------------------------

@pytest.mark.unit
@pytest.mark.asyncio
class TestGetAdditionalDataKeys:

    async def test_returns_sorted_unique_keys(self):
        """Ключи из additional_data — уникальные и отсортированные."""
        from unittest.mock import patch

        records = [
            {"additional_data": {"city": "Москва", "zip": "101000"}},
            {"additional_data": {"city": "СПб", "district": "Невский"}},
            {"additional_data": None},
        ]

        with patch("services.opensearch_client.get_file_records",
                   AsyncMock(return_value={"records": records})):
            db = AsyncMock()
            svc = FieldMappingService(db)
            keys = await svc.get_additional_data_keys(FILE_ID, sample_size=3)

        assert keys == sorted({"city", "zip", "district"})

    async def test_returns_empty_on_opensearch_error(self):
        """При ошибке OpenSearch — возвращает []."""
        from unittest.mock import patch

        with patch("services.opensearch_client.get_file_records",
                   AsyncMock(side_effect=Exception("OS unavailable"))):
            db = AsyncMock()
            svc = FieldMappingService(db)
            keys = await svc.get_additional_data_keys(FILE_ID)

        assert keys == []

    async def test_skips_records_with_empty_additional_data(self):
        from unittest.mock import patch

        records = [
            {"additional_data": {}},
            {"additional_data": None},
            {"additional_data": {"score": "10"}},
        ]

        with patch("services.opensearch_client.get_file_records",
                   AsyncMock(return_value={"records": records})):
            db = AsyncMock()
            svc = FieldMappingService(db)
            keys = await svc.get_additional_data_keys(FILE_ID)

        assert keys == ["score"]


# ---------------------------------------------------------------------------
# delete_stale_mappings_for_file
# ---------------------------------------------------------------------------

@pytest.mark.unit
@pytest.mark.asyncio
class TestDeleteStaleMappingsForFile:

    async def test_deletes_fields_not_in_keep_list(self):
        """Удаляет записи, которых нет в keep_fields."""
        db = AsyncMock()
        mock_result = MagicMock()
        mock_result.rowcount = 2
        db.execute = AsyncMock(return_value=mock_result)
        db.commit = AsyncMock()

        svc = FieldMappingService(db)
        deleted = await svc.delete_stale_mappings_for_file(
            raw_file_id=FILE_ID,
            keep_fields=["phone", "email"]
        )

        assert deleted == 2
        db.execute.assert_called_once()
        db.commit.assert_called_once()

    async def test_deletes_all_when_keep_fields_empty(self):
        """Пустой keep_fields → удаляет все маппинги файла."""
        db = AsyncMock()
        mock_result = MagicMock()
        mock_result.rowcount = 5
        db.execute = AsyncMock(return_value=mock_result)
        db.commit = AsyncMock()

        svc = FieldMappingService(db)
        deleted = await svc.delete_stale_mappings_for_file(
            raw_file_id=FILE_ID,
            keep_fields=[]
        )

        assert deleted == 5
        call_sql = str(db.execute.call_args[0][0])
        # При пустом списке — простой DELETE без NOT IN
        assert "NOT IN" not in call_sql

    async def test_returns_zero_when_nothing_deleted(self):
        db = AsyncMock()
        mock_result = MagicMock()
        mock_result.rowcount = 0
        db.execute = AsyncMock(return_value=mock_result)
        db.commit = AsyncMock()

        svc = FieldMappingService(db)
        deleted = await svc.delete_stale_mappings_for_file(FILE_ID, keep_fields=["phone"])
        assert deleted == 0


# ---------------------------------------------------------------------------
# bulk_delete_mappings_for_file
# ---------------------------------------------------------------------------

@pytest.mark.unit
@pytest.mark.asyncio
class TestBulkDeleteMappingsForFile:

    async def test_deletes_specific_fields(self):
        """Удаляет именно переданные поля."""
        db = AsyncMock()
        mock_result = MagicMock()
        mock_result.rowcount = 2
        db.execute = AsyncMock(return_value=mock_result)
        db.commit = AsyncMock()

        svc = FieldMappingService(db)
        deleted = await svc.bulk_delete_mappings_for_file(
            raw_file_id=FILE_ID,
            field_names=["Имя", "Фамилия"]
        )

        assert deleted == 2
        db.execute.assert_called_once()
        db.commit.assert_called_once()

    async def test_returns_zero_on_empty_list(self):
        """Пустой список → ничего не удаляет, execute не вызывается."""
        db = AsyncMock()
        svc = FieldMappingService(db)
        deleted = await svc.bulk_delete_mappings_for_file(FILE_ID, field_names=[])
        assert deleted == 0
        db.execute.assert_not_called()

    async def test_returns_zero_when_fields_not_found(self):
        db = AsyncMock()
        mock_result = MagicMock()
        mock_result.rowcount = 0
        db.execute = AsyncMock(return_value=mock_result)
        db.commit = AsyncMock()

        svc = FieldMappingService(db)
        deleted = await svc.bulk_delete_mappings_for_file(FILE_ID, field_names=["nonexistent"])
        assert deleted == 0


# ---------------------------------------------------------------------------
# delete_mapping_for_file_field
# ---------------------------------------------------------------------------

@pytest.mark.unit
@pytest.mark.asyncio
class TestDeleteMappingForFileField:

    async def test_returns_true_when_deleted(self):
        db = AsyncMock()
        mock_result = MagicMock()
        mock_result.rowcount = 1
        db.execute = AsyncMock(return_value=mock_result)
        db.commit = AsyncMock()

        svc = FieldMappingService(db)
        result = await svc.delete_mapping_for_file_field(FILE_ID, "phone")
        assert result is True
        db.commit.assert_called_once()

    async def test_returns_false_when_not_found(self):
        db = AsyncMock()
        mock_result = MagicMock()
        mock_result.rowcount = 0
        db.execute = AsyncMock(return_value=mock_result)
        db.commit = AsyncMock()

        svc = FieldMappingService(db)
        result = await svc.delete_mapping_for_file_field(FILE_ID, "nonexistent")
        assert result is False


# ---------------------------------------------------------------------------
# get_actual_file_fields
# ---------------------------------------------------------------------------

@pytest.mark.unit
@pytest.mark.asyncio
class TestGetActualFileFields:

    async def test_returns_standard_and_additional_fields(self):
        """Реальные поля файла: стандартные (top-level) + из additional_data."""
        from unittest.mock import patch

        records = [
            {
                "phone": "79001112233",
                "email": "a@b.com",
                "raw_file_id": "uuid-ignored",      # системное — исключается
                "dataset_id": "ds-ignored",         # системное — исключается
                "additional_data": {"city_raw": "Москва", "zip": "101000"},
            },
            {
                "phone": "79009998877",
                "address": "ул. Ленина",
                "raw_file_id": "uuid-ignored",
                "additional_data": {"city_raw": "СПб", "district": "Невский"},
            },
        ]

        with patch(
            "services.opensearch_client.get_file_records",
            AsyncMock(return_value={"records": records}),
        ):
            db = AsyncMock()
            svc = FieldMappingService(db)
            fields = await svc.get_actual_file_fields(FILE_ID, sample_size=2)

        names = {f["name"] for f in fields}
        # стандартные поля
        assert "phone" in names
        assert "email" in names
        assert "address" in names
        # additional_data ключи
        assert "city_raw" in names
        assert "zip" in names
        assert "district" in names
        # системные поля — исключены
        assert "raw_file_id" not in names
        assert "dataset_id" not in names
        assert "additional_data" not in names

        standard = [f for f in fields if not f["is_additional"]]
        additional = [f for f in fields if f["is_additional"]]
        assert all(f["is_additional"] is False for f in standard)
        assert all(f["is_additional"] is True for f in additional)

    async def test_skips_null_and_empty_values(self):
        """Поля с null/пустыми значениями — не включаются."""
        from unittest.mock import patch

        records = [
            {
                "phone": "79001112233",
                "email": None,          # null — пропускаем
                "address": "",          # пустая строка — пропускаем
                "city": [],             # пустой список — пропускаем
                "raw_file_id": "x",
            }
        ]

        with patch(
            "services.opensearch_client.get_file_records",
            AsyncMock(return_value={"records": records}),
        ):
            db = AsyncMock()
            svc = FieldMappingService(db)
            fields = await svc.get_actual_file_fields(FILE_ID)

        names = {f["name"] for f in fields}
        assert "phone" in names
        assert "email" not in names
        assert "address" not in names
        assert "city" not in names

    async def test_returns_empty_on_opensearch_error(self):
        """При ошибке OS — возвращает []."""
        from unittest.mock import patch

        with patch(
            "services.opensearch_client.get_file_records",
            AsyncMock(side_effect=Exception("OS down")),
        ):
            db = AsyncMock()
            svc = FieldMappingService(db)
            fields = await svc.get_actual_file_fields(FILE_ID)

        assert fields == []

    async def test_fields_sorted_alphabetically(self):
        """Поля возвращаются в алфавитном порядке внутри каждой группы."""
        from unittest.mock import patch

        records = [
            {
                "phone": "x", "email": "x", "address": "x",
                "raw_file_id": "x",
                "additional_data": {"zzz": "x", "aaa": "x"},
            }
        ]

        with patch(
            "services.opensearch_client.get_file_records",
            AsyncMock(return_value={"records": records}),
        ):
            db = AsyncMock()
            svc = FieldMappingService(db)
            fields = await svc.get_actual_file_fields(FILE_ID)

        standard_names = [f["name"] for f in fields if not f["is_additional"]]
        additional_names = [f["name"] for f in fields if f["is_additional"]]
        assert standard_names == sorted(standard_names)
        assert additional_names == sorted(additional_names)


# ---------------------------------------------------------------------------
# get_allowed_target_fields
# ---------------------------------------------------------------------------

@pytest.mark.unit
@pytest.mark.asyncio
class TestGetAllowedTargetFields:

    async def test_returns_rows_from_db(self):
        rows = [
            {"id": 1, "name": "phone", "label": "Телефон", "sort_order": 4},
            {"id": 2, "name": "email", "label": "Email",   "sort_order": 5},
        ]
        db = AsyncMock()
        db.execute = AsyncMock(return_value=_make_result(rows))

        svc = FieldMappingService(db)
        result = await svc.get_allowed_target_fields()

        assert len(result) == 2
        assert result[0]["name"] == "phone"
        assert result[1]["name"] == "email"
        db.execute.assert_called_once()

    async def test_returns_empty_when_no_active_fields(self):
        db = AsyncMock()
        db.execute = AsyncMock(return_value=_make_result([]))

        svc = FieldMappingService(db)
        result = await svc.get_allowed_target_fields()

        assert result == []
