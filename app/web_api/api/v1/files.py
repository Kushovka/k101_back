"""
Files management endpoints: list, update descriptions, view content, upload, status.
"""
import asyncio
import logging
from pathlib import Path
from uuid import UUID
from datetime import datetime, date
from typing import List, Dict, Optional
from fastapi import APIRouter, Depends, HTTPException, status, Query, UploadFile, File
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
import httpx
from dependencies import get_db_session, get_current_active_user
from models import WebUser
from services import FileService, ParsingQueueService
from services.field_mapping_service import FieldMappingService
from config import settings
from schemas import (
    FileInfo,
    FilesListResponse,
    UpdateFileDescriptionRequest,
    UpdateFileDescriptionResponse,
    UpdateFileGroupRequest,
    UpdateFileGroupResponse,
    FileContentRequest,
    FileContentResponse,
    FileUploadResponse,
    FileStatusResponse,
    FilesStatisticsResponse,
    MultipleFilesUploadResponse,
    SupportedExtensionsResponse,
    RestartFileResponse,
    FileGroupInfo,
    FileGroupsListResponse,
    FilesStatusCountsResponse
)

# Supported file extensions — must match UniversalParser.parsers keys
SUPPORTED_EXTENSIONS: frozenset = frozenset({
    ".csv", ".xls", ".xlsx", ".xlm",
    ".json", ".txt", ".pdf", ".sql", ".xml",
})

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/files", tags=["Files"])


@router.get(
    "",
    response_model=FilesListResponse,
    summary="Get list of uploaded files",
    description="Get paginated list of uploaded files with optional filters."
)
async def get_files_list(
    page: int = Query(default=1, ge=1, description="Page number"),
    page_size: int = Query(default=10, ge=1, le=100, description="Items per page"),
    status: Optional[List[str]] = Query(default=None, description="Filter by processing status (can be repeated: ?status=uploaded&status=failed)"),
    search: str = Query(default=None, description="Search in file name or description"),
    sort_order: str = Query(default="newest", description="Sort order by date: 'newest' or 'oldest'"),
    date: Optional[date] = Query(default=None, description="Filter files by upload date (YYYY-MM-DD)"),
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get paginated list of uploaded files.

    - **page**: Page number (default: 1)
    - **page_size**: Items per page (default: 10, max: 100)
    - **status**: Filter by processing_status, can be repeated for multiple statuses
      (e.g. `?status=uploaded&status=failed`). Valid values: uploaded, extracting, extracted, failed, reprocessing
    - **search**: Search query for file_name or file_description
    - **sort_order**: Sort order by date - 'newest' (default) or 'oldest'

    Returns list of files with metadata and statistics.
    """
    file_service = FileService(db)

    # Admin sees all files, users see only their files
    user_id = None if current_user.role.value == "admin" else current_user.id

    try:
        files, total_count = await file_service.get_files_list(
            page=page,
            page_size=page_size,
            status_filter=status or None,
            search_query=search,
            user_id=user_id,
            sort_order=sort_order,
            date_filter=date
        )

        # Calculate total pages
        total_pages = (total_count + page_size - 1) // page_size

        # Convert to FileInfo models
        file_infos = [FileInfo(**file_data) for file_data in files]

        logger.info(f"User {current_user.username} retrieved {len(files)} files (page {page})")

        return FilesListResponse(
            total=total_count,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
            files=file_infos
        )

    except Exception as e:
        logger.error(f"Error retrieving files list: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve files list"
        )


@router.get(
    "/statuses",
    response_model=FilesStatusCountsResponse,
    summary="Get file counts per status",
    description="Get total file count and per-status breakdown. Useful for frontend filter badges."
)
async def get_files_status_counts(
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Returns counts of files for each processing status.

    Admin sees counts across all files; regular users see counts for their own files only.

    Statuses: uploaded, extracting, extracted, failed, reprocessing
    """
    file_service = FileService(db)
    user_id = None if current_user.role.value == "admin" else current_user.id

    try:
        result = await file_service.get_status_counts(user_id=user_id)
        return FilesStatusCountsResponse(**result)
    except Exception as e:
        logger.error(f"Error retrieving status counts: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve status counts"
        )


@router.get(
    "/groups",
    response_model=FileGroupsListResponse,
    summary="Get all file groups",
    description="Get list of all file groups with total file counts. 'Без группы' is always first, rest sorted alphabetically."
)
async def get_file_groups(
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get all file groups with total file counts.

    Returns list of groups where:
    - "Без группы" (files with NULL file_group) is always first
    - Other groups are sorted alphabetically
    - Each group includes total file count
    """
    file_service = FileService(db)

    # Admin sees all files, users see only their files
    user_id = None if current_user.role.value == "admin" else current_user.id

    try:
        groups = await file_service.get_all_groups(user_id=user_id)

        group_infos = [FileGroupInfo(name=g["name"], total=g["total"]) for g in groups]

        logger.info(f"User {current_user.username} retrieved {len(groups)} file groups")

        return FileGroupsListResponse(groups=group_infos)

    except Exception as e:
        logger.error(f"Error retrieving file groups: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve file groups"
        )


# ─────────────────────────── Reparse Stats ─────────────────────────────────

class ReparseFileProgress(BaseModel):
    file_id: UUID
    file_name: str
    processing_status: str
    queue_status: Optional[str] = None
    total_rows: Optional[int] = None
    extracted_entities: Optional[int] = None
    progress_percent: Optional[float] = None
    started_at: Optional[str] = None


class ReparseStatsResponse(BaseModel):
    in_progress: List[ReparseFileProgress] = Field(description="Files currently being reprocessed")
    queued_count: int = Field(description="Files queued for reprocessing")
    completed_today: int = Field(description="Files that completed reprocessing today")
    failed_today: int = Field(description="Files that failed reprocessing today")
    total_reprocessing: int = Field(description="Total files in reprocessing state right now")


@router.get(
    "/reparse-stats",
    response_model=ReparseStatsResponse,
    summary="Get reparse progress statistics (admin only)",
    description="Shows which files are currently being reprocessed, queued, and today's completion stats. Admin only."
)
async def get_reparse_stats(
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    if current_user.role.value != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin only")

    in_progress_query = """
        SELECT
            rf.id as file_id,
            rf.file_name,
            rf.processing_status,
            rf.total_rows,
            rf.extracted_entities,
            pq.status as queue_status,
            pq.started_at
        FROM raw_files rf
        LEFT JOIN LATERAL (
            SELECT status, started_at
            FROM parsing_queue
            WHERE raw_file_id = rf.id
            ORDER BY queued_at DESC
            LIMIT 1
        ) pq ON true
        WHERE rf.processing_status = 'reprocessing'
        ORDER BY pq.started_at DESC NULLS LAST
        LIMIT 200
    """

    counts_query = """
        SELECT
            COUNT(*) FILTER (
                WHERE rf.processing_status = 'reprocessing'
                  AND pq.status = 'queued'
            ) as queued_count,
            COUNT(*) FILTER (
                WHERE rf.processing_status IN ('reprocessed', 'extracted')
                  AND pq.completed_at >= CURRENT_DATE
                  AND pq.status = 'completed'
                  AND pq.queued_at >= NOW() - INTERVAL '30 days'
            ) as completed_today,
            COUNT(*) FILTER (
                WHERE rf.processing_status = 'failed'
                  AND pq.completed_at >= CURRENT_DATE
                  AND pq.status = 'failed'
                  AND pq.queued_at >= NOW() - INTERVAL '30 days'
            ) as failed_today
        FROM raw_files rf
        LEFT JOIN LATERAL (
            SELECT status, completed_at, queued_at
            FROM parsing_queue
            WHERE raw_file_id = rf.id
            ORDER BY queued_at DESC
            LIMIT 1
        ) pq ON true
    """

    try:
        in_progress_rows = (await db.execute(text(in_progress_query))).fetchall()
        counts_row = (await db.execute(text(counts_query))).fetchone()

        in_progress = []
        for row in in_progress_rows:
            total = row.total_rows
            extracted = row.extracted_entities or 0
            progress = round(min(extracted / total * 100, 99), 1) if total and total > 0 else None
            in_progress.append(ReparseFileProgress(
                file_id=row.file_id,
                file_name=row.file_name,
                processing_status=row.processing_status,
                queue_status=row.queue_status,
                total_rows=total,
                extracted_entities=extracted,
                progress_percent=progress,
                started_at=row.started_at.isoformat() if row.started_at else None,
            ))

        return ReparseStatsResponse(
            in_progress=in_progress,
            queued_count=int(counts_row.queued_count or 0) if counts_row else 0,
            completed_today=int(counts_row.completed_today or 0) if counts_row else 0,
            failed_today=int(counts_row.failed_today or 0) if counts_row else 0,
            total_reprocessing=len(in_progress),
        )
    except Exception as e:
        logger.error(f"Error getting reparse stats: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to get reparse stats")


@router.get(
    "/{file_id}",
    response_model=FileInfo,
    summary="Get file information",
    description="Get detailed information about a specific file."
)
async def get_file_info(
    file_id: UUID,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get detailed information about a specific file by ID.

    - **file_id**: UUID of the file

    Returns complete file information including statistics and status.
    """
    file_service = FileService(db)

    try:
        file_data = await file_service.get_file_by_id(file_id)

        if not file_data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"File not found: {file_id}"
            )

        # Check permissions: admin can see all, users can see only their files
        if current_user.role.value != "admin":
            if file_data.get("uploaded_by_user_id") != current_user.id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to access this file"
                )

        logger.info(f"User {current_user.username} retrieved file info: {file_id}")

        return FileInfo(**file_data)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error retrieving file info: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve file information"
        )


