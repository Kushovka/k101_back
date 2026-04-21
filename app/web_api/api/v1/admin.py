"""
Admin-only endpoints.
System-level operations not tied to a specific domain.
"""
import logging
from typing import Optional, List, Any, Dict

from celery import Celery
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from config import settings
from dependencies import get_current_admin_user
from models import WebUser

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin", tags=["Admin"])

celery_app = Celery(
    "web_api_client",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
)
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
)


# ============================================================================
# Schemas
# ============================================================================

class CeleryTaskEntry(BaseModel):
    task_id: str
    name: str
    state: str = Field(description="active | reserved | scheduled")
    worker: str
    kwargs: Dict[str, Any] = Field(default_factory=dict)
    time_start: Optional[float] = Field(default=None, description="Unix timestamp when task started (active only)")
    eta: Optional[str] = Field(default=None, description="Scheduled ETA (scheduled only)")


class CeleryQueueResponse(BaseModel):
    active: List[CeleryTaskEntry] = Field(default_factory=list, description="Currently executing tasks")
    reserved: List[CeleryTaskEntry] = Field(default_factory=list, description="Waiting to be picked up by a worker")
    scheduled: List[CeleryTaskEntry] = Field(default_factory=list, description="Tasks with countdown/eta")
    total: int
    workers_online: List[str]


# ============================================================================
# Endpoints
# ============================================================================

@router.get(
    "/queue",
    response_model=CeleryQueueResponse,
    summary="Get all Celery tasks (admin only)",
    description=(
        "Returns every task currently in Celery across all workers: "
        "active (running), reserved (waiting for a worker slot), scheduled (countdown/eta). "
        "Covers all task types: parse_file_task, extract_entities_task, correct_file_task, "
        "rename_file_column_task, merge_dataset_task, etc."
    ),
)
async def get_celery_queue(
    current_user: WebUser = Depends(get_current_admin_user),
):
    try:
        inspect = celery_app.control.inspect(timeout=3.0)

        active_raw = inspect.active() or {}
        reserved_raw = inspect.reserved() or {}
        scheduled_raw = inspect.scheduled() or {}

        workers_online = list(
            set(active_raw.keys()) | set(reserved_raw.keys()) | set(scheduled_raw.keys())
        )

        def _parse_tasks(raw: dict, state: str) -> List[CeleryTaskEntry]:
            entries: List[CeleryTaskEntry] = []
            for worker, tasks in raw.items():
                for t in tasks:
                    eta = None
                    if state == "scheduled":
                        eta = t.get("eta")
                        t = t.get("request", t)
                    entries.append(CeleryTaskEntry(
                        task_id=t.get("id", ""),
                        name=t.get("name", "unknown"),
                        state=state,
                        worker=worker,
                        kwargs=t.get("kwargs") or {},
                        time_start=t.get("time_start"),
                        eta=eta,
                    ))
            return entries

        active = _parse_tasks(active_raw, "active")
        reserved = _parse_tasks(reserved_raw, "reserved")
        scheduled = _parse_tasks(scheduled_raw, "scheduled")

        logger.info(
            f"Admin {current_user.username} inspected Celery queue: "
            f"{len(active)} active, {len(reserved)} reserved, {len(scheduled)} scheduled"
        )

        return CeleryQueueResponse(
            active=active,
            reserved=reserved,
            scheduled=scheduled,
            total=len(active) + len(reserved) + len(scheduled),
            workers_online=workers_online,
        )

    except Exception as e:
        logger.error(f"Error inspecting Celery queue: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to inspect Celery queue",
        )
