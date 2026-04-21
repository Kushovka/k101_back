"""
Chunked (multipart) file upload endpoints for large files (>5GB).
Supports resumable uploads with chunk-by-chunk processing.
"""
import logging
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, status, Query, UploadFile, File, Form
from sqlalchemy.ext.asyncio import AsyncSession
from dependencies import get_db_session, get_current_active_user
from models import WebUser
from services.chunked_upload_service import ChunkedUploadService
from config import settings
from schemas import (
    InitChunkedUploadRequest,
    InitChunkedUploadResponse,
    UploadChunkResponse,
    CompleteChunkedUploadResponse,
    AbortChunkedUploadResponse,
    ChunkedUploadStatusResponse,
    ChunkedUploadListResponse,
    ChunkedUploadInfo
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/upload/chunked", tags=["Chunked Upload"])


# ============================================================================
# Endpoints
# ============================================================================

@router.post(
    "/init",
    response_model=InitChunkedUploadResponse,
    summary="Initialize chunked upload",
    description="Initialize chunked (multipart) upload for large file (>5GB)."
)
async def init_chunked_upload(
    request: InitChunkedUploadRequest,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Initialize chunked upload for large file.

    - **filename**: Original filename
    - **file_size**: Total file size in bytes (optional)
    - **chunk_size**: Size of each chunk in bytes (default 10MB)
    - **total_chunks**: Total number of chunks (optional, calculated if file_size provided)

    Returns upload_id to use for uploading chunks.
    """
    service = ChunkedUploadService(db, parser_url=settings.parser_url)

    try:
        result = await service.create_upload(
            user_id=current_user.id,
            filename=request.filename,
            file_size=request.file_size,
            chunk_size=request.chunk_size,
            total_chunks=request.total_chunks
        )

        logger.info(
            f"User {current_user.username} initialized chunked upload: "
            f"upload_id={result['upload_id']}, filename={request.filename}"
        )

        return InitChunkedUploadResponse(
            upload_id=result["upload_id"],
            chunk_size=result["chunk_size"],
            total_chunks=result.get("total_chunks"),
            expires_at=result.get("expires_at"),
            message="Chunked upload initialized successfully"
        )

    except Exception as e:
        logger.error(f"Error initializing chunked upload: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to initialize chunked upload"
        )


@router.post(
    "/{upload_id}/chunk",
    response_model=UploadChunkResponse,
    summary="Upload chunk",
    description="Upload one chunk (part) of the file."
)
async def upload_chunk(
    upload_id: UUID,
    part_number: int = Form(..., description="Part number (1, 2, 3, ...)"),
    chunk: UploadFile = File(..., description="Chunk data"),
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Upload one chunk of the file.

    - **upload_id**: Upload ID from /init
    - **part_number**: Part number (1, 2, 3, ...)
    - **chunk**: File chunk data

    Returns progress information.
    """
    service = ChunkedUploadService(db, parser_url=settings.parser_url)

    try:
        # Check upload exists and belongs to user
        upload = await service.get_upload(upload_id)

        if not upload:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Upload not found"
            )

        if upload["user_id"] != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You don't have permission to upload to this upload ID"
            )

        # Read chunk data
        chunk_data = await chunk.read()

        # Upload chunk
        result = await service.upload_chunk(
            upload_id=upload_id,
            part_number=part_number,
            data=chunk_data
        )

        # Calculate progress
        progress_percent = None
        if result.get("total_chunks"):
            progress_percent = round(
                (result["uploaded_chunks"] / result["total_chunks"]) * 100, 2
            )

        logger.info(
            f"User {current_user.username} uploaded chunk {part_number} for {upload_id}: "
            f"size={result['size']}, progress={result['uploaded_chunks']}/{result.get('total_chunks')}"
        )

        return UploadChunkResponse(
            part_number=result["part_number"],
            size=result["size"],
            uploaded_chunks=result["uploaded_chunks"],
            total_chunks=result.get("total_chunks"),
            progress_percent=progress_percent,
            message=f"Chunk {part_number} uploaded successfully"
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error uploading chunk {part_number} for {upload_id}: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to upload chunk"
        )