@router.patch(
    "/{file_id}/description",
    response_model=UpdateFileDescriptionResponse,
    summary="Update file description (alias)",
    description="Update the user-friendly description (alias) for a file."
)
async def update_file_description(
    file_id: UUID,
    request: UpdateFileDescriptionRequest,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Update file description (alias).

    - **file_id**: UUID of the file
    - **file_description**: New user-friendly description

    The description will be displayed instead of the file name in the UI.
    """
    file_service = FileService(db)

    try:
        # Check if file exists and user has permission
        file_data = await file_service.get_file_by_id(file_id)

        if not file_data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"File not found: {file_id}"
            )

        # Check permissions
        if current_user.role.value != "admin":
            if file_data.get("uploaded_by_user_id") != current_user.id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to modify this file"
                )

        # Update description
        success = await file_service.update_file_description(
            file_id=file_id,
            file_description=request.file_description
        )

        if not success:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to update file description"
            )

        logger.info(f"User {current_user.username} updated file description: {file_id}")

        return UpdateFileDescriptionResponse(
            success=True,
            file_id=file_id,
            file_description=request.file_description,
            message="File description updated successfully"
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating file description: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update file description"
        )


@router.patch(
    "/{file_id}/group",
    response_model=UpdateFileGroupResponse,
    summary="Update file group",
    description="Manually set the group/category for a file."
)
async def update_file_group(
    file_id: UUID,
    request: UpdateFileGroupRequest,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Manually set file group/category.

    - **file_id**: UUID of the file
    - **file_group**: Group name (e.g. "Телеграм базы", "Личная информация", or any custom name)

    Sets manually_verified = TRUE to indicate the group was set by a user.
    """
    file_service = FileService(db)

    try:
        # Check if file exists and user has permission
        file_data = await file_service.get_file_by_id(file_id)

        if not file_data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"File not found: {file_id}"
            )

        # Check permissions
        if current_user.role.value != "admin":
            if file_data.get("uploaded_by_user_id") != current_user.id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to modify this file"
                )

        # Update group
        success = await file_service.update_file_group(
            file_id=file_id,
            file_group=request.file_group
        )

        if not success:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to update file group"
            )

        logger.info(f"User {current_user.username} updated file group: {file_id} -> '{request.file_group}'")

        return UpdateFileGroupResponse(
            success=True,
            file_id=file_id,
            file_group=request.file_group,
            message="File group updated successfully"
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating file group: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update file group"
        )


