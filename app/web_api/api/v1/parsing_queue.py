"""
Parsing queue management endpoints.
Control file parsing: pause, resume, cancel, priority.
"""
import logging
from uuid import UUID
from typing import Optional, List, Any, Dict
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel, Field
from celery import Celery
from dependencies import get_db_session, get_current_active_user, get_current_admin_user
from models import WebUser
from services.parsing_queue_service import ParsingQueueService
from config import settings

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

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/parsing-queue", tags=["Parsing Queue"])


# ============================================================================
# Schemas
# ============================================================================

class CurrentFileResponse(BaseModel):
    """Currently processing file with progress"""
    raw_file_id: UUID
    file_name: str
    file_size: int
    progress_percent: int = Field(description="Progress 0-100%")
    processed_rows: int = Field(description="Number of rows processed")
    total_rows: Optional[int] = Field(default=None, description="Total rows (estimated)")
    started_at: Optional[str] = None
    celery_task_id: Optional[str] = None


class QueueEntryResponse(BaseModel):
    """Queue entry with file information"""
    id: int
    raw_file_id: UUID
    celery_task_id: Optional[str]
    status: str
    priority: int
    position: Optional[int]
    file_name: str
    file_description: Optional[str]
    file_size: int
    total_rows: Optional[int]
    extracted_entities: Optional[int]
    queued_at: str
    started_at: Optional[str] = None
    error_message: Optional[str] = None


class QueueListResponse(BaseModel):
    """List of queue entries"""
    total: int
    currently_processing: list[QueueEntryResponse]
    entries: list[QueueEntryResponse]


class PauseParsingRequest(BaseModel):
    """Request to pause parsing"""
    pass  # No additional fields needed


class PauseParsingResponse(BaseModel):
    """Response after pausing"""
    success: bool
    file_id: UUID
    status: str
    message: str


class ResumeParsingRequest(BaseModel):
    """Request to resume parsing"""
    pass


class ResumeParsingResponse(BaseModel):
    """Response after resuming"""
    success: bool
    file_id: UUID
    task_id: Optional[str]
    status: str
    message: str


class CancelParsingRequest(BaseModel):
    """Request to cancel parsing"""
    pass


class CancelParsingResponse(BaseModel):
    """Response after cancelling"""
    success: bool
    file_id: UUID
    status: str
    message: str


class UpdatePriorityRequest(BaseModel):
    """Request to update priority"""
    priority: int = Field(..., ge=1, le=999, description="Priority: 1=highest, 100=normal, 999=lowest")


class UpdatePriorityResponse(BaseModel):
    """Response after priority update"""
    success: bool
    file_id: UUID
    priority: int
    position: Optional[int]
    message: str


class MoveToPositionRequest(BaseModel):
    """Request to move file to specific position"""
    position: int = Field(..., ge=1, description="Target position in queue (1 = first)")


class MoveToPositionResponse(BaseModel):
    """Response after moving file"""
    success: bool
    file_id: UUID
    position: int
    message: str


# Global pause/resume schemas
class GlobalPauseResponse(BaseModel):
    """Response after global pause"""
    success: bool
    paused_by: Optional[str] = None
    paused_processing: int = 0
    paused_queued: int = 0
    revoked_celery_tasks: int = 0
    total_paused: int = 0
    message: str


class GlobalResumeResponse(BaseModel):
    """Response after global resume"""
    success: bool
    resumed_count: int = 0
    failed_count: int = 0
    skipped_manual: int = 0
    message: str


class GlobalStatusResponse(BaseModel):
    """Global pause status"""
    is_paused: bool
    paused_by: Optional[str] = None
    paused_at: Optional[str] = None
    globally_paused_count: int = 0
    manually_paused_count: int = 0
    queued_count: int = 0
    processing_count: int = 0


class CeleryTaskEntry(BaseModel):
    """Single Celery task entry"""
    task_id: str
    name: str
    state: str = Field(description="active | reserved | scheduled")
    worker: str
    kwargs: Dict[str, Any] = Field(default_factory=dict)
    time_start: Optional[float] = Field(default=None, description="Unix timestamp when task started (active only)")
    eta: Optional[str] = Field(default=None, description="Scheduled ETA (scheduled only)")


class CeleryQueueResponse(BaseModel):
    """All tasks currently in Celery across all workers"""
    active: List[CeleryTaskEntry] = Field(default_factory=list, description="Currently executing tasks")
    reserved: List[CeleryTaskEntry] = Field(default_factory=list, description="Waiting to be picked up by a worker")
    scheduled: List[CeleryTaskEntry] = Field(default_factory=list, description="Tasks with countdown/eta")
    total: int
    workers_online: List[str]


