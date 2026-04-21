"""
Redis-based progress cache reader for web_api.
Reads intermediate parsing progress stored by the parser/celery worker.
"""
import logging
from typing import Optional, Dict, Any
import redis

from config import settings

logger = logging.getLogger(__name__)

PROGRESS_KEY_PREFIX = "file_progress:"


def _get_redis_client() -> redis.Redis:
    """Get a Redis client instance."""
    return redis.from_url(settings.redis_url, decode_responses=True)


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