@router.get(
    "/{file_id}/content",
    response_model=FileContentResponse,
    summary="View file content",
    description="View parsed content (records) from a specific file."
)
async def get_file_content(
    file_id: UUID,
    limit: int = Query(default=100, ge=1, le=1000, description="Max records to return"),
    offset: int = Query(default=0, ge=0, description="Number of records to skip"),
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    View parsed content from a specific file.

    - **file_id**: UUID of the file
    - **limit**: Maximum number of records to return (default: 100, max: 1000)
    - **offset**: Number of records to skip (for pagination)

    Returns parsed records from the file.
    Note: This shows the parsed data, not the raw file content.
    """
    file_service = FileService(db)

    try:
        # Check if file exists and user has permission
        file_data = await file_service.get_file_by_id(file_id)

        if not file_data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"File not found: {file_id}"
            )

        # Check permissions
        if current_user.role.value != "admin":
            if file_data.get("uploaded_by_user_id") != current_user.id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to access this file"
                )

        # Get file content
        content_data = await file_service.get_file_content(
            file_id=file_id,
            limit=limit,
            offset=offset
        )

        if not content_data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="File content not available"
            )

        logger.info(f"User {current_user.username} viewed file content: {file_id}")

        return FileContentResponse(**content_data)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error retrieving file content: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve file content"
        )


@router.delete(
    "/{file_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete file",
    description="Delete a file record (admin only). Note: This doesn't delete the file from S3 storage."
)
async def delete_file(
    file_id: UUID,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Delete a file record.

    - **file_id**: UUID of the file

    Admin only. Note: This only deletes the database record, not the actual file from S3.
    """
    # Only admin can delete files
    if current_user.role.value != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can delete files"
        )

    file_service = FileService(db)

    try:
        success = await file_service.delete_file(file_id)

        if not success:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"File not found: {file_id}"
            )

        logger.info(f"Admin {current_user.username} deleted file: {file_id}")

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting file: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete file"
        )


@router.get(
    "/supported-extensions",
    response_model=SupportedExtensionsResponse,
    summary="Get supported file extensions",
    description="Returns list of file extensions accepted for upload. Use this on the frontend to filter files before uploading (e.g. when user selects a folder)."
)
async def get_supported_extensions():
    """
    Returns the list of file extensions that can be uploaded and parsed.

    Frontend usage example (folder upload):
    1. Call this endpoint once to get the list.
    2. When user selects a folder, filter files by these extensions.
    3. Show rejected files to the user without making upload requests for them.
    """
    return SupportedExtensionsResponse(
        extensions=sorted(SUPPORTED_EXTENSIONS),
        description="Supported file extensions for upload"
    )