# ============================================================================
# Endpoints
# ============================================================================

# --- Global pause/resume (MUST be before {file_id} routes) ---

@router.post(
    "/pause-all",
    response_model=GlobalPauseResponse,
    summary="Pause all parsing (admin only)",
    description="Globally pause all current and queued parsing tasks."
)
async def pause_all_parsing(
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Globally pause all parsing tasks.

    - Revokes all currently processing Celery tasks
    - Sets all processing and queued entries to 'paused' with pause_reason='global'
    - Sets Redis flag to prevent new tasks from starting

    Admin only.
    """
    service = ParsingQueueService(db, parser_url=settings.parser_url)

    try:
        result = await service.pause_all(paused_by=current_user.username)

        if not result["success"]:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=result["message"]
            )

        logger.info(f"Admin {current_user.username} activated global pause")
        return GlobalPauseResponse(**result)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error in pause-all: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to pause all parsing"
        )


@router.post(
    "/resume-all",
    response_model=GlobalResumeResponse,
    summary="Resume all globally paused parsing (admin only)",
    description="Resume all parsing tasks that were paused by global pause. Manually paused tasks are not affected."
)
async def resume_all_parsing(
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Resume all globally paused parsing tasks.

    - Only resumes tasks with pause_reason='global'
    - Tasks paused manually (pause_reason='manual') are NOT affected
    - Clears the Redis global pause flag

    Admin only.
    """
    service = ParsingQueueService(db, parser_url=settings.parser_url)

    try:
        result = await service.resume_all()

        if not result["success"]:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=result["message"]
            )

        logger.info(f"Admin {current_user.username} deactivated global pause")
        return GlobalResumeResponse(**result)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error in resume-all: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to resume all parsing"
        )


