"""
Redis-based progress cache for correction tasks.
Tracks progress for correct_file_task and rename_file_column_task.

Key format: correction_progress:{task_id}
Fields: total_docs, processed_docs, updated_docs, failed_docs,
        status, started_at, raw_file_id, operation
"""
import os
import logging
import redis
from typing import Optional, Dict, Any

logger = logging.getLogger(__name__)

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
CORRECTION_PROGRESS_KEY_PREFIX = "correction_progress:"
CORRECTION_PROGRESS_TTL = 3600 * 6  # 6 hours


def _get_redis_client() -> redis.Redis:
    return redis.from_url(REDIS_URL, decode_responses=True)


def set_correction_progress(
    task_id: str,
    total_docs: int = 0,
    processed_docs: int = 0,
    updated_docs: int = 0,
    failed_docs: int = 0,
    status: str = "processing",
    started_at: Optional[str] = None,
    raw_file_id: Optional[str] = None,
    operation: Optional[str] = None,
) -> bool:
    """
    Set or update correction task progress in Redis.

    Args:
        task_id: Celery task ID
        total_docs: Total documents to process
        processed_docs: Documents processed so far
        updated_docs: Documents successfully updated
        failed_docs: Documents that failed to update
        status: processing | completed | failed
        started_at: ISO timestamp when task started
        raw_file_id: UUID of the source file
        operation: 'correct' or 'rename_column'

    Returns:
        True if successful, False on Redis error
    """
    try:
        client = _get_redis_client()
        key = f"{CORRECTION_PROGRESS_KEY_PREFIX}{task_id}"

        data: Dict[str, Any] = {
            "total_docs": total_docs,
            "processed_docs": processed_docs,
            "updated_docs": updated_docs,
            "failed_docs": failed_docs,
            "status": status,
        }
        if started_at:
            data["started_at"] = started_at
        if raw_file_id:
            data["raw_file_id"] = raw_file_id
        if operation:
            data["operation"] = operation

        client.hset(key, mapping=data)
        client.expire(key, CORRECTION_PROGRESS_TTL)
        return True

    except Exception as e:
        logger.warning(f"[CORRECTION_PROGRESS] Failed to set progress for task {task_id}: {e}")
        return False


def get_correction_progress(task_id: str) -> Optional[Dict[str, Any]]:
    """
    Get correction task progress from Redis.

    Args:
        task_id: Celery task ID

    Returns:
        Dict with progress data or None if not found
    """
    try:
        client = _get_redis_client()
        key = f"{CORRECTION_PROGRESS_KEY_PREFIX}{task_id}"

        data = client.hgetall(key)
        if not data:
            return None

        result: Dict[str, Any] = {}
        for field in ("total_docs", "processed_docs", "updated_docs", "failed_docs"):
            if field in data:
                try:
                    result[field] = int(data[field])
                except (ValueError, TypeError):
                    result[field] = 0

        for field in ("status", "started_at", "raw_file_id", "operation"):
            if field in data:
                result[field] = data[field]

        # Compute progress_pct
        total = result.get("total_docs", 0)
        processed = result.get("processed_docs", 0)
        result["progress_pct"] = round(processed / total * 100, 1) if total > 0 else 0

        return result

    except Exception as e:
        logger.warning(f"[CORRECTION_PROGRESS] Failed to get progress for task {task_id}: {e}")
        return None


def delete_correction_progress(task_id: str) -> bool:
    """
    Delete correction progress from Redis after task completes.

    Args:
        task_id: Celery task ID

    Returns:
        True if successful, False on error
    """
    try:
        client = _get_redis_client()
        key = f"{CORRECTION_PROGRESS_KEY_PREFIX}{task_id}"
        client.delete(key)
        return True

    except Exception as e:
        logger.warning(f"[CORRECTION_PROGRESS] Failed to delete progress for task {task_id}: {e}")
        return False