@router.post(
    "/upload",
    response_model=MultipleFilesUploadResponse,
    summary="Upload file(s) for parsing",
    description="Upload one or multiple files to MinIO and queue for parsing. Use multipart/form-data."
)
async def upload_files(
    files: List[UploadFile] = File(None),
    priority: int = Query(default=100, ge=1, le=999, description="Parsing priority: 1=highest, 100=normal, 999=lowest"),
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Upload file(s) for parsing.

    - **files**: Multiple files to upload (CSV, Excel, JSON, TXT, PDF, SQL)
    - **priority**: Parsing priority (1-999). Lower = higher priority. Default: 100

    Files are uploaded to MinIO and queued for processing via Parser.
    Returns list of results for each file.
    """
    from services.s3_storage import S3Storage
    from tempfile import NamedTemporaryFile
    import os

    if not files:
        raise HTTPException(
            status_code=400,
            detail="No files provided. Use 'files' parameter."
        )

    to_process = list(files)

    # Production constraint: per-file uploads only (prevents nginx timeout on batch uploads)
    if len(to_process) > 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Only 1 file per request allowed. Received {len(to_process)} files. "
                   f"Please upload files one at a time."
        )

    logger.info(f"User {current_user.username} uploading {len(to_process)} file(s)")

    s3_storage = S3Storage()
    results = []
    successful = 0
    failed = 0
    created_count = 0
    duplicates_count = 0

    for upload_file in to_process:
        tmp_path = None
        try:
            if not upload_file.filename:
                results.append(FileUploadResponse(
                    success=False,
                    file_id=None,
                    task_id=None,
                    file_name="unknown",
                    status="error",
                    message="Filename is required",
                    priority=priority
                ))
                failed += 1
                continue

            filename = upload_file.filename

            # Reject unsupported extensions immediately (before wasting bandwidth)
            ext = Path(filename).suffix.lower()
            if ext not in SUPPORTED_EXTENSIONS:
                supported_list = ", ".join(sorted(SUPPORTED_EXTENSIONS))
                results.append(FileUploadResponse(
                    success=False,
                    file_id=None,
                    task_id=None,
                    file_name=filename,
                    status="unsupported_format",
                    message=f"Unsupported file format '{ext}'. Supported formats: {supported_list}",
                    priority=priority,
                    created=False
                ))
                failed += 1
                continue

            # Save file temporarily with streaming (avoid loading entire file into RAM)
            # Chunk size: 8MB - balance between memory efficiency and I/O performance
            CHUNK_SIZE = 8 * 1024 * 1024  # 8 MB

            suffix = Path(filename).suffix
            file_size = 0

            with NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                tmp_path = tmp.name

                # Stream file in chunks to avoid memory exhaustion on large files
                while True:
                    chunk = await upload_file.read(CHUNK_SIZE)
                    if not chunk:
                        break

                    # Write chunk to disk asynchronously (non-blocking)
                    await asyncio.to_thread(tmp.write, chunk)
                    file_size += len(chunk)

                # Log every 100MB for large files
                if file_size > 100 * 1024 * 1024:
                    logger.info(
                        f"[UPLOAD] Streaming large file: {filename} "
                        f"({file_size / (1024**3):.2f} GB)"
                    )

            logger.info(
                f"[UPLOAD] Saved temp file: {tmp_path} "
                f"(size: {file_size / (1024**2):.2f} MB)"
            )

            # Upload to MinIO
            upload_result = await s3_storage.upload_file(
                file_path=Path(tmp_path),
                original_filename=filename
            )

            logger.info(
                f"[UPLOAD] Uploaded to MinIO: s3_key={upload_result['s3_key']}, "
                f"already_exists={upload_result.get('already_exists', False)}"
            )

            # Call Parser import-from-minio endpoint
            async with httpx.AsyncClient(timeout=60.0) as client:
                parser_url = f"{settings.parser_url}/files/import-from-minio"

                import_request = {
                    "s3_key": upload_result["s3_key"],
                    "original_filename": filename,
                    "user_id": current_user.id
                    # NOTE: file_hash теперь ВСЕГДА вычисляется (NOT NULL в БД)
                }

                logger.info(f"[UPLOAD] Calling Parser import: {parser_url}")

                response = await client.post(parser_url, json=import_request)
                response.raise_for_status()

                parser_result = response.json()
                parser_status = parser_result.get("status", "success")

                logger.info(
                    f"[UPLOAD] Parser response: file_id={parser_result.get('raw_file_id')}, "
                    f"task_id={parser_result.get('task_id')}, status={parser_status}"
                )

                # Handle duplicate files
                if parser_status == "duplicate":
                    logger.info(
                        f"[UPLOAD] Duplicate detected for {filename}: "
                        f"existing_id={parser_result.get('raw_file_id')}, "
                        f"existing_status={parser_result.get('existing_status')}"
                    )
                    results.append(FileUploadResponse(
                        success=True,
                        file_id=parser_result.get("raw_file_id"),
                        task_id=None,
                        file_name=filename,
                        status="duplicate",
                        message=parser_result.get("message", "File already exists (duplicate by content hash)"),
                        priority=priority,
                        created=False,
                        is_duplicate=True,
                        duplicate_file_id=parser_result.get("raw_file_id"),
                        existing_status=parser_result.get("existing_status")
                    ))
                    successful += 1
                    duplicates_count += 1
                    continue

                # Add to parsing queue table (only for new files)
                try:
                    queue_service = ParsingQueueService(db=db, parser_url=settings.parser_url)
                    await queue_service.add_to_queue(
                        raw_file_id=parser_result.get("raw_file_id"),
                        celery_task_id=parser_result.get("task_id"),
                        priority=priority,
                        metadata={
                            "user_id": str(current_user.id),
                            "source": "web_upload",
                            "filename": filename
                        }
                    )
                    logger.info(f"[UPLOAD] Added to parsing_queue: file_id={parser_result.get('raw_file_id')}, priority={priority}")
                except Exception as queue_error:
                    logger.error(f"[UPLOAD] Failed to add to parsing_queue: {queue_error}", exc_info=True)
                    # Continue anyway - the file is already queued in Celery

                results.append(FileUploadResponse(
                    success=True,
                    file_id=parser_result.get("raw_file_id"),
                    task_id=parser_result.get("task_id"),
                    file_name=filename,
                    status="queued",
                    message="File uploaded to MinIO and queued for parsing",
                    priority=priority,
                    created=True,
                    is_duplicate=False,
                    duplicate_file_id=None,
                    existing_status=None
                ))
                successful += 1
                created_count += 1

        except httpx.HTTPStatusError as e:
            logger.error(f"Parser returned error for {filename}: {e.response.status_code} - {e.response.text}")
            results.append(FileUploadResponse(
                success=False,
                file_id=None,
                task_id=None,
                file_name=filename if upload_file.filename else "unknown",
                status="error",
                message=f"Parser error: {e.response.text}",
                priority=priority
            ))
            failed += 1
        except httpx.RequestError as e:
            logger.error(f"Failed to connect to Parser for {filename}: {e}")
            results.append(FileUploadResponse(
                success=False,
                file_id=None,
                task_id=None,
                file_name=filename if upload_file.filename else "unknown",
                status="error",
                message="Parser service unavailable",
                priority=priority
            ))
            failed += 1
        except Exception as e:
            logger.error(f"Error processing file {filename}: {e}", exc_info=True)
            results.append(FileUploadResponse(
                success=False,
                file_id=None,
                task_id=None,
                file_name=filename if upload_file.filename else "unknown",
                status="error",
                message=f"Upload failed: {str(e)}",
                priority=priority
            ))
            failed += 1
        finally:
            # Cleanup temporary file
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                    logger.debug(f"[CLEANUP] Removed temp file: {tmp_path}")
                except Exception as cleanup_error:
                    logger.warning(f"[CLEANUP] Failed to remove temp file: {cleanup_error}")

    logger.info(
        f"[UPLOAD] Completed: total={len(results)}, successful={successful}, "
        f"failed={failed}, created={created_count}, duplicates={duplicates_count}"
    )

    return MultipleFilesUploadResponse(
        success=(failed == 0),
        total_files=len(results),
        successful=successful,
        failed=failed,
        created=created_count,
        duplicates=duplicates_count,
        results=results
    )


@router.get(
    "/{file_id}/status",
    response_model=FileStatusResponse,
    summary="Get file processing status",
    description="Get detailed status of file processing including progress and statistics."
)
async def get_file_status(
    file_id: UUID,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get detailed processing status of a file.

    - **file_id**: UUID of the file

    Returns status, progress, and statistics.
    """
    file_service = FileService(db)

    try:
        # Get file info
        file_data = await file_service.get_file_by_id(file_id)

        if not file_data:
            raise HTTPException(
                status_code=404,
                detail=f"File not found: {file_id}"
            )

        # Check permissions
        if current_user.role.value != "admin":
            if file_data.get("uploaded_by_user_id") != current_user.id:
                raise HTTPException(
                    status_code=403,
                    detail="You don't have permission to access this file"
                )

        # Calculate progress based on status
        processing_status = file_data["processing_status"]
        total_rows = file_data.get("total_rows") or 0
        extracted_entities = file_data.get("extracted_entities") or 0
        progress_percent = 0  # Default: always return number, never null!
        parsing_speed = None
        estimated_time_remaining = None

        # For extracting status: try to read fresh progress from Redis
        redis_started_at = None
        if processing_status == "extracting":
            try:
                from progress_cache import get_progress as get_redis_progress
                redis_progress = get_redis_progress(str(file_id))
                if redis_progress:
                    redis_total = redis_progress.get("total_rows", 0)
                    redis_extracted = redis_progress.get("extracted_entities", 0)
                    redis_estimated = redis_progress.get("estimated_total")
                    redis_started_at = redis_progress.get("started_at")

                    # Use estimated_total if available (for large files), else total_rows
                    if redis_estimated and redis_estimated > 0:
                        total_rows = redis_estimated
                    elif redis_total > 0:
                        total_rows = redis_total

                    if redis_extracted > 0:
                        extracted_entities = redis_extracted

                    logger.debug(
                        f"[STATUS] Redis progress for {file_id}: "
                        f"total_rows={total_rows}, extracted={extracted_entities}"
                    )
            except Exception as redis_err:
                # Fallback: use PostgreSQL data (already loaded above)
                logger.debug(f"[STATUS] Redis unavailable, using PG data: {redis_err}")

        # Determine progress_percent based on status
        if processing_status in ["uploaded", "queued", "pending", "paused"]:
            # File uploaded but not started processing yet
            progress_percent = 0
        elif processing_status == "extracting":
            # File is being processed - calculate real progress
            if total_rows > 0 and extracted_entities > 0:
                progress_percent = min(99, round((extracted_entities / total_rows) * 100, 2))
            else:
                # No total_rows yet - show small progress to indicate work started
                progress_percent = 5
        elif processing_status == "extracted":
            # Processing completed successfully
            progress_percent = 100
        elif processing_status == "failed":
            # Processing failed - show last known progress or 0
            if total_rows > 0 and extracted_entities > 0:
                progress_percent = round((extracted_entities / total_rows) * 100, 2)
            else:
                progress_percent = 0
        else:
            # Unknown status - default to 0
            progress_percent = 0

        # Calculate parsing speed (rows/sec) and estimated time remaining
        processing_started_at = file_data.get("processing_started_at")

        # Use Redis started_at if available (more accurate for speed calculation)
        effective_started_at = processing_started_at
        if redis_started_at and processing_status == "extracting":
            try:
                from datetime import datetime, timezone
                effective_started_at = datetime.fromisoformat(redis_started_at)
            except (ValueError, TypeError):
                pass

        if effective_started_at and processing_status == "extracting" and extracted_entities > 0:
            from datetime import datetime, timezone

            # Calculate elapsed time
            now = datetime.now(timezone.utc)
            if hasattr(effective_started_at, 'tzinfo') and effective_started_at.tzinfo is None:
                # Make timezone-aware if it's naive
                effective_started_at = effective_started_at.replace(tzinfo=timezone.utc)

            elapsed_seconds = (now - effective_started_at).total_seconds()

            if elapsed_seconds > 0:
                # Calculate speed: extracted_entities / elapsed_time
                parsing_speed = round(extracted_entities / elapsed_seconds, 2)

                # Estimate remaining time
                if parsing_speed > 0 and total_rows > extracted_entities:
                    remaining_rows = total_rows - extracted_entities
                    estimated_time_remaining = int(remaining_rows / parsing_speed)

        return FileStatusResponse(
            file_id=file_id,
            file_name=file_data["file_name"],
            file_description=file_data.get("file_description"),
            processing_status=file_data["processing_status"],
            progress_percent=progress_percent,
            total_rows=total_rows,
            processed_rows=extracted_entities,  # Approximate
            extracted_entities=extracted_entities,
            upload_date=file_data.get("upload_date"),
            processing_started_at=file_data.get("processing_started_at"),
            processing_completed_at=file_data.get("processing_completed_at"),
            error_message=file_data.get("error_message"),
            error_code=file_data.get("error_code"),
            task_id=file_data.get("celery_task_id"),
            quality_score=file_data.get("quality_score"),
            needs_review=file_data.get("needs_review"),
            parsing_speed_rows_per_sec=parsing_speed,
            estimated_time_remaining_sec=estimated_time_remaining
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting file status: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="Failed to get file status"
        )


@router.get(
    "/{file_id}/preview",
    response_model=Dict,
    summary="Get file preview (first N rows)",
    description="Get first N rows from file for structure preview with readable field names."
)
async def get_file_preview(
    file_id: UUID,
    limit: int = Query(default=10, ge=1, le=50, description="Number of rows to preview"),
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get file preview - first N rows with readable field names (using field mappings).

    - **file_id**: UUID of the file
    - **limit**: Number of rows (1-50, default: 10)

    Returns first rows with field names replaced by display names (aliases).
    Useful for viewing file structure before processing.
    """
    file_service = FileService(db)

    try:
        # Check permissions
        file_data = await file_service.get_file_by_id(file_id)

        if not file_data:
            raise HTTPException(
                status_code=404,
                detail=f"File not found: {file_id}"
            )

        if current_user.role.value != "admin":
            if file_data.get("uploaded_by_user_id") != current_user.id:
                raise HTTPException(
                    status_code=403,
                    detail="You don't have permission to access this file"
                )

        # Get preview
        preview = await file_service.get_file_preview(file_id, limit)

        if not preview:
            raise HTTPException(
                status_code=404,
                detail="File preview not available"
            )

        logger.info(f"User {current_user.username} viewed preview of file {file_id}")

        return preview

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting file preview: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="Failed to get file preview"
        )


# ---------------------------------------------------------------------------
# Field settings endpoints
# ---------------------------------------------------------------------------

class FieldSettingItem(BaseModel):
    original_field_name: str
    display_name: str
    is_additional: bool = False
    target_field: Optional[str] = None  # None = только переименование


class PutFieldSettingsRequest(BaseModel):
    fields: List[FieldSettingItem]


@router.get(
    "/{file_id}/field-settings",
    response_model=Dict,
    summary="Get field settings for a file",
)
async def get_field_settings(
    file_id: UUID,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Возвращает текущие настройки полей файла:
    - стандартные поля (из OS-документа)
    - ключи additional_data (из выборки документов)
    - текущие алиасы из field_mappings

    Используется для построения UI настройки колонок.
    """

    file_service = FileService(db)
    file_data = await file_service.get_file_by_id(file_id)
    if not file_data:
        raise HTTPException(status_code=404, detail=f"File not found: {file_id}")

    if current_user.role.value != "admin":
        if file_data.get("uploaded_by_user_id") != current_user.id:
            raise HTTPException(status_code=403, detail="Permission denied")

    mapping_svc = FieldMappingService(db)

    # Текущие маппинги для файла (file-specific + global)
    existing = await mapping_svc.get_mappings_for_file(file_id)
    existing_map = {m["original_field_name"]: m for m in existing}

    # Реальные поля файла из OS + allowed_target_fields для дропдауна (параллельно)
    opensearch_available = bool(file_data.get("opensearch_verified"))

    actual_file_fields: List[Dict] = []
    if opensearch_available:
        actual_file_fields = await mapping_svc.get_actual_file_fields(file_id)

    allowed_target_fields = await mapping_svc.get_allowed_target_fields()

    fields = []
    for f in actual_file_fields:
        fname = f["name"]
        is_additional = f["is_additional"]
        m = existing_map.get(fname)
        fields.append({
            "original_field_name": fname,
            "display_name": m["display_name"] if m else fname,
            "is_additional": is_additional,
            "target_field": m.get("target_field") if m else None,
            "reindex_status": (
                m.get("reindex_status", "pending") if m else
                ("pending" if is_additional else "not_needed")
            ),
            "reindex_task_id": m.get("reindex_task_id") if m else None,
            "mapping_id": m["id"] if m else None,
        })

    return {
        "file_id": str(file_id),
        "fields": fields,
        "allowed_target_fields": allowed_target_fields,
        "opensearch_available": opensearch_available,
    }


@router.put(
    "/{file_id}/field-settings",
    response_model=Dict,
    summary="Save field settings and queue reindex",
)
async def put_field_settings(
    file_id: UUID,
    body: PutFieldSettingsRequest,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Сохраняет настройки полей и ставит задачу переиндексации в Celery.

    - Стандартные поля (is_additional=False): только сохраняем display_name,
      reindex не нужен.
    - Поля из additional_data (is_additional=True): сохраняем + запускаем
      reindex_file_fields_task для переименования/продвижения в OS.

    Возвращает task_id для отслеживания прогресса.
    """

    file_service = FileService(db)
    file_data = await file_service.get_file_by_id(file_id)
    if not file_data:
        raise HTTPException(status_code=404, detail=f"File not found: {file_id}")

    if current_user.role.value != "admin":
        if file_data.get("uploaded_by_user_id") != current_user.id:
            raise HTTPException(status_code=403, detail="Permission denied")

    mapping_svc = FieldMappingService(db)

    has_additional = any(f.is_additional for f in body.fields)

    # Строим карту target_field → label чтобы зафиксировать display_name
    # для индексируемых полей. Пользователь не может переименовать "Телефон" в
    # "Моб. телефон" — иначе UI будет показывать одно имя, а поиск работать по другому.
    allowed_target_fields = await mapping_svc.get_allowed_target_fields()
    label_map: Dict[str, str] = {f["name"]: f["label"] for f in allowed_target_fields}

    settings_to_save = []
    for f in body.fields:
        # Если поле привязано к стандартному OS-полю — display_name фиксируется
        # в стандартное читаемое название (из allowed_target_fields).
        # Если target_field неизвестен — оставляем display_name как пришло.
        display_name = label_map.get(f.target_field, f.display_name) if f.target_field else f.display_name
        settings_to_save.append({
            "original_field_name": f.original_field_name,
            "display_name": display_name,
            "is_additional": f.is_additional,
            "target_field": f.target_field,
            "reindex_status": "pending" if f.is_additional else "not_needed",
        })

    saved = await mapping_svc.bulk_upsert_settings(
        raw_file_id=file_id,
        settings=settings_to_save,
        created_by_user_id=current_user.id
    )

    # Удаляем старые маппинги, которых нет в новом списке
    keep_fields = [f.original_field_name for f in body.fields]
    await mapping_svc.delete_stale_mappings_for_file(
        raw_file_id=file_id,
        keep_fields=keep_fields
    )

    task_id = None
    if has_additional and file_data.get("opensearch_verified"):
        task_mappings = [
            {
                "original_field_name": s["original_field_name"],
                "display_name": s["display_name"],
                "is_additional": s["is_additional"],
                "target_field": s.get("target_field"),
                "mapping_id": next(
                    (r["id"] for r in saved if r["original_field_name"] == s["original_field_name"]),
                    None
                ),
            }
            for s in settings_to_save
        ]
        parser_url = settings.parser_url
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"{parser_url}/files/{file_id}/reindex-fields",
                json={"field_mappings": task_mappings, "user_id": current_user.id},
            )
            resp.raise_for_status()
            task_id = resp.json().get("task_id")
        logger.info(f"Queued reindex_file_fields_task {task_id} for file {file_id}")

    return {
        "file_id": str(file_id),
        "saved_count": len(saved),
        "task_id": task_id,
        "reindex_queued": task_id is not None,
    }


class BulkDeleteFieldSettingsRequest(BaseModel):
    fields: List[str]


@router.delete(
    "/{file_id}/field-settings",
    response_model=Dict,
    summary="Bulk delete field settings",
)
async def bulk_delete_field_settings(
    file_id: UUID,
    body: BulkDeleteFieldSettingsRequest,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Удаляет file-specific маппинги для переданного списка полей.

    ```json
    {"fields": ["Имя", "Фамилия"]}
    ```
    """

    if not body.fields:
        raise HTTPException(status_code=422, detail="fields list must not be empty")

    file_service = FileService(db)
    file_data = await file_service.get_file_by_id(file_id)
    if not file_data:
        raise HTTPException(status_code=404, detail=f"File not found: {file_id}")

    if current_user.role.value != "admin":
        if file_data.get("uploaded_by_user_id") != current_user.id:
            raise HTTPException(status_code=403, detail="Permission denied")

    mapping_svc = FieldMappingService(db)
    deleted_count = await mapping_svc.bulk_delete_mappings_for_file(
        raw_file_id=file_id,
        field_names=body.fields
    )

    return {
        "file_id": str(file_id),
        "requested": len(body.fields),
        "deleted": deleted_count,
    }


_STANDARD_FIELDS = {
    "first_name", "last_name", "middle_name", "phone", "email", "age",
    "birthday", "address", "city", "gender", "snils", "ipn", "passport",
    "driver_license", "vin", "license_plate", "brand", "model", "year",
    "color", "company_name", "ogrn", "kpp", "okved", "legal_address",
    "linking_id",
}


@router.delete(
    "/{file_id}/field-settings/{original_field_name:path}",
    response_model=Dict,
    summary="Delete field setting for a specific field",
)
async def delete_field_setting(
    file_id: UUID,
    original_field_name: str,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Удаляет поле:
    - Стандартные поля (first_name, phone, …): удаляет только алиас из field_mappings.
    - Поля additional_data: удаляет алиас + ставит задачу удаления поля из OpenSearch.
    """

    file_service = FileService(db)
    file_data = await file_service.get_file_by_id(file_id)
    if not file_data:
        raise HTTPException(status_code=404, detail=f"File not found: {file_id}")

    if current_user.role.value != "admin":
        if file_data.get("uploaded_by_user_id") != current_user.id:
            raise HTTPException(status_code=403, detail="Permission denied")

    mapping_svc = FieldMappingService(db)
    is_additional = original_field_name not in _STANDARD_FIELDS
    task_id = None

    if is_additional and file_data.get("opensearch_verified"):
        # Upsert маппинг с target_field="__delete__" и ставим reindex
        saved = await mapping_svc.bulk_upsert_settings(
            raw_file_id=file_id,
            settings=[{
                "original_field_name": original_field_name,
                "display_name": original_field_name,
                "is_additional": True,
                "target_field": "__delete__",
                "reindex_status": "pending",
            }],
            created_by_user_id=current_user.id,
        )
        mapping_id = saved[0]["id"] if saved else None

        parser_url = settings.parser_url
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"{parser_url}/files/{file_id}/reindex-fields",
                json={
                    "field_mappings": [{
                        "original_field_name": original_field_name,
                        "display_name": original_field_name,
                        "is_additional": True,
                        "target_field": "__delete__",
                        "mapping_id": mapping_id,
                    }],
                    "user_id": current_user.id,
                },
            )
            resp.raise_for_status()
            task_id = resp.json().get("task_id")
        logger.info(f"Queued delete-field task {task_id} for field '{original_field_name}' in file {file_id}")
    else:
        # Стандартное поле или нет OpenSearch — просто удаляем маппинг
        await mapping_svc.delete_mapping_for_file_field(
            raw_file_id=file_id,
            original_field_name=original_field_name,
        )

    return {
        "file_id": str(file_id),
        "original_field_name": original_field_name,
        "task_id": task_id,
        "reindex_queued": task_id is not None,
    }


@router.get(
    "/{file_id}/field-settings/status",
    response_model=Dict,
    summary="Get reindex task status",
)
async def get_field_settings_status(
    file_id: UUID,
    task_id: Optional[str] = Query(default=None),
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Статус задачи переиндексации полей файла.

    Если task_id передан — возвращает прогресс из Redis (correction_progress_cache).
    Иначе — возвращает текущие reindex_status из field_mappings таблицы.
    """

    file_service = FileService(db)
    file_data = await file_service.get_file_by_id(file_id)
    if not file_data:
        raise HTTPException(status_code=404, detail=f"File not found: {file_id}")

    if current_user.role.value != "admin":
        if file_data.get("uploaded_by_user_id") != current_user.id:
            raise HTTPException(status_code=403, detail="Permission denied")

    if task_id:
        # Живой прогресс через parser service (Celery AsyncResult)
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{settings.parser_url}/tasks/{task_id}")
            progress = resp.json() if resp.status_code == 200 else None
        return {"file_id": str(file_id), "task_id": task_id, "progress": progress}

    # Статус из БД
    result = await db.execute(
        text("""
            SELECT original_field_name, reindex_status, reindex_task_id
            FROM field_mappings
            WHERE raw_file_id = :file_id AND is_additional = TRUE
        """),
        {"file_id": str(file_id)}
    )
    rows = [dict(r._mapping) for r in result.fetchall()]

    overall = "done"
    for r in rows:
        if r["reindex_status"] == "running":
            overall = "running"
            break
        if r["reindex_status"] in ("pending", "failed"):
            overall = r["reindex_status"]

    return {
        "file_id": str(file_id),
        "overall_status": overall,
        "fields": rows,
    }


@router.get(
    "/statistics",
    response_model=FilesStatisticsResponse,
    summary="Get files statistics",
    description="Get overall statistics about uploaded files."
)
async def get_files_statistics(
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get overall files statistics.

    Returns statistics including:
    - Total files count
    - Files by status
    - Total size
    - Total rows and entities
    """
    file_service = FileService(db)

    try:
        stats = await file_service.get_file_statistics()

        if not stats:
            return FilesStatisticsResponse(
                total_files=0,
                total_size=0,
                uploaded=0,
                extracting=0,
                extracted=0,
                failed=0,
                reprocessing=0,
                total_rows=0,
                total_entities=0,
                total_size_mb=0.0,
                total_size_gb=0.0
            )

        total_size = stats.get("total_size") or 0

        return FilesStatisticsResponse(
            total_files=stats.get("total_files", 0),
            total_size=total_size,
            uploaded=stats.get("uploaded", 0),
            extracting=stats.get("extracting", 0),
            extracted=stats.get("extracted", 0),
            failed=stats.get("failed", 0),
            reprocessing=stats.get("reprocessing", 0),
            total_rows=stats.get("total_rows"),
            total_entities=stats.get("total_entities"),
            total_size_mb=round(total_size / (1024 * 1024), 2),
            total_size_gb=round(total_size / (1024 * 1024 * 1024), 2)
        )

    except Exception as e:
        logger.error(f"Error getting files statistics: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="Failed to get files statistics"
        )


@router.post(
    "/{file_id}/restart",
    response_model=RestartFileResponse,
    summary="Restart file parsing",
    description="Restart parsing for any file (reprocess from scratch). Deletes existing data and starts fresh."
)
async def restart_file_parsing(
    file_id: UUID,
    priority: int = Query(default=100, ge=1, le=999, description="Parsing priority: 1=highest, 100=normal, 999=lowest"),
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Restart file parsing from scratch.

    - **file_id**: UUID of the file to restart
    - **priority**: Parsing priority (1-999). Lower = higher priority. Default: 100

    This will:
    1. Delete existing parsed data for this file
    2. Reset file status to 'queued'
    3. Create a new parsing task

    Works for files in any status: extracted, failed, cancelled, etc.
    Only owner or admin can restart.
    """
    file_service = FileService(db)

    try:
        # Check if file exists
        file_data = await file_service.get_file_by_id(file_id)

        if not file_data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"File not found: {file_id}"
            )

        # Check permissions
        if current_user.role.value != "admin":
            if file_data.get("uploaded_by_user_id") != current_user.id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to restart this file"
                )

        # Check if file is currently processing
        if file_data.get("processing_status") == "extracting":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot restart: file is currently being processed. Cancel it first."
            )

        # Call Parser API to reprocess
        async with httpx.AsyncClient(timeout=60.0) as client:
            parser_url = f"{settings.parser_url}/files/{file_id}/reprocess"

            logger.info(f"[RESTART] Calling Parser reprocess: {parser_url}")

            response = await client.post(parser_url)

            if response.status_code == 200:
                result = response.json()
                new_task_id = result.get("task_id")

                # Parser already creates parsing_queue entry with default priority=100
                # Update priority if custom value provided
                if priority != 100:
                    from sqlalchemy import text
                    await db.execute(
                        text("UPDATE parsing_queue SET priority = :priority WHERE celery_task_id = :task_id"),
                        {"priority": priority, "task_id": new_task_id}
                    )
                    await db.commit()

                logger.info(
                    f"[RESTART] File {file_id} reprocessing started by {current_user.username}, "
                    f"task_id={new_task_id}, priority={priority}"
                )

                return RestartFileResponse(
                    success=True,
                    file_id=file_id,
                    task_id=new_task_id,
                    status="queued",
                    message="File reprocessing started successfully"
                )

            elif response.status_code == 404:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="File not found in Parser service"
                )
            else:
                logger.error(f"Parser API error: {response.status_code} - {response.text}")
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=f"Parser service error: {response.text}"
                )

    except HTTPException:
        raise
    except httpx.RequestError as e:
        logger.error(f"Failed to connect to Parser: {e}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Parser service unavailable"
        )
    except Exception as e:
        logger.error(f"Error restarting file parsing: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to restart file parsing"
        )