@router.get(
    "/global-status",
    response_model=GlobalStatusResponse,
    summary="Get global pause status (admin only)",
    description="Check if global parsing pause is active and get counts."
)
async def get_global_pause_status(
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get the current global pause status.

    Returns:
        - is_paused: whether global pause is active
        - paused_by: who activated it
        - paused_at: when it was activated
        - Counts of globally/manually paused, queued, and processing tasks

    Admin only.
    """
    service = ParsingQueueService(db, parser_url=settings.parser_url)

    try:
        result = await service.get_global_pause_status()
        return GlobalStatusResponse(**result)

    except Exception as e:
        logger.error(f"Error getting global status: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to get global pause status"
        )


# --- Per-file endpoints ---

@router.get(
    "/current",
    response_model=Optional[CurrentFileResponse],
    summary="Get currently processing file",
    description="Get the file currently being parsed with progress information."
)
async def get_current_file(
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get the file currently being parsed.

    Returns:
        - File name and ID
        - Progress percentage (0-100)
        - Processed rows count
        - Total rows (estimated)
        - Start time

    Returns null if no file is currently being processed.
    """
    is_admin = current_user.role.value == "admin"
    service = ParsingQueueService(db, parser_url=settings.parser_url)

    try:
        current = await service.get_current_processing()

        if not current:
            return None

        # Filter by user if not admin
        if not is_admin:
            if current.get("uploaded_by_user_id") != current_user.id:
                return None

        # Calculate progress
        processed = current.get("extracted_entities") or 0
        total = current.get("total_rows")
        progress = 0
        if total and total > 0:
            progress = min(int((processed / total) * 100), 99)  # Cap at 99% until complete

        return CurrentFileResponse(
            raw_file_id=current["raw_file_id"],
            file_name=current["file_name"],
            file_size=current["file_size"],
            progress_percent=progress,
            processed_rows=processed,
            total_rows=total,
            started_at=current["started_at"].isoformat() if current.get("started_at") else None,
            celery_task_id=current.get("celery_task_id")
        )

    except Exception as e:
        logger.error(f"Error getting current file: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to get current file"
        )


@router.get(
    "",
    response_model=QueueListResponse,
    summary="Get parsing queue",
    description="Get list of files in parsing queue with their statuses and positions."
)
async def get_parsing_queue(
    status_filter: Optional[str] = Query(None, alias="status", description="Filter by status: queued, processing, paused, completed, failed, cancelled"),
    limit: int = Query(100, ge=1, le=1000, description="Maximum entries to return"),
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get parsing queue.

    - **status**: Optional filter (queued, processing, paused, etc.)
    - **limit**: Max entries (default: 100)

    Admin sees all files, users see only their files.
    """
    is_admin = current_user.role.value == "admin"
    username = current_user.username
    user_id = current_user.id
    service = ParsingQueueService(db, parser_url=settings.parser_url)

    try:
        entries = await service.get_queue(status=status_filter, limit=limit)

        # Filter by user if not admin
        if not is_admin:
            entries = [e for e in entries if e.get("uploaded_by_user_id") == user_id]

        # Convert to response model and separate by status
        currently_processing = []
        queue_entries = []
        for entry in entries:
            try:
                queue_entry = QueueEntryResponse(
                    id=entry["id"],
                    raw_file_id=entry["raw_file_id"],
                    celery_task_id=entry["celery_task_id"],
                    status=entry["status"],
                    priority=entry["priority"],
                    position=entry.get("position"),
                    file_name=entry["file_name"],
                    file_description=entry.get("file_description"),
                    file_size=entry["file_size"],
                    total_rows=entry.get("total_rows"),
                    extracted_entities=entry.get("extracted_entities"),
                    queued_at=entry["queued_at"].isoformat() if entry.get("queued_at") else None,
                    started_at=entry["started_at"].isoformat() if entry.get("started_at") else None,
                    error_message=entry.get("error_message")
                )
                # Separate processing entries from queue
                if entry["status"] == "processing":
                    currently_processing.append(queue_entry)
                else:
                    queue_entries.append(queue_entry)
            except Exception as e:
                logger.warning(f"Skipping invalid queue entry: {e}")
                continue

        total_count = len(currently_processing) + len(queue_entries)
        logger.info(f"User {username} retrieved {total_count} queue entries ({len(currently_processing)} processing)")

        return QueueListResponse(
            total=total_count,
            currently_processing=currently_processing,
            entries=queue_entries
        )

    except Exception as e:
        logger.error(f"Error retrieving queue: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve parsing queue"
        )


@router.post(
    "/{file_id}/pause",
    response_model=PauseParsingResponse,
    summary="Pause file parsing",
    description="Pause parsing of a specific file."
)
async def pause_file_parsing(
    file_id: UUID,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Pause file parsing.

    - **file_id**: UUID of the file

    Revokes the Celery task and updates status to 'paused'.
    Only owner or admin can pause.
    """
    service = ParsingQueueService(db, parser_url=settings.parser_url)

    try:
        # Check permissions
        entry = await service.get_queue_entry(file_id)

        if not entry:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="File not found in queue"
            )

        if current_user.role.value != "admin":
            if entry.get("uploaded_by_user_id") != current_user.id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to pause this file"
                )

        # Pause
        result = await service.pause_parsing(file_id)

        if not result["success"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=result["message"]
            )

        logger.info(f"User {current_user.username} paused parsing for file {file_id}")

        return PauseParsingResponse(**result)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error pausing parsing: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to pause parsing"
        )


@router.post(
    "/{file_id}/resume",
    response_model=ResumeParsingResponse,
    summary="Resume file parsing",
    description="Resume parsing of a paused file."
)
async def resume_file_parsing(
    file_id: UUID,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Resume file parsing.

    - **file_id**: UUID of the file

    Triggers a new parsing task for the paused file.
    Only owner or admin can resume.
    """
    service = ParsingQueueService(db, parser_url=settings.parser_url)

    try:
        # Check permissions
        entry = await service.get_queue_entry(file_id)

        if not entry:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="File not found in queue"
            )

        if current_user.role.value != "admin":
            if entry.get("uploaded_by_user_id") != current_user.id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to resume this file"
                )

        # Resume
        result = await service.resume_parsing(file_id)

        if not result["success"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=result["message"]
            )

        logger.info(f"User {current_user.username} resumed parsing for file {file_id}")

        return ResumeParsingResponse(**result)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error resuming parsing: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to resume parsing"
        )


@router.post(
    "/{file_id}/cancel",
    response_model=CancelParsingResponse,
    summary="Cancel file parsing",
    description="Cancel parsing of a file (queued or processing)."
)
async def cancel_file_parsing(
    file_id: UUID,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Cancel file parsing.

    - **file_id**: UUID of the file

    Terminates the Celery task and updates status to 'cancelled'.
    Only owner or admin can cancel.
    """
    service = ParsingQueueService(db, parser_url=settings.parser_url)

    try:
        # Check permissions
        entry = await service.get_queue_entry(file_id)

        if not entry:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="File not found in queue"
            )

        if current_user.role.value != "admin":
            if entry.get("uploaded_by_user_id") != current_user.id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to cancel this file"
                )

        # Cancel
        result = await service.cancel_parsing(file_id)

        if not result["success"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=result["message"]
            )

        logger.info(f"User {current_user.username} cancelled parsing for file {file_id}")

        return CancelParsingResponse(**result)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error cancelling parsing: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to cancel parsing"
        )


