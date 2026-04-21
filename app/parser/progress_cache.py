"""
Redis-based progress cache for file parsing.
Stores intermediate progress (total_rows, extracted_entities) in Redis
to avoid frequent PostgreSQL writes during parsing.
"""
import os
import logging
import redis
from typing import Optional, Dict, Any

logger = logging.getLogger(__name__)

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
PROGRESS_KEY_PREFIX = "file_progress:"
PROGRESS_TTL = 3600  # 1 hour


def _get_redis_client() -> redis.Redis:
    """Get a Redis client instance."""
    return redis.from_url(REDIS_URL, decode_responses=True)


def set_progress(
    file_id: str,
    total_rows: int = 0,
    extracted_entities: int = 0,
    status: str = "extracting",
    started_at: Optional[str] = None,
    estimated_total: Optional[int] = None,
) -> bool:
    """
    Set parsing progress in Redis.

    Args:
        file_id: UUID of the file being parsed
        total_rows: Total number of rows (exact for small files, estimated for large)
        extracted_entities: Number of rows processed so far
        status: Current status (extracting)
        started_at: ISO timestamp when parsing started
        estimated_total: Estimated total rows for large files (extrapolated)

    Returns:
        True if successful, False otherwise
    """
    try:
        client = _get_redis_client()
        key = f"{PROGRESS_KEY_PREFIX}{file_id}"

        data: Dict[str, Any] = {
            "total_rows": total_rows,
            "extracted_entities": extracted_entities,
            "status": status,
        }
        if started_at:
            data["started_at"] = started_at
        if estimated_total is not None:
            data["estimated_total"] = estimated_total

        client.hset(key, mapping=data)
        client.expire(key, PROGRESS_TTL)
        return True

    except Exception as e:
        logger.warning(f"[PROGRESS_CACHE] Failed to set progress for {file_id}: {e}")
        return False


def get_progress(file_id: str) -> Optional[Dict[str, Any]]:
    """
    Get parsing progress from Redis.

    Args:
        file_id: UUID of the file

    Returns:
        Dict with progress data or None if not found/error
    """
    try:
        client = _get_redis_client()
        key = f"{PROGRESS_KEY_PREFIX}{file_id}"

        data = client.hgetall(key)
        if not data:
            return None

        result: Dict[str, Any] = {}
        for field in ("total_rows", "extracted_entities", "estimated_total"):
            if field in data:
                try:
                    result[field] = int(data[field])
                except (ValueError, TypeError):
                    result[field] = 0
        if "status" in data:
            result["status"] = data["status"]
        if "started_at" in data:
            result["started_at"] = data["started_at"]

        return result

    except Exception as e:
        logger.warning(f"[PROGRESS_CACHE] Failed to get progress for {file_id}: {e}")
        return None


def delete_progress(file_id: str) -> bool:
    """
    Delete parsing progress from Redis (called after parsing completes).

    Args:
        file_id: UUID of the file

    Returns:
        True if successful, False otherwise
    """
    try:
        client = _get_redis_client()
        key = f"{PROGRESS_KEY_PREFIX}{file_id}"
        client.delete(key)
        return True

    except Exception as e:
        logger.warning(f"[PROGRESS_CACHE] Failed to delete progress for {file_id}: {e}")
        return False
