"""
Corrections endpoints: update, remap, delete fields in parsed_files documents.
"""
import logging
from uuid import UUID
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from celery import Celery

from config import settings
from dependencies import get_db_session, get_current_admin_user
from models import WebUser
from services import CorrectionService
from schemas import (
    FieldUpdateRequest,
    RemapRequest,
    BulkCorrectionRequest,
    CorrectionResponse,
    CascadeCorrectionResponse,
    BulkCorrectionResponse,
    RemapResponse,
    DeleteFieldResponse,
    CorrectionHistoryResponse,
    CorrectionHistoryItem,
    DocumentPreview,
    CorrectionTypeEnum,
    FileCorrectionRequest,
    FileCorrectionTaskResponse,
    FileColumnRenameRequest,
    TaskStatusResponse,
    AdditionalDataUpdateRequest,
    MainInfoUpdateRequest,
    CorrectionProgressResponse
)

# Create Celery client for sending tasks to parser worker
celery_app = Celery(
    "web_api_client",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend
)
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/corrections", tags=["Corrections"])


@router.get(
    "/history",
    response_model=CorrectionHistoryResponse,
    summary="Get correction history",
    description="Get history of corrections with optional filters."
)
async def get_correction_history(
    doc_id: Optional[str] = Query(None, description="Filter by document ID"),
    raw_file_id: Optional[UUID] = Query(None, description="Filter by source file"),
    user_id: Optional[int] = Query(None, description="Filter by user who made corrections"),
    correction_type: Optional[CorrectionTypeEnum] = Query(None, description="Filter by type"),
    page: int = Query(1, ge=1, description="Page number"),
    page_size: int = Query(20, ge=1, le=100, description="Items per page"),
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    if current_user.role.value != "admin" and user_id != current_user.id:
        user_id = current_user.id

    correction_service = CorrectionService(db)

    try:
        total, items = await correction_service.get_correction_history(
            doc_id=doc_id,
            raw_file_id=raw_file_id,
            user_id=user_id,
            correction_type=correction_type.value if correction_type else None,
            page=page,
            page_size=page_size
        )

        total_pages = (total + page_size - 1) // page_size

        return CorrectionHistoryResponse(
            total=total,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
            items=[CorrectionHistoryItem(**item) for item in items]
        )

    except Exception as e:
        logger.error(f"Error getting correction history: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to get correction history"
        )


@router.get(
    "/task/{task_id}",
    response_model=TaskStatusResponse,
    summary="Check correction task status",
    description="Check the status of an async file correction task."
)
async def get_task_status(
    task_id: str,
    current_user: WebUser = Depends(get_current_admin_user)
):
    try:
        result = celery_app.AsyncResult(task_id)

        response = TaskStatusResponse(
            task_id=task_id,
            status=result.status,
            result=None,
            error=None
        )

        if result.ready():
            if result.successful():
                response.result = result.result
            else:
                response.error = str(result.result) if result.result else "Unknown error"

        return response

    except Exception as e:
        logger.error(f"Error checking task status: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to check task status"
        )


@router.get(
    "/progress/{task_id}",
    response_model=CorrectionProgressResponse,
    summary="Get real-time correction task progress",
    description=(
        "Returns detailed progress for an async correction task (correct_file or rename_column). "
        "Data is read from Redis cache updated by the worker after each batch. "
        "Poll every 1-2 seconds while status is 'processing'."
    )
)
async def get_correction_progress(
    task_id: str,
    current_user: WebUser = Depends(get_current_admin_user)
):
    try:
        import os
        import redis as redis_lib

        redis_url = os.getenv("REDIS_URL", "redis://redis:6379/0")
        r = redis_lib.from_url(redis_url, decode_responses=True)
        key = f"correction_progress:{task_id}"
        data = r.hgetall(key)

        if not data:
            celery_result = celery_app.AsyncResult(task_id)
            celery_status = celery_result.status.lower()

            if celery_status == "pending":
                return CorrectionProgressResponse(
                    task_id=task_id,
                    status="pending",
                    total_docs=0,
                    processed_docs=0,
                    updated_docs=0,
                    failed_docs=0,
                    progress_pct=0.0
                )

            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=(
                    f"No progress data found for task {task_id}. "
                    "Task may not have started yet or progress data has expired (6h TTL)."
                )
            )

        def _int(v, default=0):
            try:
                return int(v)
            except (TypeError, ValueError):
                return default

        total = _int(data.get("total_docs"))
        processed = _int(data.get("processed_docs"))
        progress_pct = round(processed / total * 100, 1) if total > 0 else 0.0

        return CorrectionProgressResponse(
            task_id=task_id,
            status=data.get("status", "processing"),
            operation=data.get("operation"),
            raw_file_id=data.get("raw_file_id"),
            total_docs=total,
            processed_docs=processed,
            updated_docs=_int(data.get("updated_docs")),
            failed_docs=_int(data.get("failed_docs")),
            progress_pct=progress_pct,
            started_at=data.get("started_at")
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting correction progress for task {task_id}: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to get correction progress"
        )


