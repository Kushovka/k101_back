"""
Disk cache for generated dossier files.
Files are stored by entity_id+format and kept for 30 days after last download.
"""
import os
import time
import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

CACHE_TTL_DAYS = 30
SUPPORTED_FORMATS = ("pdf", "txt", "docx")


def _cache_dir() -> Path:
    from config import settings
    return Path(settings.dossier_cache_dir)


def _cache_path(entity_id: str, fmt: str) -> Path:
    # entity_id is a sha1 hex string — safe to use directly
    safe_id = "".join(c for c in entity_id if c.isalnum() or c in "-_")
    return _cache_dir() / f"{safe_id}.{fmt}"


def get_cached(entity_id: str, fmt: str) -> Optional[bytes]:
    """
    Return cached file bytes if available, and update mtime to extend TTL.
    Returns None if not cached.
    """
    path = _cache_path(entity_id, fmt)
    if not path.exists():
        return None
    try:
        data = path.read_bytes()
        # Touch file to reset 30-day TTL
        os.utime(path, None)
        logger.info(f"[DOSSIER CACHE] Hit: {entity_id} ({fmt}), {len(data)} bytes")
        return data
    except Exception as e:
        logger.warning(f"[DOSSIER CACHE] Failed to read {path}: {e}")
        return None


def save_to_cache(entity_id: str, fmt: str, data: bytes) -> None:
    """Save generated dossier file to disk cache."""
    path = _cache_path(entity_id, fmt)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        logger.info(f"[DOSSIER CACHE] Saved: {entity_id} ({fmt}), {len(data)} bytes")
    except Exception as e:
        logger.warning(f"[DOSSIER CACHE] Failed to save dossier: {e}")


import json as _json


def save_person_data(entity_id: str, person_data: dict) -> None:
    """Cache person data (source_files, emails, phones, etc.) for export reuse."""
    path = _cache_path(entity_id, "person_data.json")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_json.dumps(person_data, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        logger.warning(f"[DOSSIER CACHE] Failed to save person_data for {entity_id}: {e}")


def get_person_data(entity_id: str) -> Optional[dict]:
    """Return cached person data dict, or None if not available."""
    path = _cache_path(entity_id, "person_data.json")
    if not path.exists():
        return None
    try:
        return _json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        logger.warning(f"[DOSSIER CACHE] Failed to read person_data for {entity_id}: {e}")
        return None


def save_text(entity_id: str, text: str) -> None:
    """Save dossier AI text alongside file cache (for history downloads)."""
    path = _cache_path(entity_id, "txt_dossier")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    except Exception as e:
        logger.warning(f"[DOSSIER CACHE] Failed to save text for {entity_id}: {e}")


def get_text(entity_id: str) -> Optional[str]:
    """Return cached dossier AI text, or None if not available."""
    path = _cache_path(entity_id, "txt_dossier")
    if not path.exists():
        return None
    try:
        return path.read_text(encoding="utf-8")
    except Exception as e:
        logger.warning(f"[DOSSIER CACHE] Failed to read text for {entity_id}: {e}")
        return None


def cleanup_expired() -> int:
    """
    Delete cached files not accessed for CACHE_TTL_DAYS.
    Returns number of deleted files.
    """
    cache_dir = _cache_dir()
    if not cache_dir.exists():
        return 0

    cutoff = time.time() - CACHE_TTL_DAYS * 86400
    deleted = 0
    for path in cache_dir.iterdir():
        if not path.is_file():
            continue
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
                deleted += 1
                logger.debug(f"[DOSSIER CACHE] Expired: {path.name}")
        except Exception as e:
            logger.warning(f"[DOSSIER CACHE] Failed to delete {path}: {e}")

    if deleted:
        logger.info(f"[DOSSIER CACHE] Cleanup: removed {deleted} expired file(s)")
    return deleted