@router.patch(
    "/{file_id}/priority",
    response_model=UpdatePriorityResponse,
    summary="Update parsing priority",
    description="Change priority of a queued file (1=highest, 100=normal, 999=lowest)."
)
async def update_file_priority(
    file_id: UUID,
    request: UpdatePriorityRequest,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Update file parsing priority.

    - **file_id**: UUID of the file
    - **priority**: New priority (1-999)

    Lower numbers = higher priority.
    Only works for queued files.
    Only owner or admin can change priority.
    """
    service = ParsingQueueService(db, parser_url=settings.parser_url)

    try:
        # Check permissions
        entry = await service.get_queue_entry(file_id)

        if not entry:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="File not found in queue"
            )

        if current_user.role.value != "admin":
            if entry.get("uploaded_by_user_id") != current_user.id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to change priority for this file"
                )

        # Update priority
        result = await service.update_priority(file_id, request.priority)

        if not result["success"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=result["message"]
            )

        logger.info(f"User {current_user.username} updated priority for file {file_id}: {request.priority}")

        return UpdatePriorityResponse(**result)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating priority: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update priority"
        )


@router.patch(
    "/{file_id}/position",
    response_model=MoveToPositionResponse,
    summary="Move file to specific position",
    description="Move a queued file to a specific position in the queue (1 = first)."
)
async def move_file_to_position(
    file_id: UUID,
    request: MoveToPositionRequest,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Move file to specific position in queue.

    - **file_id**: UUID of the file
    - **position**: Target position (1 = first in queue)

    Files with explicit position are processed before files without position.
    Only works for queued files.
    Only owner or admin can move files.
    """
    service = ParsingQueueService(db, parser_url=settings.parser_url)

    try:
        # Check permissions
        entry = await service.get_queue_entry(file_id)

        if not entry:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="File not found in queue"
            )

        if current_user.role.value != "admin":
            if entry.get("uploaded_by_user_id") != current_user.id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to move this file"
                )

        # Move to position
        result = await service.move_to_position(file_id, request.position)

        if not result["success"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=result["message"]
            )

        logger.info(f"User {current_user.username} moved file {file_id} to position {request.position}")

        return MoveToPositionResponse(**result)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error moving file: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to move file"
        )


@router.post(
    "/{file_id}/move-to-top",
    response_model=MoveToPositionResponse,
    summary="Move file to top of queue",
    description="Move a queued file to the first position in the queue."
)
async def move_file_to_top(
    file_id: UUID,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Move file to the top of the queue (position 1).

    - **file_id**: UUID of the file

    This file will be processed first among all queued files.
    Only works for queued files.
    Only owner or admin can move files.
    """
    service = ParsingQueueService(db, parser_url=settings.parser_url)

    try:
        # Check permissions
        entry = await service.get_queue_entry(file_id)

        if not entry:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="File not found in queue"
            )

        if current_user.role.value != "admin":
            if entry.get("uploaded_by_user_id") != current_user.id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to move this file"
                )

        # Move to top
        result = await service.move_to_top(file_id)

        if not result["success"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=result["message"]
            )

        logger.info(f"User {current_user.username} moved file {file_id} to top of queue")

        return MoveToPositionResponse(**result)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error moving file to top: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to move file to top"
        )


@router.get(
    "/celery-queue",
    response_model=CeleryQueueResponse,
    summary="Get full Celery queue (admin only)",
    description=(
        "Returns all tasks currently in Celery across all workers: "
        "active (running), reserved (waiting for a worker slot), and scheduled (countdown/eta). "
        "Covers ALL task types: parse_file_task, extract_entities_task, correct_file_task, "
        "rename_file_column_task, merge_dataset_task, etc."
    ),
)
async def get_celery_queue(
    current_user: WebUser = Depends(get_current_admin_user),
):
    """
    Inspect the live Celery queue. Admin only.

    Returns tasks grouped by state:
    - **active**: currently executing on a worker
    - **reserved**: reserved by a worker, waiting for the current task to finish
    - **scheduled**: queued with a countdown / ETA

    Includes task name and kwargs so you can see which file/operation is being processed.
    """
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
                    # scheduled tasks are wrapped in {"eta": ..., "priority": ..., "request": {...}}
                    if state == "scheduled":
                        eta = t.get("eta")
                        t = t.get("request", t)
                    else:
                        eta = None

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