# ─────────────────────────── Bulk Restart ──────────────────────────────────

class BulkRestartRequest(BaseModel):
    file_ids: List[UUID] = Field(..., min_length=1, description="List of file IDs to reparse")
    priority: int = Field(default=100, ge=1, le=999, description="Parsing priority: 1=highest, 100=normal, 999=lowest")


class BulkRestartFileResult(BaseModel):
    file_id: UUID
    status: str  # "queued" | "skipped" | "not_found" | "error"
    task_id: Optional[str] = None
    message: str = ""


class BulkRestartResponse(BaseModel):
    total: int
    queued: int
    skipped: int
    failed: int
    results: List[BulkRestartFileResult]


@router.post(
    "/bulk-restart",
    response_model=BulkRestartResponse,
    summary="Bulk restart file parsing (admin only)",
    description="Restart parsing for multiple files at once. Files currently extracting are skipped. Admin only."
)
async def bulk_restart_file_parsing(
    request: BulkRestartRequest,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    if current_user.role.value != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin only")

    file_service = FileService(db)
    results: List[BulkRestartFileResult] = []
    queued = skipped = failed = 0

    # Semaphore limits concurrent parser calls to avoid overwhelming it
    sem = asyncio.Semaphore(5)

    async def _reprocess_one(file_id: UUID) -> BulkRestartFileResult:
        file_data = await file_service.get_file_by_id(file_id)
        if not file_data:
            return BulkRestartFileResult(file_id=file_id, status="not_found", message="File not found")

        if file_data.get("processing_status") == "extracting":
            return BulkRestartFileResult(file_id=file_id, status="skipped", message="Currently extracting — cancel first")

        async with sem:
            try:
                async with httpx.AsyncClient(timeout=60.0) as client:
                    resp = await client.post(f"{settings.parser_url}/files/{file_id}/reprocess")
                if resp.status_code == 200:
                    result = resp.json()
                    new_task_id = result.get("task_id")
                    if request.priority != 100 and new_task_id:
                        await db.execute(
                            text("UPDATE parsing_queue SET priority = :p WHERE celery_task_id = :t"),
                            {"p": request.priority, "t": new_task_id}
                        )
                        await db.commit()
                    return BulkRestartFileResult(file_id=file_id, status="queued", task_id=new_task_id, message="Reprocessing started")
                elif resp.status_code == 404:
                    return BulkRestartFileResult(file_id=file_id, status="not_found", message="File not found in parser")
                else:
                    return BulkRestartFileResult(file_id=file_id, status="error", message=f"Parser error {resp.status_code}")
            except Exception as e:
                logger.error(f"[BULK_RESTART] Error for {file_id}: {e}")
                return BulkRestartFileResult(file_id=file_id, status="error", message=str(e))

    results = await asyncio.gather(*[_reprocess_one(fid) for fid in request.file_ids])

    for r in results:
        if r.status == "queued":
            queued += 1
        elif r.status == "skipped":
            skipped += 1
        else:
            failed += 1

    logger.info(
        f"[BULK_RESTART] Admin {current_user.username}: total={len(results)}, "
        f"queued={queued}, skipped={skipped}, failed={failed}"
    )
    return BulkRestartResponse(
        total=len(results),
        queued=queued,
        skipped=skipped,
        failed=failed,
        results=list(results),
    )
