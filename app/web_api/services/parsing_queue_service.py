"""
Parsing queue service for managing file parsing tasks.
Integrates with Celery for task control (pause/resume/cancel).
"""
import asyncio
import logging
import os
from datetime import datetime, timezone
from typing import Optional, Dict, Any, List
from uuid import UUID
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
import httpx
import redis

logger = logging.getLogger(__name__)

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
GLOBAL_PAUSE_KEY = "global_parsing_paused"


def _get_redis_client() -> redis.Redis:
    """Get a Redis client instance for global pause state."""
    return redis.from_url(REDIS_URL, decode_responses=True)


class ParsingQueueService:
    """Service for managing parsing queue and task control"""

    def __init__(self, db: AsyncSession, parser_url: str = "http://parser:8000"):
        self.db = db
        self.parser_url = parser_url

    async def sync_queue_statuses(self) -> int:
        """
        Synchronize parsing_queue statuses with raw_files statuses.

        Handles all terminal states:
        - raw_files.processing_status = 'failed'      → parsing_queue.status = 'failed'
        - raw_files.processing_status = 'extracted'   → parsing_queue.status = 'completed'
        - raw_files.processing_status = 'reprocessed' → parsing_queue.status = 'completed'

        Returns:
            Number of updated entries
        """
        sync_queue_query = """
            UPDATE parsing_queue pq
            SET status = CASE
                    WHEN rf.processing_status = 'failed' THEN 'failed'
                    ELSE 'completed'
                END,
                error_message = CASE
                    WHEN rf.processing_status = 'failed' THEN rf.error_message
                    ELSE NULL
                END,
                completed_at = NOW()
            FROM raw_files rf
            WHERE pq.raw_file_id = rf.id
              AND pq.status IN ('queued', 'processing')
              AND rf.processing_status IN ('failed', 'extracted', 'reprocessed')
            RETURNING pq.id
        """
        # Detect files stuck in 'reprocessing' with no active queue entry.
        # This happens when the Celery task crashes after the queue entry is
        # deleted but before raw_files.processing_status is updated.
        stuck_reprocessing_query = """
            UPDATE raw_files
            SET processing_status = 'failed',
                error_message = 'Задача повторной обработки зависла (нет записи в очереди). Перезапустите обработку вручную.',
                updated_at = NOW()
            WHERE processing_status = 'reprocessing'
              AND NOT EXISTS (
                  SELECT 1 FROM parsing_queue
                  WHERE raw_file_id = raw_files.id
                    AND status IN ('queued', 'processing', 'paused')
              )
              AND updated_at < NOW() - INTERVAL '2 minutes'
            RETURNING id
        """
        for attempt in range(3):
            try:
                # Use a savepoint so a failure here doesn't expire ORM objects
                # loaded in the outer transaction (e.g. current_user)
                async with self.db.begin_nested():
                    result = await self.db.execute(text(sync_queue_query))
                    updated = len(result.fetchall())

                    stuck_result = await self.db.execute(text(stuck_reprocessing_query))
                    stuck_rows = stuck_result.fetchall()
                    stuck = len(stuck_rows)

                if updated > 0:
                    logger.info(f"[SYNC] Fixed {updated} stale queue entries")
                if stuck > 0:
                    logger.warning(f"[SYNC] Marked {stuck} stuck reprocessing file(s) as failed: {[str(r[0]) for r in stuck_rows]}")
                if updated > 0 or stuck > 0:
                    await self.db.commit()
                return updated
            except Exception as e:
                is_deadlock = "deadlock" in str(e).lower() or "DeadlockDetected" in type(e).__name__
                if is_deadlock and attempt < 2:
                    wait = 0.1 * (2 ** attempt)
                    logger.warning(f"[SYNC] Deadlock on attempt {attempt + 1}, retrying in {wait}s")
                    await asyncio.sleep(wait)
                    continue
                logger.error(f"[SYNC] Error syncing queue statuses: {e}")
                return 0

    async def add_to_queue(
        self,
        raw_file_id: UUID,
        celery_task_id: str,
        priority: int = 100,
        metadata: Optional[Dict[str, Any]] = None
    ) -> Optional[Dict[str, Any]]:
        """
        Add file to parsing queue.

        Args:
            raw_file_id: File ID
            celery_task_id: Celery task ID
            priority: Priority (1 = highest, 100 = normal, 999 = lowest)
            metadata: Additional metadata (user_id, source, etc.)

        Returns:
            Queue entry dict or None
        """
        query = """
            INSERT INTO parsing_queue (
                raw_file_id, celery_task_id, priority, status, metadata
            )
            VALUES (:file_id, :task_id, :priority, 'queued', :metadata)
            RETURNING *
        """

        import json
        metadata_json = json.dumps(metadata) if metadata else None
        params = {
            "file_id": str(raw_file_id),
            "task_id": celery_task_id,
            "priority": priority,
            "metadata": metadata_json
        }

        import random as _random
        max_retries = 7
        for attempt in range(max_retries):
            try:
                result = await self.db.execute(text(query), params)
                await self.db.commit()

                row = result.fetchone()
                if row:
                    entry = dict(row._mapping)
                    logger.info(f"Added file {raw_file_id} to queue with priority {priority}")
                    return entry

                return None

            except Exception as e:
                await self.db.rollback()
                is_deadlock = "DeadlockDetectedError" in type(e).__name__ or "deadlock" in str(e).lower()
                if is_deadlock and attempt < max_retries - 1:
                    # Exponential backoff with random jitter to reduce thundering herd
                    base = 0.05 * (2 ** attempt)
                    jitter = _random.uniform(0, base * 0.5)
                    wait = min(base + jitter, 2.0)
                    logger.warning(f"Deadlock on parsing_queue insert (attempt {attempt + 1}/{max_retries}), retrying in {wait:.3f}s")
                    await asyncio.sleep(wait)
                    continue
                logger.error(f"Error adding to queue: {e}", exc_info=True)
                raise

    async def get_queue(
        self,
        status: Optional[str] = None,
        limit: int = 100
    ) -> List[Dict[str, Any]]:
        """
        Get parsing queue with file information.

        Args:
            status: Filter by status (queued, processing, paused, etc.)
            limit: Maximum number of entries to return

        Returns:
            List of queue entries with file info
        """
        # Sync statuses before returning queue
        await self.sync_queue_statuses()

        where_clause = ""
        params = {"limit": limit}

        if status:
            where_clause = "WHERE status = :status"
            params["status"] = status

        query = f"""
            SELECT * FROM parsing_queue_with_files
            {where_clause}
            ORDER BY position NULLS LAST, priority ASC, queued_at ASC
            LIMIT :limit
        """

        result = await self.db.execute(text(query), params)
        queue = [dict(row._mapping) for row in result.fetchall()]

        logger.info(f"Retrieved {len(queue)} queue entries")
        return queue

    async def get_current_processing(self) -> Optional[Dict[str, Any]]:
        """
        Get the currently processing file.

        Returns:
            Dict with file info or None if no file is being processed
        """
        query = """
            SELECT * FROM parsing_queue_with_files
            WHERE status = 'processing'
            ORDER BY started_at ASC
            LIMIT 1
        """

        result = await self.db.execute(text(query))
        row = result.fetchone()

        if row:
            entry = dict(row._mapping)
            logger.info(f"Currently processing: {entry.get('file_name')}")
            return entry

        logger.debug("No file currently processing")
        return None

    async def get_queue_entry(
        self,
        raw_file_id: UUID
    ) -> Optional[Dict[str, Any]]:
        """
        Get queue entry for specific file.

        Args:
            raw_file_id: File ID

        Returns:
            Queue entry dict or None
        """
        query = """
            SELECT * FROM parsing_queue_with_files
            WHERE raw_file_id = :file_id
            ORDER BY queued_at DESC
            LIMIT 1
        """

        result = await self.db.execute(text(query), {"file_id": str(raw_file_id)})
        row = result.fetchone()

        if row:
            return dict(row._mapping)
        return None

    async def update_status(
        self,
        raw_file_id: UUID,
        status: str,
        error_message: Optional[str] = None
    ) -> bool:
        """
        Update queue entry status.

        Args:
            raw_file_id: File ID
            status: New status
            error_message: Error message if failed

        Returns:
            True if updated successfully
        """
        # Build timestamp field based on status
        timestamp_field = {
            'processing': 'started_at',
            'completed': 'completed_at',
            'paused': 'paused_at',
            'cancelled': 'cancelled_at',
            'failed': 'completed_at'
        }.get(status)

        timestamp_clause = f", {timestamp_field} = NOW()" if timestamp_field else ""
        error_clause = ", error_message = :error" if error_message else ""

        query = f"""
            UPDATE parsing_queue
            SET status = :status
                {timestamp_clause}
                {error_clause}
            WHERE raw_file_id = :file_id
            AND status != 'completed'
            AND status != 'cancelled'
        """

        params = {
            "file_id": str(raw_file_id),
            "status": status
        }

        if error_message:
            params["error"] = error_message

        try:
            result = await self.db.execute(text(query), params)
            await self.db.commit()

            if result.rowcount > 0:
                logger.info(f"Updated queue status for {raw_file_id}: {status}")
                return True

            return False

        except Exception as e:
            await self.db.rollback()
            logger.error(f"Error updating queue status: {e}", exc_info=True)
            raise

    async def pause_parsing(self, raw_file_id: UUID) -> Dict[str, Any]:
        """
        Pause file parsing.

        Args:
            raw_file_id: File ID

        Returns:
            Result dict with success status
        """
        try:
            # Get queue entry
            entry = await self.get_queue_entry(raw_file_id)

            if not entry:
                return {
                    "success": False,
                    "message": "File not found in queue"
                }

            if entry["status"] not in ["queued", "processing"]:
                return {
                    "success": False,
                    "message": f"Cannot pause: file is {entry['status']}"
                }

            celery_task_id = entry["celery_task_id"]

            # Revoke Celery task
            if celery_task_id:
                async with httpx.AsyncClient() as client:
                    try:
                        response = await client.post(
                            f"{self.parser_url}/tasks/{celery_task_id}/revoke",
                            timeout=10.0
                        )
                        logger.info(f"Revoked Celery task {celery_task_id}: {response.status_code}")
                    except Exception as e:
                        logger.warning(f"Failed to revoke Celery task: {e}")

            # Update status with pause_reason='manual'
            await self.update_status(raw_file_id, "paused")

            # Set pause_reason to 'manual'
            pause_reason_query = """
                UPDATE parsing_queue
                SET pause_reason = 'manual'
                WHERE raw_file_id = :file_id
                AND status = 'paused'
            """
            await self.db.execute(text(pause_reason_query), {"file_id": str(raw_file_id)})
            await self.db.commit()

            logger.info(f"Paused parsing for file {raw_file_id} (reason: manual)")

            return {
                "success": True,
                "file_id": str(raw_file_id),
                "status": "paused",
                "message": "Parsing paused successfully"
            }

        except Exception as e:
            logger.error(f"Error pausing parsing: {e}", exc_info=True)
            return {
                "success": False,
                "message": f"Error pausing parsing: {str(e)}"
            }

    async def cancel_parsing(self, raw_file_id: UUID) -> Dict[str, Any]:
        """
        Cancel file parsing.

        Args:
            raw_file_id: File ID

        Returns:
            Result dict with success status
        """
        try:
            # Get queue entry
            entry = await self.get_queue_entry(raw_file_id)

            if not entry:
                return {
                    "success": False,
                    "message": "File not found in queue"
                }

            if entry["status"] in ["completed", "cancelled"]:
                return {
                    "success": False,
                    "message": f"Cannot cancel: file is already {entry['status']}"
                }

            celery_task_id = entry["celery_task_id"]

            # Terminate Celery task
            if celery_task_id:
                async with httpx.AsyncClient() as client:
                    try:
                        response = await client.post(
                            f"{self.parser_url}/tasks/{celery_task_id}/revoke",
                            json={"terminate": True},
                            timeout=10.0
                        )
                        logger.info(f"Terminated Celery task {celery_task_id}: {response.status_code}")
                    except Exception as e:
                        logger.warning(f"Failed to terminate Celery task: {e}")

            # Update status
            await self.update_status(raw_file_id, "cancelled")

            logger.info(f"Cancelled parsing for file {raw_file_id}")

            return {
                "success": True,
                "file_id": str(raw_file_id),
                "status": "cancelled",
                "message": "Parsing cancelled successfully"
            }

        except Exception as e:
            logger.error(f"Error cancelling parsing: {e}", exc_info=True)
            return {
                "success": False,
                "message": f"Error cancelling parsing: {str(e)}"
            }

    async def resume_parsing(self, raw_file_id: UUID) -> Dict[str, Any]:
        """
        Resume paused file parsing.

        Args:
            raw_file_id: File ID

        Returns:
            Result dict with success status
        """
        try:
            # Get queue entry
            entry = await self.get_queue_entry(raw_file_id)

            if not entry:
                return {
                    "success": False,
                    "message": "File not found in queue"
                }

            if entry["status"] != "paused":
                return {
                    "success": False,
                    "message": f"Cannot resume: file is {entry['status']}, not paused"
                }

            # Trigger new parsing task via Parser API
            async with httpx.AsyncClient() as client:
                try:
                    response = await client.post(
                        f"{self.parser_url}/files/{raw_file_id}/resume",
                        timeout=60.0
                    )

                    if response.status_code == 200:
                        result = response.json()
                        new_task_id = result.get("task_id")

                        # Update queue entry with new task ID
                        update_query = """
                            UPDATE parsing_queue
                            SET status = 'queued',
                                celery_task_id = :task_id,
                                paused_at = NULL,
                                pause_reason = NULL
                            WHERE raw_file_id = :file_id
                        """

                        await self.db.execute(
                            text(update_query),
                            {"file_id": str(raw_file_id), "task_id": new_task_id}
                        )
                        await self.db.commit()

                        logger.info(f"Resumed parsing for file {raw_file_id}, new task: {new_task_id}")

                        return {
                            "success": True,
                            "file_id": str(raw_file_id),
                            "task_id": new_task_id,
                            "status": "queued",
                            "message": "Parsing resumed successfully"
                        }
                    else:
                        logger.error(f"Parser API error: {response.status_code} - {response.text}")
                        return {
                            "success": False,
                            "message": f"Parser API error: {response.text}"
                        }

                except httpx.RequestError as e:
                    logger.error(f"Failed to connect to Parser: {e}")
                    return {
                        "success": False,
                        "message": "Parser service unavailable"
                    }

        except Exception as e:
            logger.error(f"Error resuming parsing: {e}", exc_info=True)
            return {
                "success": False,
                "message": f"Error resuming parsing: {str(e)}"
            }

    async def update_priority(
        self,
        raw_file_id: UUID,
        priority: int
    ) -> Dict[str, Any]:
        """
        Update file parsing priority.

        Args:
            raw_file_id: File ID
            priority: New priority (1-999)

        Returns:
            Result dict with success status
        """
        try:
            # Validate priority
            if priority < 1 or priority > 999:
                return {
                    "success": False,
                    "message": "Priority must be between 1 and 999"
                }

            # Get queue entry
            entry = await self.get_queue_entry(raw_file_id)

            if not entry:
                return {
                    "success": False,
                    "message": "File not found in queue"
                }

            if entry["status"] not in ["queued"]:
                return {
                    "success": False,
                    "message": f"Cannot change priority: file is {entry['status']}"
                }

            # Update priority
            query = """
                UPDATE parsing_queue
                SET priority = :priority
                WHERE raw_file_id = :file_id
            """

            await self.db.execute(
                text(query),
                {"file_id": str(raw_file_id), "priority": priority}
            )
            await self.db.commit()

            # Get updated position
            updated_entry = await self.get_queue_entry(raw_file_id)

            logger.info(f"Updated priority for {raw_file_id}: {priority} (position: {updated_entry.get('position')})")

            return {
                "success": True,
                "file_id": str(raw_file_id),
                "priority": priority,
                "position": updated_entry.get("position"),
                "message": "Priority updated successfully"
            }

        except Exception as e:
            await self.db.rollback()
            logger.error(f"Error updating priority: {e}", exc_info=True)
            return {
                "success": False,
                "message": f"Error updating priority: {str(e)}"
            }

    async def move_to_position(
        self,
        raw_file_id: UUID,
        position: int
    ) -> Dict[str, Any]:
        """
        Move file to specific position in queue.

        Args:
            raw_file_id: File ID
            position: Target position (1 = first in queue)

        Returns:
            Result dict with success status
        """
        try:
            # Validate position
            if position < 1:
                return {
                    "success": False,
                    "message": "Position must be >= 1"
                }

            # Get queue entry
            entry = await self.get_queue_entry(raw_file_id)

            if not entry:
                return {
                    "success": False,
                    "message": "File not found in queue"
                }

            if entry["status"] not in ["queued"]:
                return {
                    "success": False,
                    "message": f"Cannot move: file is {entry['status']}"
                }

            current_position = entry.get("position")

            # If file already at this position, nothing to do
            if current_position == position:
                return {
                    "success": True,
                    "file_id": str(raw_file_id),
                    "position": position,
                    "message": "File is already at this position"
                }

            # Step 1: Clear current position (set to NULL temporarily)
            if current_position is not None:
                clear_query = """
                    UPDATE parsing_queue
                    SET position = NULL
                    WHERE raw_file_id = :file_id
                """
                await self.db.execute(text(clear_query), {"file_id": str(raw_file_id)})

            # Step 2: Shift other files to make room
            # If moving to position N, shift all files with position >= N
            shift_query = """
                UPDATE parsing_queue
                SET position = position + 1
                WHERE position >= :position
                AND status = 'queued'
                AND raw_file_id != :file_id
            """
            await self.db.execute(
                text(shift_query),
                {"position": position, "file_id": str(raw_file_id)}
            )

            # Step 3: Set target position
            set_query = """
                UPDATE parsing_queue
                SET position = :position
                WHERE raw_file_id = :file_id
            """
            await self.db.execute(
                text(set_query),
                {"file_id": str(raw_file_id), "position": position}
            )

            await self.db.commit()

            logger.info(f"Moved file {raw_file_id} to position {position}")

            return {
                "success": True,
                "file_id": str(raw_file_id),
                "position": position,
                "message": f"File moved to position {position}"
            }

        except Exception as e:
            await self.db.rollback()
            logger.error(f"Error moving file: {e}", exc_info=True)
            return {
                "success": False,
                "message": f"Error moving file: {str(e)}"
            }

    async def move_to_top(self, raw_file_id: UUID) -> Dict[str, Any]:
        """
        Move file to the top of the queue (position 1).

        Args:
            raw_file_id: File ID

        Returns:
            Result dict with success status
        """
        return await self.move_to_position(raw_file_id, 1)

    # ============================================================================
    # Global Pause/Resume
    # ============================================================================

    async def pause_all(self, paused_by: str = "admin") -> Dict[str, Any]:
        """
        Globally pause all parsing tasks.

        1. Set Redis flag `global_parsing_paused`
        2. Revoke all currently processing Celery tasks
        3. Set all processing/queued entries to paused with pause_reason='global'

        Args:
            paused_by: Username of the admin who initiated the pause

        Returns:
            Result dict with counts of paused tasks
        """
        try:
            # 1. Set Redis flag
            r = _get_redis_client()
            r.hset(GLOBAL_PAUSE_KEY, mapping={
                "paused": "true",
                "paused_by": paused_by,
                "paused_at": datetime.now(timezone.utc).isoformat()
            })
            logger.info(f"[GLOBAL_PAUSE] Redis flag set by {paused_by}")

            # 2. Get all processing tasks and revoke them
            processing_query = """
                SELECT raw_file_id, celery_task_id
                FROM parsing_queue
                WHERE status = 'processing'
            """
            result = await self.db.execute(text(processing_query))
            processing_entries = result.fetchall()

            revoked_count = 0
            for entry in processing_entries:
                celery_task_id = entry.celery_task_id
                if celery_task_id:
                    async with httpx.AsyncClient() as client:
                        try:
                            await client.post(
                                f"{self.parser_url}/tasks/{celery_task_id}/revoke",
                                timeout=10.0
                            )
                            revoked_count += 1
                            logger.info(f"[GLOBAL_PAUSE] Revoked task {celery_task_id}")
                        except Exception as e:
                            logger.warning(f"[GLOBAL_PAUSE] Failed to revoke task {celery_task_id}: {e}")

            # 3. Update all processing entries to paused
            pause_processing_query = """
                UPDATE parsing_queue
                SET status = 'paused',
                    paused_at = NOW(),
                    pause_reason = 'global'
                WHERE status = 'processing'
            """
            result = await self.db.execute(text(pause_processing_query))
            paused_processing = result.rowcount

            # 4. Update all queued entries to paused
            pause_queued_query = """
                UPDATE parsing_queue
                SET status = 'paused',
                    paused_at = NOW(),
                    pause_reason = 'global'
                WHERE status = 'queued'
            """
            result = await self.db.execute(text(pause_queued_query))
            paused_queued = result.rowcount

            await self.db.commit()

            total_paused = paused_processing + paused_queued
            logger.info(
                f"[GLOBAL_PAUSE] Paused {total_paused} tasks "
                f"({paused_processing} processing, {paused_queued} queued, "
                f"{revoked_count} Celery tasks revoked)"
            )

            return {
                "success": True,
                "paused_by": paused_by,
                "paused_processing": paused_processing,
                "paused_queued": paused_queued,
                "revoked_celery_tasks": revoked_count,
                "total_paused": total_paused,
                "message": f"Global pause activated. {total_paused} tasks paused."
            }

        except Exception as e:
            await self.db.rollback()
            logger.error(f"[GLOBAL_PAUSE] Error: {e}", exc_info=True)
            return {
                "success": False,
                "message": f"Error pausing all: {str(e)}"
            }

    async def resume_all(self) -> Dict[str, Any]:
        """
        Resume all globally paused parsing tasks.

        1. Clear Redis flag
        2. Resume only entries with pause_reason='global' (not 'manual')

        Returns:
            Result dict with counts of resumed tasks
        """
        try:
            # 1. Clear Redis flag
            r = _get_redis_client()
            r.delete(GLOBAL_PAUSE_KEY)
            logger.info("[GLOBAL_RESUME] Redis flag cleared")

            # 2. Get all globally paused entries
            get_paused_query = """
                SELECT raw_file_id, celery_task_id
                FROM parsing_queue
                WHERE status = 'paused' AND pause_reason = 'global'
            """
            result = await self.db.execute(text(get_paused_query))
            paused_entries = result.fetchall()

            if not paused_entries:
                return {
                    "success": True,
                    "resumed_count": 0,
                    "failed_count": 0,
                    "skipped_manual": 0,
                    "message": "No globally paused tasks to resume."
                }

            # 3. Count manually paused entries (for info)
            manual_count_query = """
                SELECT COUNT(*) as cnt
                FROM parsing_queue
                WHERE status = 'paused' AND pause_reason = 'manual'
            """
            result = await self.db.execute(text(manual_count_query))
            manual_count = result.scalar() or 0

            # 4. Bulk-resume via single HTTP request to parser (handles any queue size)
            resumed_count = 0
            failed_count = 0

            file_ids = [str(entry.raw_file_id) for entry in paused_entries]
            CHUNK_SIZE = 500  # Celery broker не перегружаем: по 500 задач за раз

            for chunk_start in range(0, len(file_ids), CHUNK_SIZE):
                chunk = file_ids[chunk_start:chunk_start + CHUNK_SIZE]
                try:
                    async with httpx.AsyncClient() as client:
                        response = await client.post(
                            f"{self.parser_url}/files/bulk-resume",
                            json={"file_ids": chunk},
                            timeout=120.0
                        )

                    if response.status_code != 200:
                        logger.error(f"[GLOBAL_RESUME] bulk-resume chunk error: {response.status_code} — {response.text}")
                        failed_count += len(chunk)
                        continue

                    data = response.json()
                    resumed_items: list = data.get("resumed", [])
                    failed_items: list = data.get("failed", [])
                    failed_count += len(failed_items)

                    # Bulk-update DB for this chunk
                    for item in resumed_items:
                        file_id = item["raw_file_id"]
                        task_id = item["task_id"]
                        try:
                            await self.db.execute(
                                text("""
                                    UPDATE parsing_queue
                                    SET status = 'queued',
                                        celery_task_id = :task_id,
                                        paused_at = NULL,
                                        pause_reason = NULL
                                    WHERE raw_file_id = :file_id
                                    AND status = 'paused'
                                    AND pause_reason = 'global'
                                """),
                                {"file_id": file_id, "task_id": task_id}
                            )
                            resumed_count += 1
                        except Exception as db_err:
                            logger.error(f"[GLOBAL_RESUME] DB update failed for {file_id}: {db_err}")
                            failed_count += 1

                    await self.db.commit()
                    logger.info(
                        f"[GLOBAL_RESUME] Chunk {chunk_start // CHUNK_SIZE + 1}: "
                        f"+{len(resumed_items)} resumed, {len(failed_items)} failed "
                        f"(total so far: {resumed_count}/{len(file_ids)})"
                    )

                except Exception as e:
                    failed_count += len(chunk)
                    logger.error(f"[GLOBAL_RESUME] Chunk {chunk_start // CHUNK_SIZE + 1} error: {e}")
                    await self.db.rollback()

            logger.info(
                f"[GLOBAL_RESUME] Resumed {resumed_count} tasks, "
                f"{failed_count} failed, {manual_count} manually paused (skipped)"
            )

            return {
                "success": True,
                "resumed_count": resumed_count,
                "failed_count": failed_count,
                "skipped_manual": manual_count,
                "message": f"Resumed {resumed_count} tasks. {manual_count} manually paused tasks were not affected."
            }

        except Exception as e:
            await self.db.rollback()
            logger.error(f"[GLOBAL_RESUME] Error: {e}", exc_info=True)
            return {
                "success": False,
                "message": f"Error resuming all: {str(e)}"
            }

    async def get_global_pause_status(self) -> Dict[str, Any]:
        """
        Get global pause status.

        Returns:
            Dict with is_paused flag and counts
        """
        try:
            # Check Redis flag
            r = _get_redis_client()
            pause_data = r.hgetall(GLOBAL_PAUSE_KEY)
            is_paused = pause_data.get("paused") == "true"

            # Get counts from DB
            counts_query = """
                SELECT
                    COUNT(*) FILTER (WHERE status = 'paused' AND pause_reason = 'global') as globally_paused,
                    COUNT(*) FILTER (WHERE status = 'paused' AND pause_reason = 'manual') as manually_paused,
                    COUNT(*) FILTER (WHERE status = 'queued') as queued,
                    COUNT(*) FILTER (WHERE status = 'processing') as processing
                FROM parsing_queue
            """
            result = await self.db.execute(text(counts_query))
            row = result.fetchone()

            return {
                "is_paused": is_paused,
                "paused_by": pause_data.get("paused_by") if is_paused else None,
                "paused_at": pause_data.get("paused_at") if is_paused else None,
                "globally_paused_count": row.globally_paused if row else 0,
                "manually_paused_count": row.manually_paused if row else 0,
                "queued_count": row.queued if row else 0,
                "processing_count": row.processing if row else 0,
            }

        except Exception as e:
            logger.error(f"[GLOBAL_STATUS] Error: {e}", exc_info=True)
            return {
                "is_paused": False,
                "error": str(e)
            }