@router.get(
    "/{doc_id}",
    response_model=DocumentPreview,
    summary="Get document preview",
    description="Get current data of a document before making corrections."
)
async def get_document_preview(
    doc_id: str,
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get document preview showing current data.

    - **doc_id**: Document ID in OpenSearch

    Returns document data for review before correction.
    """
    correction_service = CorrectionService(db)

    try:
        document = await correction_service.get_document(doc_id)

        if not document:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Document not found: {doc_id}"
            )

        logger.info(f"User {current_user.username} previewed document: {doc_id}")

        return DocumentPreview(**document)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting document preview: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to get document preview"
        )


@router.patch(
    "/{doc_id}",
    response_model=CorrectionResponse,
    summary="Update document fields",
    description="Update one or more fields of a document in parsed_files."
)
async def update_document_fields(
    doc_id: str,
    request: FieldUpdateRequest,
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Update document fields.

    - **doc_id**: Document ID in OpenSearch
    - **field_updates**: Dict of fields to update {field_name: new_value}
    - **reason**: Optional reason for the correction

    Valid fields: first_name, last_name, middle_name, email, phone, age, gender,
    birthday, snils, ipn, address, city, additional_data.*

    Returns correction result with audit ID.
    """
    # Only admin or moderator can make corrections
    if current_user.role.value not in ["admin", "moderator"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators and moderators can make corrections"
        )

    correction_service = CorrectionService(db)

    try:
        # If apply_scope is "resource", get raw_file_id and queue Celery task
        if request.apply_scope == "resource":
            document = await correction_service.get_document(doc_id)
            if not document:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Document not found: {doc_id}"
                )

            raw_file_id = document.get("raw_file_id")
            if not raw_file_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Document has no raw_file_id, cannot apply to resource"
                )

            # Queue Celery task to update all documents from this file
            task = celery_app.send_task(
                "correct_file_task",
                kwargs={
                    "raw_file_id": str(raw_file_id),
                    "field_updates": request.field_updates,
                    "user_id": current_user.id,
                    "reason": request.reason
                }
            )

            logger.info(
                f"User {current_user.username} queued resource-level correction for "
                f"raw_file_id={raw_file_id} (from doc {doc_id}), task_id: {task.id}"
            )

            return CorrectionResponse(
                success=True,
                doc_id=doc_id,
                correction_id=0,
                updated_fields=list(request.field_updates.keys()),
                message=f"Resource-level correction queued (task_id: {task.id}). "
                        f"All documents from file {raw_file_id} will be updated."
            )

        # Default: single document update
        result = await correction_service.update_document_fields(
            doc_id=doc_id,
            field_updates=request.field_updates,
            user_id=current_user.id,
            reason=request.reason
        )

        if not result["success"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=result["message"]
            )

        logger.info(
            f"User {current_user.username} updated document {doc_id}: "
            f"{result['updated_fields']}"
        )

        return CorrectionResponse(**result)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating document: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update document"
        )