@router.post(
    "/{upload_id}/complete",
    response_model=CompleteChunkedUploadResponse,
    summary="Complete chunked upload",
    description="Complete chunked upload - finalize and trigger parsing."
)
async def complete_chunked_upload(
    upload_id: UUID,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Complete chunked upload.

    - **upload_id**: Upload ID

    Finalizes the multipart upload in S3, queues the file for parsing.
    """
    service = ChunkedUploadService(db, parser_url=settings.parser_url)

    try:
        # Check permissions
        upload = await service.get_upload(upload_id)

        if not upload:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Upload not found"
            )

        if upload["user_id"] != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You don't have permission to complete this upload"
            )

        # Complete upload
        result = await service.complete_upload(upload_id)

        if not result["success"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=result["message"]
            )

        logger.info(
            f"User {current_user.username} completed chunked upload {upload_id}: "
            f"file_id={result.get('file_id')}, task_id={result.get('task_id')}"
        )

        return CompleteChunkedUploadResponse(**result)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error completing chunked upload {upload_id}: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to complete chunked upload"
        )


@router.delete(
    "/{upload_id}",
    response_model=AbortChunkedUploadResponse,
    summary="Abort chunked upload",
    description="Abort and cleanup chunked upload."
)
async def abort_chunked_upload(
    upload_id: UUID,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Abort chunked upload.

    - **upload_id**: Upload ID

    Cancels the multipart upload in S3 and marks as aborted.
    """
    service = ChunkedUploadService(db, parser_url=settings.parser_url)

    try:
        # Check permissions
        upload = await service.get_upload(upload_id)

        if not upload:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Upload not found"
            )

        if upload["user_id"] != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You don't have permission to abort this upload"
            )

        # Abort upload
        result = await service.abort_upload(upload_id)

        if not result["success"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=result["message"]
            )

        logger.info(f"User {current_user.username} aborted chunked upload {upload_id}")

        return AbortChunkedUploadResponse(**result)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error aborting chunked upload {upload_id}: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to abort chunked upload"
        )


@router.get(
    "/{upload_id}",
    response_model=ChunkedUploadStatusResponse,
    summary="Get chunked upload status",
    description="Get detailed status of a chunked upload including progress and missing chunks."
)
async def get_chunked_upload_status(
    upload_id: UUID,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get chunked upload status.

    - **upload_id**: Upload ID

    Returns detailed status including progress and missing chunks.
    """
    service = ChunkedUploadService(db, parser_url=settings.parser_url)

    try:
        upload = await service.get_upload(upload_id)

        if not upload:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Upload not found"
            )

        if upload["user_id"] != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You don't have permission to access this upload"
            )

        # Get uploaded parts
        parts = await service.get_upload_parts(upload_id)
        uploaded_part_numbers = {p["part_number"] for p in parts}

        # Calculate missing chunks
        missing_chunks = None
        if upload.get("total_chunks"):
            all_chunks = set(range(1, upload["total_chunks"] + 1))
            missing_chunks = sorted(list(all_chunks - uploaded_part_numbers))

        # Calculate progress
        progress_percent = None
        if upload.get("total_chunks"):
            progress_percent = round(
                (upload["uploaded_chunks"] / upload["total_chunks"]) * 100, 2
            )

        logger.info(f"User {current_user.username} retrieved status for upload {upload_id}")

        return ChunkedUploadStatusResponse(
            upload_id=upload["id"],
            filename=upload["filename"],
            file_size=upload.get("file_size"),
            chunk_size=upload["chunk_size"],
            total_chunks=upload.get("total_chunks"),
            uploaded_chunks=upload["uploaded_chunks"],
            missing_chunks=missing_chunks,
            progress_percent=progress_percent,
            status=upload["status"],
            created_at=upload["created_at"],
            updated_at=upload["updated_at"],
            expires_at=upload["expires_at"],
            completed_at=upload.get("completed_at"),
            error_message=upload.get("error_message")
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error retrieving upload status {upload_id}: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve upload status"
        )


@router.get(
    "",
    response_model=ChunkedUploadListResponse,
    summary="Get user's chunked uploads",
    description="Get list of chunked uploads for current user."
)
async def get_user_chunked_uploads(
    status_filter: str = Query(None, description="Filter by status: initialized, uploading, completed, failed, aborted"),
    limit: int = Query(50, ge=1, le=100, description="Maximum uploads to return"),
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get user's chunked uploads.

    - **status**: Filter by status (optional)
    - **limit**: Maximum uploads to return (default: 50)

    Returns list of uploads with progress information.
    """
    service = ChunkedUploadService(db, parser_url=settings.parser_url)

    try:
        uploads = await service.get_user_uploads(
            user_id=current_user.id,
            status=status_filter,
            limit=limit
        )

        upload_infos = []
        for upload in uploads:
            upload_infos.append(ChunkedUploadInfo(
                id=upload["id"],
                filename=upload["filename"],
                file_size=upload.get("file_size"),
                chunk_size=upload["chunk_size"],
                total_chunks=upload.get("total_chunks"),
                uploaded_chunks=upload["uploaded_chunks"],
                progress_percent=upload.get("progress_percent"),
                status=upload["status"],
                created_at=upload["created_at"],
                updated_at=upload["updated_at"],
                expires_at=upload["expires_at"],
                completed_at=upload.get("completed_at"),
                error_message=upload.get("error_message")
            ))

        logger.info(f"User {current_user.username} retrieved {len(uploads)} chunked uploads")

        return ChunkedUploadListResponse(
            total=len(upload_infos),
            uploads=upload_infos
        )

    except Exception as e:
        logger.error(f"Error retrieving user uploads: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve uploads"
        )
