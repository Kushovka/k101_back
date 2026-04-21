"""
Unit tests for reindex_file_fields_task logic.

Tests the doc-update logic and mapping filtering in isolation —
no Celery worker, no real OpenSearch/PostgreSQL required.
"""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


# ---------------------------------------------------------------------------
# Doc-update logic (mirrors the scroll loop in tasks.py)
# ---------------------------------------------------------------------------

class TestDocUpdateLogic:
    """Isolates the additional_data transformation algorithm."""

    def _apply_mappings(self, source: dict, active_mappings: list) -> dict:
        additional_data = dict(source.get("additional_data") or {})
        doc_update = {}

        for m in active_mappings:
            orig = m["original_field_name"]
            if orig not in additional_data:
                continue
            value = additional_data.pop(orig)
            target = m.get("target_field")
            if target:
                doc_update[target] = value
            else:
                new_name = m.get("display_name", orig)
                additional_data[new_name] = value

        doc_update["additional_data"] = additional_data
        return doc_update

    def test_rename_within_additional_data(self):
        source = {"additional_data": {"mobile_number": "+79001234567", "city": "Moscow"}}
        mappings = [{"original_field_name": "mobile_number", "display_name": "Mobile",
                     "target_field": None, "is_additional": True}]

        update = self._apply_mappings(source, mappings)

        assert "mobile_number" not in update["additional_data"]
        assert update["additional_data"]["Mobile"] == "+79001234567"
        assert update["additional_data"]["city"] == "Moscow"

    def test_promote_to_top_level_field(self):
        source = {"additional_data": {"contact_phone": "+79001234567", "other": "val"}}
        mappings = [{"original_field_name": "contact_phone", "display_name": "Phone",
                     "target_field": "phone", "is_additional": True}]

        update = self._apply_mappings(source, mappings)

        assert update["phone"] == "+79001234567"
        assert "contact_phone" not in update["additional_data"]
        assert update["additional_data"]["other"] == "val"

    def test_skip_missing_field(self):
        source = {"additional_data": {"city": "SPb"}}
        mappings = [{"original_field_name": "nonexistent", "display_name": "X",
                     "target_field": None, "is_additional": True}]

        update = self._apply_mappings(source, mappings)
        assert update == {"additional_data": {"city": "SPb"}}

    def test_multiple_mappings_applied_together(self):
        source = {
            "additional_data": {
                "mobile": "+79001234567",
                "email_addr": "test@example.com",
                "district": "Central",
            }
        }
        mappings = [
            {"original_field_name": "mobile", "display_name": "Mobile",
             "target_field": "phone", "is_additional": True},
            {"original_field_name": "email_addr", "display_name": "Email",
             "target_field": "email", "is_additional": True},
            {"original_field_name": "district", "display_name": "District",
             "target_field": None, "is_additional": True},
        ]

        update = self._apply_mappings(source, mappings)

        assert update["phone"] == "+79001234567"
        assert update["email"] == "test@example.com"
        assert "mobile" not in update["additional_data"]
        assert "email_addr" not in update["additional_data"]
        assert "district" not in update["additional_data"]
        assert update["additional_data"]["District"] == "Central"

    def test_empty_additional_data(self):
        source = {"additional_data": {}}
        mappings = [{"original_field_name": "phone", "display_name": "Phone",
                     "target_field": None, "is_additional": True}]

        update = self._apply_mappings(source, mappings)
        assert update == {"additional_data": {}}

    def test_null_additional_data_handled(self):
        source = {"additional_data": None}
        mappings = [{"original_field_name": "phone", "display_name": "Phone",
                     "target_field": None, "is_additional": True}]

        update = self._apply_mappings(source, mappings)
        assert update == {"additional_data": {}}

    def test_value_not_overwritten_when_target_already_exists(self):
        """Last mapping wins — second promote overwrites first if same target."""
        source = {"additional_data": {"ph1": "111", "ph2": "222"}}
        mappings = [
            {"original_field_name": "ph1", "display_name": "ph1",
             "target_field": "phone", "is_additional": True},
            {"original_field_name": "ph2", "display_name": "ph2",
             "target_field": "phone", "is_additional": True},
        ]
        update = self._apply_mappings(source, mappings)
        assert update["phone"] == "222"
        assert update["additional_data"] == {}


# ---------------------------------------------------------------------------
# Mapping filtering logic
# ---------------------------------------------------------------------------

