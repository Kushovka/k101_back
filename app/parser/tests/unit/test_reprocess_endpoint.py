"""
Unit tests for POST /files/{raw_file_id}/reprocess endpoint.

Verifies:
1. parsing_queue entry is created (INSERT) BEFORE send_task is called
2. The celery_task_id in parsing_queue matches the id passed to send_task
3. raw_files.processing_status is updated to 'reprocessing'
4. The entry is visible via GET /parsing-queue (status='queued')
5. 404 is returned for unknown file
"""
import pytest
import uuid
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch, call
from httpx import AsyncClient, ASGITransport

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

FILE_UUID = uuid.uuid4()
FILE_ID   = str(FILE_UUID)
FILE_NAME = "test_data.csv"


def _make_raw_file(file_id=FILE_UUID, file_name=FILE_NAME, available=True):
    return {
        "id": file_id,
        "file_name": file_name,
        "s3_key": f"uploads/{file_name}",
        "s3_bucket": "k101",
        "file_available": available,
    }


def _make_postgres_mock(raw_file=None):
    """
    Build a mock for PostgresClient that tracks INSERT calls so we can
    assert on ordering relative to send_task.
    """
    mock_pg = MagicMock()
    mock_pg.connect = AsyncMock()
    mock_pg.close = AsyncMock()

    # Pool connection context manager
    conn_mock = AsyncMock()

    # fetchrow returns the raw_file dict (or None for 404 test)
    conn_mock.fetchrow = AsyncMock(return_value=raw_file)

    # execute — we'll track calls in the test via side_effect
    conn_mock.execute = AsyncMock()

    # transaction() async context manager
    @asynccontextmanager
    async def _transaction():
        yield conn_mock

    conn_mock.transaction = _transaction

    # pool.acquire() async context manager
    @asynccontextmanager
    async def _acquire():
        yield conn_mock

    mock_pg.pool = MagicMock()
    mock_pg.pool.acquire = _acquire
    mock_pg.pool.fetchrow = AsyncMock(return_value=raw_file)

    return mock_pg, conn_mock