@router.patch(
    "/{doc_id}/additional-data",
    response_model=CorrectionResponse,
    summary="Update additional_data fields",
    description="Update additional_data fields with support for key renaming."
)
async def update_additional_data(
    doc_id: str,
    request: AdditionalDataUpdateRequest,
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Update additional_data fields with rename support.

    - **doc_id**: Document ID in OpenSearch
    - **updates**: List of {old_key, new_key?, new_value?}
    - **reason**: Optional reason

    Supports renaming keys (old key is removed, new key is created)
    and updating values simultaneously.
    """
    if current_user.role.value not in ["admin", "moderator"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators and moderators can make corrections"
        )

    correction_service = CorrectionService(db)

    try:
        updates = [
            {
                "old_key": u.old_key,
                "new_key": u.new_key,
                "new_value": u.new_value
            }
            for u in request.updates
        ]

        result = await correction_service.update_additional_data(
            doc_id=doc_id,
            updates=updates,
            user_id=current_user.id,
            reason=request.reason
        )

        if not result["success"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=result["message"]
            )

        logger.info(
            f"User {current_user.username} updated additional_data in document {doc_id}: "
            f"{result['updated_fields']}"
        )

        return CorrectionResponse(**result)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating additional_data: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update additional data"
        )


@router.patch(
    "/{doc_id}/main-info",
    response_model=CascadeCorrectionResponse,
    summary="Update main info fields (cascade)",
    description="Update main document fields (first_name, last_name, phone, etc.). "
                "Automatically propagates to all related documents of the same person."
)
async def update_main_info(
    doc_id: str,
    request: MainInfoUpdateRequest,
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Update main info fields of a document with cascade to related documents.

    - **doc_id**: Document ID in OpenSearch
    - **field_updates**: Dict of {field_name: new_value}
    - **reason**: Optional reason

    Valid fields: first_name, last_name, middle_name, email, phone,
    age, gender, birthday, snils, ipn, address, city.

    Automatically finds all documents belonging to the same person
    (by phone, email, snils, ipn) and updates them all.
    """
    if current_user.role.value not in ["admin", "moderator"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators and moderators can make corrections"
        )

    correction_service = CorrectionService(db)

    try:
        result = await correction_service.update_main_info(
            doc_id=doc_id,
            field_updates=request.field_updates,
            user_id=current_user.id,
            reason=request.reason
        )

        if not result["success"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=result["message"]
            )

        logger.info(
            f"User {current_user.username} updated main info in document {doc_id}: "
            f"{result['updated_fields']} (total: {result['total_updated']} docs)"
        )

        return CascadeCorrectionResponse(**result)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating main info: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update main info"
        )


@router.post(
    "/{doc_id}/remap",
    response_model=RemapResponse,
    summary="Remap fields from additional_data",
    description="Move data from additional_data to main fields."
)
async def remap_document_fields(
    doc_id: str,
    request: RemapRequest,
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Remap fields from additional_data to main fields.

    - **doc_id**: Document ID
    - **remappings**: List of {from_field, to_field} mappings
    - **reason**: Optional reason

    Example: Move additional_data.telefon to phone field.
    """
    # Only admin or moderator can make corrections
    if current_user.role.value not in ["admin", "moderator"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators and moderators can make corrections"
        )

    correction_service = CorrectionService(db)

    try:
        # Convert Pydantic models to dicts
        remappings = [
            {"from_field": r.from_field, "to_field": r.to_field}
            for r in request.remappings
        ]

        result = await correction_service.remap_additional_data(
            doc_id=doc_id,
            remappings=remappings,
            user_id=current_user.id,
            reason=request.reason
        )

        if not result["success"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=result["message"]
            )

        logger.info(
            f"User {current_user.username} remapped fields in document {doc_id}"
        )

        return RemapResponse(**result)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error remapping fields: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to remap fields"
        )


@router.delete(
    "/{doc_id}/field/{field_name}",
    response_model=DeleteFieldResponse,
    summary="Delete field value",
    description="Set a field value to null (delete the value)."
)
async def delete_document_field(
    doc_id: str,
    field_name: str,
    reason: Optional[str] = Query(None, description="Reason for deletion"),
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Delete (null out) a field value.

    - **doc_id**: Document ID
    - **field_name**: Field to delete (e.g., "email" or "additional_data.company")
    - **reason**: Optional reason for deletion

    Returns the old value that was deleted.
    """
    # Only admin or moderator can make corrections
    if current_user.role.value not in ["admin", "moderator"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators and moderators can make corrections"
        )

    correction_service = CorrectionService(db)

    try:
        result = await correction_service.delete_field_value(
            doc_id=doc_id,
            field_name=field_name,
            user_id=current_user.id,
            reason=reason
        )

        if not result["success"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=result["message"]
            )

        logger.info(
            f"User {current_user.username} deleted field {field_name} "
            f"from document {doc_id}"
        )

        return DeleteFieldResponse(**result)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting field: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete field"
        )