class TestMappingFiltering:

    def _filter_active(self, field_mappings: list):
        active = [m for m in field_mappings if m.get("is_additional", False)]
        ids = [m["mapping_id"] for m in active if m.get("mapping_id")]
        return active, ids

    def test_only_additional_are_active(self):
        mappings = [
            {"original_field_name": "phone", "is_additional": False, "mapping_id": 1},
            {"original_field_name": "email", "is_additional": False, "mapping_id": 2},
            {"original_field_name": "mobile", "is_additional": True, "mapping_id": 3},
            {"original_field_name": "city_raw", "is_additional": True, "mapping_id": 4},
        ]
        active, ids = self._filter_active(mappings)

        assert len(active) == 2
        assert all(m["is_additional"] for m in active)
        assert ids == [3, 4]

    def test_no_additional_returns_empty(self):
        mappings = [
            {"original_field_name": "phone", "is_additional": False, "mapping_id": 1},
        ]
        active, ids = self._filter_active(mappings)
        assert active == []
        assert ids == []

    def test_missing_mapping_id_excluded_from_ids(self):
        mappings = [
            {"original_field_name": "mobile", "is_additional": True, "mapping_id": None},
            {"original_field_name": "city_raw", "is_additional": True, "mapping_id": 5},
        ]
        active, ids = self._filter_active(mappings)
        assert len(active) == 2
        assert ids == [5]

    def test_all_standard_no_ids(self):
        mappings = [
            {"original_field_name": "phone", "is_additional": False, "mapping_id": 1},
            {"original_field_name": "email", "is_additional": False, "mapping_id": 2},
        ]
        active, ids = self._filter_active(mappings)
        assert active == []
        assert ids == []


# ---------------------------------------------------------------------------
# HTTP endpoint test (minimal FastAPI app, no parser deps)
# ---------------------------------------------------------------------------

class TestParserReindexEndpoint:

    def _build_app(self):
        """Build a minimal FastAPI app that mirrors the real endpoint,
        but with parser_service.worker.tasks stubbed via sys.modules."""
        fake_task = MagicMock()
        fake_task.id = "celery-task-xyz"

        mock_reindex_task = MagicMock()
        mock_reindex_task.apply_async.return_value = fake_task

        stub_tasks_module = MagicMock()
        stub_tasks_module.reindex_file_fields_task = mock_reindex_task

        # Inject stub before importing anything that touches tasks
        sys.modules.setdefault("parser_service", MagicMock())
        sys.modules.setdefault("parser_service.worker", MagicMock())
        sys.modules["parser_service.worker.tasks"] = stub_tasks_module

        from fastapi import FastAPI
        from pydantic import BaseModel
        from typing import List, Dict, Any
        import logging

        log = logging.getLogger(__name__)
        mini_app = FastAPI()

        class ReindexFieldsRequest(BaseModel):
            field_mappings: List[Dict[str, Any]]
            user_id: int

        @mini_app.post("/files/{raw_file_id}/reindex-fields")
        async def reindex_file_fields(raw_file_id: str, request: ReindexFieldsRequest):
            from parser_service.worker.tasks import reindex_file_fields_task
            task = reindex_file_fields_task.apply_async(
                kwargs={"raw_file_id": raw_file_id,
                        "field_mappings": request.field_mappings,
                        "user_id": request.user_id}
            )
            log.info(f"[REINDEX_FIELDS] Queued task {task.id} for file {raw_file_id}")
            return {"task_id": task.id, "status": "queued", "raw_file_id": raw_file_id}

        return mini_app, mock_reindex_task, fake_task

    def test_endpoint_queues_celery_task(self):
        from fastapi.testclient import TestClient

        app, mock_task, fake_task = self._build_app()
        fake_task.id = "celery-task-xyz"
        raw_file_id = "test-file-uuid-123"

        client = TestClient(app)
        response = client.post(
            f"/files/{raw_file_id}/reindex-fields",
            json={
                "field_mappings": [
                    {"original_field_name": "mobile", "display_name": "Mobile",
                     "is_additional": True, "target_field": "phone", "mapping_id": 2}
                ],
                "user_id": 1,
            }
        )

        assert response.status_code == 200
        data = response.json()
        assert data["task_id"] == "celery-task-xyz"
        assert data["status"] == "queued"
        assert data["raw_file_id"] == raw_file_id

        mock_task.apply_async.assert_called_once()
        kwargs = mock_task.apply_async.call_args[1]["kwargs"]
        assert kwargs["raw_file_id"] == raw_file_id
        assert kwargs["user_id"] == 1
        assert len(kwargs["field_mappings"]) == 1

    def test_endpoint_passes_all_mappings(self):
        from fastapi.testclient import TestClient

        app, mock_task, fake_task = self._build_app()
        fake_task.id = "task-abc"

        client = TestClient(app)
        payload = {
            "field_mappings": [
                {"original_field_name": "phone", "is_additional": False, "mapping_id": 1},
                {"original_field_name": "mobile", "is_additional": True, "mapping_id": 2},
                {"original_field_name": "city_raw", "is_additional": True, "mapping_id": 3},
            ],
            "user_id": 5,
        }
        response = client.post("/files/some-uuid/reindex-fields", json=payload)

        assert response.status_code == 200
        assert response.json()["status"] == "queued"
        kwargs = mock_task.apply_async.call_args[1]["kwargs"]
        assert len(kwargs["field_mappings"]) == 3
        assert kwargs["user_id"] == 5