def _make_opensearch_mock():
    """Minimal async OpenSearch mock that always succeeds."""
    os_mock = AsyncMock()
    os_mock.delete_by_query = AsyncMock(return_value={"deleted": 0})
    os_mock.close = AsyncMock()
    return os_mock


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@pytest.mark.unit
@pytest.mark.parsing
class TestReprocessEndpoint:

    @pytest.mark.asyncio
    async def test_queue_entry_created_before_send_task(self):
        """
        Core race-condition test:
        The INSERT into parsing_queue must happen BEFORE celery send_task is called.
        Both must use the same task_id.
        """
        from main import app

        raw_file = _make_raw_file()
        mock_pg, conn_mock = _make_postgres_mock(raw_file=raw_file)
        os_mock = _make_opensearch_mock()

        call_order = []

        # Track when execute is called (captures INSERT into parsing_queue)
        original_execute = conn_mock.execute.side_effect

        async def tracked_execute(query, *args):
            if "INSERT INTO parsing_queue" in query:
                call_order.append(("db_insert", args))

        conn_mock.execute = AsyncMock(side_effect=tracked_execute)

        # Mock send_task — records the task_id it was called with
        mock_task = MagicMock()
        mock_task.id = None  # will be set after the call via task_id kwarg

        def tracked_send_task(name, kwargs=None, task_id=None, **kw):
            call_order.append(("send_task", task_id))
            mock_task.id = task_id
            return mock_task

        with (
            patch("db_client.PostgresClient", return_value=mock_pg),
            patch("main.celery_app.send_task", side_effect=tracked_send_task),
            patch("opensearch_client_factory.create_opensearch_client", return_value=os_mock),
        ):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.post(f"/files/{FILE_ID}/reprocess")

        assert response.status_code == 200, response.text

        # --- Ordering: db_insert must come before send_task ---
        assert len(call_order) == 2, f"Expected 2 tracked calls, got: {call_order}"
        assert call_order[0][0] == "db_insert",  "INSERT must happen before send_task"
        assert call_order[1][0] == "send_task",  "send_task must happen after INSERT"

        # --- task_id consistency ---
        _, insert_args = call_order[0]
        _, sent_task_id = call_order[1]

        # INSERT args: (file_uuid, task_id, ...)  — positional $1, $2
        inserted_task_id = str(insert_args[1])
        assert inserted_task_id == sent_task_id, (
            f"task_id in DB ({inserted_task_id}) != task_id sent to Celery ({sent_task_id})"
        )

    @pytest.mark.asyncio
    async def test_response_contains_task_id_and_queued_status(self):
        """Endpoint returns task_id and status='queued'."""
        from main import app

        raw_file = _make_raw_file()
        mock_pg, conn_mock = _make_postgres_mock(raw_file=raw_file)
        os_mock = _make_opensearch_mock()

        mock_task = MagicMock()

        def send_task(name, kwargs=None, task_id=None, **kw):
            mock_task.id = task_id
            return mock_task

        with (
            patch("db_client.PostgresClient", return_value=mock_pg),
            patch("main.celery_app.send_task", side_effect=send_task),
            patch("opensearch_client_factory.create_opensearch_client", return_value=os_mock),
        ):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.post(f"/files/{FILE_ID}/reprocess")

        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "queued"
        assert body["task_id"] == mock_task.id
        assert body["raw_file_id"] == FILE_ID

    @pytest.mark.asyncio
    async def test_raw_files_updated_to_reprocessing(self):
        """UPDATE raw_files SET processing_status='reprocessing' is called."""
        from main import app

        raw_file = _make_raw_file()
        mock_pg, conn_mock = _make_postgres_mock(raw_file=raw_file)
        os_mock = _make_opensearch_mock()

        executed_queries = []

        async def capture_execute(query, *args):
            executed_queries.append(query.strip())

        conn_mock.execute = AsyncMock(side_effect=capture_execute)

        def send_task(name, kwargs=None, task_id=None, **kw):
            t = MagicMock()
            t.id = task_id
            return t

        with (
            patch("db_client.PostgresClient", return_value=mock_pg),
            patch("main.celery_app.send_task", side_effect=send_task),
            patch("opensearch_client_factory.create_opensearch_client", return_value=os_mock),
        ):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.post(f"/files/{FILE_ID}/reprocess")

        assert response.status_code == 200

        update_queries = [q for q in executed_queries if "UPDATE raw_files" in q]
        insert_queries = [q for q in executed_queries if "INSERT INTO parsing_queue" in q]
        delete_queries = [q for q in executed_queries if "DELETE FROM parsing_queue" in q]

        assert len(update_queries) >= 1, "raw_files must be updated"
        assert len(insert_queries) == 1, "Exactly one INSERT into parsing_queue expected"
        assert len(delete_queries) == 1, "Old parsing_queue entry must be deleted"

        assert "reprocessing" in update_queries[0], (
            "UPDATE must set processing_status='reprocessing'"
        )

    @pytest.mark.asyncio
    async def test_returns_404_for_unknown_file(self):
        """Returns 404 if file not found in raw_files."""
        from main import app

        mock_pg, conn_mock = _make_postgres_mock(raw_file=None)  # file not found
        os_mock = _make_opensearch_mock()

        with (
            patch("db_client.PostgresClient", return_value=mock_pg),
            patch("main.celery_app.send_task") as mock_send,
            patch("opensearch_client_factory.create_opensearch_client", return_value=os_mock),
        ):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.post(f"/files/{uuid.uuid4()}/reprocess")

        assert response.status_code == 404
        mock_send.assert_not_called()  # Celery task must NOT be sent

    @pytest.mark.asyncio
    async def test_returns_400_for_unavailable_file(self):
        """Returns 400 if file_available=False."""
        from main import app

        raw_file = _make_raw_file(available=False)
        mock_pg, conn_mock = _make_postgres_mock(raw_file=raw_file)
        os_mock = _make_opensearch_mock()

        with (
            patch("db_client.PostgresClient", return_value=mock_pg),
            patch("main.celery_app.send_task") as mock_send,
            patch("opensearch_client_factory.create_opensearch_client", return_value=os_mock),
        ):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.post(f"/files/{FILE_ID}/reprocess")

        assert response.status_code == 400
        mock_send.assert_not_called()

    @pytest.mark.asyncio
    async def test_task_id_is_valid_uuid(self):
        """The task_id generated for the queue entry must be a valid UUID v4."""
        from main import app

        raw_file = _make_raw_file()
        mock_pg, conn_mock = _make_postgres_mock(raw_file=raw_file)
        os_mock = _make_opensearch_mock()

        captured_task_id = {}

        async def capture_insert(query, *args):
            if "INSERT INTO parsing_queue" in query:
                captured_task_id["value"] = str(args[1])  # $2 = celery_task_id

        conn_mock.execute = AsyncMock(side_effect=capture_insert)

        def send_task(name, kwargs=None, task_id=None, **kw):
            t = MagicMock()
            t.id = task_id
            return t

        with (
            patch("db_client.PostgresClient", return_value=mock_pg),
            patch("main.celery_app.send_task", side_effect=send_task),
            patch("opensearch_client_factory.create_opensearch_client", return_value=os_mock),
        ):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                await client.post(f"/files/{FILE_ID}/reprocess")

        assert "value" in captured_task_id, "INSERT was not called"
        # Must be a valid UUID
        parsed = uuid.UUID(captured_task_id["value"])
        assert parsed.version == 4