@router.post(
    "/bulk",
    response_model=BulkCorrectionResponse,
    summary="Bulk update documents",
    description="Update multiple documents at once."
)
async def bulk_update_documents(
    request: BulkCorrectionRequest,
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Bulk update multiple documents.

    - **raw_file_id**: Optional source file ID (for grouping)
    - **corrections**: List of {doc_id, field_updates}
    - **reason**: Optional reason for bulk correction

    Maximum 1000 documents per request.
    """
    # Only admin can do bulk corrections
    if current_user.role.value != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can perform bulk corrections"
        )

    correction_service = CorrectionService(db)

    try:
        # Convert Pydantic models to dicts
        corrections = [
            {"doc_id": c.doc_id, "field_updates": c.field_updates}
            for c in request.corrections
        ]

        result = await correction_service.bulk_update_documents(
            corrections=corrections,
            user_id=current_user.id,
            raw_file_id=request.raw_file_id,
            reason=request.reason
        )

        logger.info(
            f"User {current_user.username} bulk updated {result['successful']} documents "
            f"(batch: {result['batch_id']})"
        )

        return BulkCorrectionResponse(**result)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error in bulk update: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to perform bulk update"
        )


# ============================================
# File-level correction endpoints (async via Celery)
# ============================================

@router.post(
    "/file/{raw_file_id}",
    response_model=FileCorrectionTaskResponse,
    summary="Correct all records from a file (async)",
    description="Queue a task to correct ALL records from a specific file. Returns task_id for status polling."
)
async def correct_file(
    raw_file_id: UUID,
    request: FileCorrectionRequest,
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Correct ALL records from a file (asynchronous).

    This endpoint queues a Celery task to update all documents with the given raw_file_id.
    Use GET /corrections/task/{task_id} to check the task status.

    - **raw_file_id**: UUID of the source file
    - **field_updates**: Dict of fields to update {field_name: new_value}
    - **reason**: Optional reason for the correction

    Valid fields: first_name, last_name, middle_name, email, phone, age, gender,
    birthday, snils, ipn, address, city, additional_data.*

    Returns task_id immediately. Poll for status using GET /corrections/task/{task_id}.
    """
    # Only admin can do file-level corrections
    if current_user.role.value != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can perform file-level corrections"
        )

    try:
        # Send task to Celery worker
        task = celery_app.send_task(
            "correct_file_task",
            kwargs={
                "raw_file_id": str(raw_file_id),
                "field_updates": request.field_updates,
                "user_id": current_user.id,
                "reason": request.reason
            }
        )

        logger.info(
            f"User {current_user.username} queued file correction for {raw_file_id}, "
            f"task_id: {task.id}"
        )

        return FileCorrectionTaskResponse(
            task_id=task.id,
            raw_file_id=str(raw_file_id),
            status="queued",
            message=f"File correction task queued. Use GET /corrections/task/{task.id} to check status."
        )

    except Exception as e:
        logger.error(f"Error queueing file correction task: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to queue file correction task"
        )


@router.post(
    "/file/{raw_file_id}/rename-column",
    response_model=FileCorrectionTaskResponse,
    summary="Rename a column in additional_data across all records of a file (async)",
    description="Queue a task to rename a key in additional_data for ALL records from a specific file."
)
async def rename_file_column(
    raw_file_id: UUID,
    request: FileColumnRenameRequest,
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Переименовать колонку в additional_data по всем записям файла (асинхронно).

    Пример: `SNILS` → `СНИЛС` для всех 50 000 записей из файла.

    - **raw_file_id**: UUID файла
    - **old_column**: Текущее название ключа в additional_data
    - **new_column**: Новое название ключа
    - **reason**: Опциональная причина

    Возвращает task_id сразу. Статус: GET /corrections/task/{task_id}.
    """
    if current_user.role.value != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can perform file-level corrections"
        )

    try:
        task = celery_app.send_task(
            "rename_file_column_task",
            kwargs={
                "raw_file_id": str(raw_file_id),
                "old_column": request.old_column,
                "new_column": request.new_column,
                "user_id": current_user.id,
                "reason": request.reason
            }
        )

        logger.info(
            f"User {current_user.username} queued column rename for file {raw_file_id}: "
            f"'{request.old_column}' → '{request.new_column}', task_id: {task.id}"
        )

        return FileCorrectionTaskResponse(
            task_id=task.id,
            raw_file_id=str(raw_file_id),
            status="queued",
            message=f"Column rename task queued. Use GET /corrections/task/{task.id} to check status."
        )

    except Exception as e:
        logger.error(f"Error queueing column rename task: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to queue column rename task"
        )


