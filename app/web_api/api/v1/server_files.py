"""
Server file browser and upload endpoints.
Allows admins to browse server filesystem and upload files directly from server paths.
Allowed paths are managed at runtime via API — no restart needed.
"""
import asyncio
import json
import logging
import os
import random
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from dependencies import async_session_maker, get_current_admin_user, get_db_session
from models import WebUser
from services import ParsingQueueService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/files/server", tags=["Server Files"])

# Must match UniversalParser.parsers keys (see files.py SUPPORTED_EXTENSIONS)
ALLOWED_EXTENSIONS = {".csv", ".xls", ".xlsx", ".xlm", ".json", ".txt", ".pdf", ".sql", ".xml"}

# Redis job tracking
JOB_KEY_PREFIX = "dir_upload_job:"
JOB_TTL = 86400  # 24 hours


# --- Runtime allowed paths (mutable, no restart needed) ---
# Stored in Redis so all workers share the same state.

_REDIS_PATHS_KEY = "server_browse:allowed_paths"


def _get_allowed_paths() -> List[str]:
    """Return merged list: env defaults + runtime-added paths (from Redis)."""
    try:
        r = _get_redis()
        runtime = r.lrange(_REDIS_PATHS_KEY, 0, -1)
    except Exception as e:
        logger.warning(f"Redis unavailable, using only env paths: {e}")
        runtime = []
    return settings.server_browse_allowed_paths + runtime


def _get_redis():
    import redis as _redis
    return _redis.from_url(settings.redis_url, decode_responses=True)


# --- Schemas ---

class FileItem(BaseModel):
    name: str
    type: str  # "file" or "directory"
    size: Optional[int] = None
    extension: Optional[str] = None
    modified: Optional[datetime] = None


class BrowseResponse(BaseModel):
    current_path: str
    parent_path: Optional[str] = None
    items: List[FileItem]


class ServerUploadRequest(BaseModel):
    files: List[str] = Field(..., min_length=1, description="List of absolute file paths on the server")
    priority: int = Field(default=100, ge=1, le=999, description="Parsing priority")


class ServerUploadFileResult(BaseModel):
    file_path: str
    success: bool
    file_id: Optional[str] = None
    task_id: Optional[str] = None
    file_name: Optional[str] = None
    status: str
    message: str = ""
    is_duplicate: bool = False


class ServerUploadResponse(BaseModel):
    results: List[ServerUploadFileResult]


class AddPathRequest(BaseModel):
    path: str = Field(..., description="Absolute path to allow for browsing")


class AllowedPathsResponse(BaseModel):
    paths: List[str]


class UploadDirectoryRequest(BaseModel):
    directory: str = Field(..., description="Absolute path to directory on server (e.g. /mnt/import)")
    recursive: bool = Field(default=True, description="Scan subdirectories recursively")
    priority: int = Field(default=100, ge=1, le=999, description="Parsing priority")
    max_files: int = Field(default=5000, ge=1, le=50000, description="Max files to process in one call")
    offset: int = Field(default=0, ge=0, description="Skip first N files (for pagination over large directories)")


class SkippedFile(BaseModel):
    path: str
    name: str
    extension: str
    reason: str = "unsupported_format"


class UploadDirectoryJobResponse(BaseModel):
    job_id: str
    directory: str
    total_found: int = Field(description="Total files found (before offset/max_files cap)")
    total_queued: int = Field(description="Files queued for background upload")
    total_skipped: int = Field(description="Files skipped due to unsupported extension")
    truncated: bool = Field(description="True if more files remain after offset+max_files")
    offset: int = Field(description="Offset used in this request")
    next_offset: Optional[int] = Field(description="Pass this as offset in the next request to continue; null if done")
    skipped_files: List[SkippedFile]
    message: str


class DirectoryJobStatus(BaseModel):
    job_id: str
    status: str  # "running" | "completed" | "failed"
    directory: str
    started_by: str
    total: int
    processed: int
    success: int
    failed_count: int
    duplicates: int
    progress_pct: float
    started_at: str
    completed_at: Optional[str] = None


# Hard restriction: all paths must be under /mnt
_MNT_ROOT = Path("/mnt")


def _check_under_mnt(resolved: Path) -> None:
    """Raise 403 if path is not under /mnt."""
    try:
        resolved.relative_to(_MNT_ROOT)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: path must be under /mnt"
        )


# --- Helpers ---

def _validate_path(path: str) -> Path:
    """Validate path is within /mnt and within allowed roots. Returns resolved Path or raises 403."""
    resolved = Path(path).resolve()

    _check_under_mnt(resolved)

    allowed_paths = _get_allowed_paths()

    if not allowed_paths:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No allowed paths configured. Add a path via POST /api/v1/files/server/paths first."
        )

    for allowed in allowed_paths:
        allowed_resolved = Path(allowed).resolve()
        try:
            resolved.relative_to(allowed_resolved)
            return resolved
        except ValueError:
            continue

    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Access denied: path is outside allowed directories"
    )


# --- Background processing ---

async def _process_directory_upload_background(
    job_id: str,
    supported_paths: List[Path],
    priority: int,
    user_id: int,
    username: str,
):
    from services.s3_storage import S3Storage

    job_key = f"{JOB_KEY_PREFIX}{job_id}"
    parser_url = settings.parser_url

    def _redis_update(mapping: dict) -> None:
        """Create a fresh Redis connection for each update to avoid stale connections."""
        try:
            r = _get_redis()
            r.hset(job_key, mapping=mapping)
            r.expire(job_key, JOB_TTL)
        except Exception as redis_err:
            logger.error(f"[DIR_UPLOAD_BG] Redis update failed for job {job_id}: {redis_err}")

    success = 0
    failed = 0
    duplicates = 0

    try:
        s3_storage = S3Storage()

        for i, file_path in enumerate(supported_paths):
            file_name = file_path.name
            try:
                upload_result = await s3_storage.upload_file(
                    file_path=file_path,
                    original_filename=file_name,
                )

                async with httpx.AsyncClient(timeout=60.0) as client:
                    response = await client.post(
                        f"{parser_url}/files/import-from-minio",
                        json={
                            "s3_key": upload_result["s3_key"],
                            "original_filename": file_name,
                            "user_id": user_id,
                        },
                    )
                    response.raise_for_status()
                    parser_result = response.json()
                    parser_status = parser_result.get("status", "success")

                if parser_status == "duplicate":
                    duplicates += 1
                else:
                    try:
                        async with async_session_maker() as db:
                            queue_service = ParsingQueueService(db=db, parser_url=parser_url)
                            await queue_service.add_to_queue(
                                raw_file_id=parser_result.get("raw_file_id"),
                                celery_task_id=parser_result.get("task_id"),
                                priority=priority,
                                metadata={
                                    "user_id": str(user_id),
                                    "source": "directory_upload",
                                    "filename": file_name,
                                    "server_path": str(file_path),
                                },
                            )
                    except Exception as queue_err:
                        logger.error(f"[DIR_UPLOAD_BG] Failed to add {file_name} to queue: {queue_err}")

                    success += 1
                    # Небольшой стаггер чтобы снизить пиковую нагрузку на parsing_queue
                    await asyncio.sleep(random.uniform(0.02, 0.08))

            except Exception as e:
                failed += 1
                logger.error(f"[DIR_UPLOAD_BG] Error processing {file_path}: {e}")

            # Update Redis progress every 5 files
            if (i + 1) % 5 == 0 or (i + 1) == len(supported_paths):
                _redis_update({
                    "processed": i + 1,
                    "success": success,
                    "failed_count": failed,
                    "duplicates": duplicates,
                })

        _redis_update({
            "status": "completed",
            "completed_at": datetime.now(timezone.utc).isoformat(),
        })

        logger.info(
            f"[DIR_UPLOAD_BG] Job {job_id} done by {username}: "
            f"success={success}, failed={failed}, duplicates={duplicates}"
        )

    except Exception as fatal_err:
        logger.error(f"[DIR_UPLOAD_BG] Fatal error in job {job_id}: {fatal_err}", exc_info=True)
        _redis_update({
            "status": "failed",
            "completed_at": datetime.now(timezone.utc).isoformat(),
        })


# --- Path management endpoints ---

@router.get(
    "/paths",
    response_model=AllowedPathsResponse,
    summary="List allowed browsing paths",
    description="Get list of directories that are currently allowed for server file browsing. Admin only."
)
async def list_allowed_paths(
    current_user: WebUser = Depends(get_current_admin_user),
):
    return AllowedPathsResponse(paths=_get_allowed_paths())


@router.post(
    "/paths",
    response_model=AllowedPathsResponse,
    summary="Add allowed browsing path",
    description="Add a new directory to the allowed list at runtime. No restart needed. Admin only."
)
async def add_allowed_path(
    request: AddPathRequest,
    current_user: WebUser = Depends(get_current_admin_user),
):
    resolved = Path(request.path).resolve()

    _check_under_mnt(resolved)

    if not resolved.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Directory not found: {request.path}"
        )

    if not resolved.is_dir():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Path is not a directory: {request.path}"
        )

    resolved_str = str(resolved)

    # Check for duplicates
    all_paths = _get_allowed_paths()
    for existing in all_paths:
        if str(Path(existing).resolve()) == resolved_str:
            return AllowedPathsResponse(paths=_get_allowed_paths())

    r = _get_redis()
    r.rpush(_REDIS_PATHS_KEY, resolved_str)
    logger.info(f"Admin {current_user.username} added allowed path: {resolved_str}")

    return AllowedPathsResponse(paths=_get_allowed_paths())


@router.delete(
    "/paths",
    response_model=AllowedPathsResponse,
    summary="Remove allowed browsing path",
    description="Remove a directory from the runtime allowed list. Admin only."
)
async def remove_allowed_path(
    path: str = Query(..., description="Path to remove from allowed list"),
    current_user: WebUser = Depends(get_current_admin_user),
):
    resolved_str = str(Path(path).resolve())

    r = _get_redis()
    runtime = r.lrange(_REDIS_PATHS_KEY, 0, -1)

    new_list = [p for p in runtime if str(Path(p).resolve()) != resolved_str]

    if len(new_list) == len(runtime):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Path not found in runtime allowed list (env paths cannot be removed at runtime)"
        )

    r.delete(_REDIS_PATHS_KEY)
    if new_list:
        r.rpush(_REDIS_PATHS_KEY, *new_list)
    logger.info(f"Admin {current_user.username} removed allowed path: {resolved_str}")

    return AllowedPathsResponse(paths=_get_allowed_paths())


# --- Browse & Upload endpoints ---

@router.get(
    "/browse",
    response_model=BrowseResponse,
    summary="Browse server directory",
    description="Browse a directory on the server filesystem. Admin only."
)
async def browse_server_directory(
    path: str = Query(..., description="Absolute path to directory on server"),
    current_user: WebUser = Depends(get_current_admin_user),
):
    resolved = _validate_path(path)

    if not resolved.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Directory not found: {path}"
        )

    if not resolved.is_dir():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Path is not a directory: {path}"
        )

    items: List[FileItem] = []

    try:
        for entry in sorted(resolved.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower())):
            try:
                stat = entry.stat()
                modified = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)
            except OSError:
                modified = None

            if entry.is_dir():
                items.append(FileItem(
                    name=entry.name,
                    type="directory",
                    size=None,
                    modified=modified,
                ))
            elif entry.is_file():
                ext = entry.suffix.lower()
                if ext in ALLOWED_EXTENSIONS:
                    items.append(FileItem(
                        name=entry.name,
                        type="file",
                        size=stat.st_size if modified else None,
                        extension=ext,
                        modified=modified,
                    ))
    except PermissionError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Permission denied reading directory: {path}"
        )

    parent_path = str(resolved.parent) if resolved != resolved.parent else None
    # Verify parent is still within allowed paths
    if parent_path:
        try:
            _validate_path(parent_path)
        except HTTPException:
            parent_path = None

    logger.info(f"Admin {current_user.username} browsed {path}: {len(items)} items")

    return BrowseResponse(
        current_path=str(resolved),
        parent_path=parent_path,
        items=items,
    )


@router.post(
    "/upload",
    response_model=ServerUploadResponse,
    summary="Upload files from server filesystem",
    description="Upload files from server filesystem paths to MinIO and queue for parsing. Admin only."
)
async def upload_server_files(
    request: ServerUploadRequest,
    current_user: WebUser = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db_session),
):
    from services.s3_storage import S3Storage

    results: List[ServerUploadFileResult] = []
    s3_storage = S3Storage()

    for file_path_str in request.files:
        file_name = None
        try:
            # Validate path
            resolved = _validate_path(file_path_str)
            file_name = resolved.name

            if not resolved.exists():
                results.append(ServerUploadFileResult(
                    file_path=file_path_str, success=False,
                    file_name=file_name, status="error",
                    message=f"File not found: {file_path_str}"
                ))
                continue

            if not resolved.is_file():
                results.append(ServerUploadFileResult(
                    file_path=file_path_str, success=False,
                    file_name=file_name, status="error",
                    message="Path is not a file"
                ))
                continue

            ext = resolved.suffix.lower()
            if ext not in ALLOWED_EXTENSIONS:
                results.append(ServerUploadFileResult(
                    file_path=file_path_str, success=False,
                    file_name=file_name, status="error",
                    message=f"File extension '{ext}' is not allowed"
                ))
                continue

            # Upload to MinIO directly from server path (no temp file needed)
            upload_result = await s3_storage.upload_file(
                file_path=resolved,
                original_filename=file_name,
            )

            logger.info(
                f"[SERVER_UPLOAD] Uploaded to MinIO: s3_key={upload_result['s3_key']}, "
                f"already_exists={upload_result.get('already_exists', False)}"
            )

            # Call Parser import-from-minio
            async with httpx.AsyncClient(timeout=None) as client:
                parser_url = f"{settings.parser_url}/files/import-from-minio"
                import_request = {
                    "s3_key": upload_result["s3_key"],
                    "original_filename": file_name,
                    "user_id": current_user.id,
                }

                response = await client.post(parser_url, json=import_request)
                response.raise_for_status()
                parser_result = response.json()
                parser_status = parser_result.get("status", "success")

            # Handle duplicates
            if parser_status == "duplicate":
                results.append(ServerUploadFileResult(
                    file_path=file_path_str, success=True,
                    file_id=parser_result.get("raw_file_id"),
                    file_name=file_name, status="duplicate",
                    message=parser_result.get("message", "File already exists (duplicate by content hash)"),
                    is_duplicate=True,
                ))
                continue

            # Add to parsing queue
            try:
                queue_service = ParsingQueueService(db=db, parser_url=settings.parser_url)
                await queue_service.add_to_queue(
                    raw_file_id=parser_result.get("raw_file_id"),
                    celery_task_id=parser_result.get("task_id"),
                    priority=request.priority,
                    metadata={
                        "user_id": str(current_user.id),
                        "source": "server_upload",
                        "filename": file_name,
                        "server_path": file_path_str,
                    },
                )
            except Exception as queue_error:
                logger.error(f"[SERVER_UPLOAD] Failed to add to parsing_queue: {queue_error}", exc_info=True)

            results.append(ServerUploadFileResult(
                file_path=file_path_str, success=True,
                file_id=parser_result.get("raw_file_id"),
                task_id=parser_result.get("task_id"),
                file_name=file_name, status="queued",
                is_duplicate=False,
            ))

        except HTTPException:
            raise
        except httpx.HTTPStatusError as e:
            logger.error(f"[SERVER_UPLOAD] Parser error for {file_path_str}: {e.response.status_code}")
            results.append(ServerUploadFileResult(
                file_path=file_path_str, success=False,
                file_name=file_name, status="error",
                message=f"Parser error: {e.response.text}",
            ))
        except httpx.RequestError as e:
            logger.error(f"[SERVER_UPLOAD] Connection error for {file_path_str}: {e}")
            results.append(ServerUploadFileResult(
                file_path=file_path_str, success=False,
                file_name=file_name, status="error",
                message="Parser service unavailable",
            ))
        except Exception as e:
            logger.error(f"[SERVER_UPLOAD] Error for {file_path_str}: {e}", exc_info=True)
            results.append(ServerUploadFileResult(
                file_path=file_path_str, success=False,
                file_name=file_name or file_path_str,
                status="error", message=str(e),
            ))

    logger.info(
        f"[SERVER_UPLOAD] Admin {current_user.username} uploaded {len(results)} files from server, "
        f"success={sum(1 for r in results if r.success)}, failed={sum(1 for r in results if not r.success)}"
    )

    return ServerUploadResponse(results=results)


@router.post(
    "/upload-directory",
    response_model=UploadDirectoryJobResponse,
    summary="Upload all files from a server directory (background)",
    description=(
        "Recursively scan a directory and upload all supported files to MinIO in the background. "
        "Returns a job_id immediately — use GET /upload-directory/status/{job_id} to track progress. "
        "Admin only."
    )
)
async def upload_server_directory(
    request: UploadDirectoryRequest,
    background_tasks: BackgroundTasks,
    current_user: WebUser = Depends(get_current_admin_user),
):
    resolved = _validate_path(request.directory)

    if not resolved.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Directory not found: {request.directory}")
    if not resolved.is_dir():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Path is not a directory: {request.directory}")

    # Collect files in a thread pool to avoid blocking the asyncio event loop.
    # For large directories (100k+ files) rglob can take minutes on HDD.
    # We stop scanning early once we have offset + max_files + 1 files to avoid
    # loading the entire directory tree into memory (which causes gateway timeout).
    def _collect_files_limited() -> tuple:
        """
        Scan directory and collect up to offset + max_files + 1 file paths.
        Stopping early avoids scanning 260k+ files when only 5000 are needed.
        Returns (paths_from_offset, truncated, approx_total).
        """
        hard_limit = request.offset + request.max_files + 1
        collected: List[Path] = []
        try:
            iterator = resolved.rglob("*") if request.recursive else resolved.iterdir()
            for p in iterator:
                if p.is_file():
                    collected.append(p)
                    if len(collected) >= hard_limit:
                        # Found more than needed — there are files beyond our window.
                        # Slice to offset+max_files and mark truncated.
                        sliced = collected[request.offset:request.offset + request.max_files]
                        return sliced, True, None  # total unknown when truncated early
        except PermissionError:
            raise

        # Scanned everything — exact count available.
        total = len(collected)
        sliced = collected[request.offset:request.offset + request.max_files]
        truncated = len(sliced) < (total - request.offset)
        return sliced, truncated, total

    try:
        all_file_paths, truncated, exact_total = await asyncio.to_thread(_collect_files_limited)
    except PermissionError:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"Permission denied reading directory: {request.directory}")

    # total_found: exact when full scan completed, -1 means "more than offset+max_files"
    total_found = exact_total if exact_total is not None else (request.offset + len(all_file_paths) + (1 if truncated else 0))
    next_offset = (request.offset + request.max_files) if truncated else None

    # Split into supported / skipped
    supported_paths: List[Path] = []
    skipped_files: List[SkippedFile] = []

    for p in all_file_paths:
        ext = p.suffix.lower()
        if ext in ALLOWED_EXTENSIONS:
            supported_paths.append(p)
        else:
            skipped_files.append(SkippedFile(
                path=str(p),
                name=p.name,
                extension=ext if ext else "(no extension)",
                reason="unsupported_format",
            ))

    # Create job in Redis
    job_id = str(uuid.uuid4())
    job_key = f"{JOB_KEY_PREFIX}{job_id}"
    r = _get_redis()
    r.hset(job_key, mapping={
        "status": "running",
        "directory": str(resolved),
        "started_by": current_user.username,
        "total": len(supported_paths),
        "processed": 0,
        "success": 0,
        "failed_count": 0,
        "duplicates": 0,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "completed_at": "",
    })
    r.expire(job_key, JOB_TTL)

    # Start background processing
    background_tasks.add_task(
        _process_directory_upload_background,
        job_id=job_id,
        supported_paths=supported_paths,
        priority=request.priority,
        user_id=current_user.id,
        username=current_user.username,
    )

    logger.info(
        f"[DIR_UPLOAD] Admin {current_user.username} started job {job_id}: "
        f"directory={request.directory}, total_found={total_found}, queued={len(supported_paths)}, skipped={len(skipped_files)}"
    )

    return UploadDirectoryJobResponse(
        job_id=job_id,
        directory=str(resolved),
        total_found=total_found,
        total_queued=len(supported_paths),
        total_skipped=len(skipped_files),
        truncated=truncated,
        offset=request.offset,
        next_offset=next_offset,
        skipped_files=skipped_files,
        message=f"Background job started. Track progress via GET /api/v1/files/server/upload-directory/status/{job_id}",
    )



# ─────────────────────────── Reclassify ungrouped files ──────────────────────


@router.post(
    "/reclassify-ungrouped",
    summary="Re-classify files without a group (background)",
    description=(
        "Find all fully parsed files where `file_group` is NULL and re-run "
        "Ollama classification for each one in the background. "
        "Returns a `job_id` immediately — use the status endpoint to track progress. "
        "Admin only."
    ),
)
async def reclassify_ungrouped_files(
    limit: int = Query(default=1000, ge=1, le=10000, description="Max files to reclassify in one run"),
    skip_already_classified: bool = Query(default=True, description="Skip files already classified by AI"),
    current_user: WebUser = Depends(get_current_admin_user),
):
    """
    Proxy to parser service POST /files/reclassify-ungrouped.
    The parser service owns the FileClassifier and S3 access.
    """
    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            resp = await client.post(
                f"{settings.parser_url}/files/reclassify-ungrouped",
                params={
                    "limit": limit,
                    "skip_already_classified": str(skip_already_classified).lower(),
                },
            )
            resp.raise_for_status()
            result = resp.json()
        except httpx.HTTPStatusError as exc:
            raise HTTPException(
                status_code=exc.response.status_code,
                detail=f"Parser error: {exc.response.text}",
            )
        except httpx.RequestError:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Parser service unavailable",
            )

    logger.info(
        f"[RECLASSIFY] Admin {current_user.username} started reclassification job: "
        f"job_id={result.get('job_id')}, total={result.get('total')}"
    )
    return result


@router.get(
    "/reclassify-ungrouped/status/{job_id}",
    summary="Get reclassification job status",
    description="Check progress of a background reclassification job. Admin only.",
)
async def get_reclassify_status(
    job_id: str,
    current_user: WebUser = Depends(get_current_admin_user),
):
    """Proxy to parser service GET /files/reclassify-ungrouped/status/{job_id}."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            resp = await client.get(
                f"{settings.parser_url}/files/reclassify-ungrouped/status/{job_id}"
            )
            resp.raise_for_status()
            return resp.json()
        except httpx.HTTPStatusError as exc:
            raise HTTPException(
                status_code=exc.response.status_code,
                detail=f"Parser error: {exc.response.text}",
            )
        except httpx.RequestError:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Parser service unavailable",
            )


@router.get(
    "/upload-directory/status/{job_id}",
    response_model=DirectoryJobStatus,
    summary="Get directory upload job status",
    description="Check progress of a background directory upload job. Admin only."
)
async def get_directory_upload_status(
    job_id: str,
    current_user: WebUser = Depends(get_current_admin_user),
):
    r = _get_redis()
    job_key = f"{JOB_KEY_PREFIX}{job_id}"
    data = r.hgetall(job_key)

    if not data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Job {job_id} not found or expired (TTL 24h)"
        )

    total = int(data.get("total", 0))
    processed = int(data.get("processed", 0))
    progress_pct = round(processed / total * 100, 1) if total > 0 else 0.0

    return DirectoryJobStatus(
        job_id=job_id,
        status=data.get("status", "unknown"),
        directory=data.get("directory", ""),
        started_by=data.get("started_by", ""),
        total=total,
        processed=processed,
        success=int(data.get("success", 0)),
        failed_count=int(data.get("failed_count", 0)),
        duplicates=int(data.get("duplicates", 0)),
        progress_pct=progress_pct,
        started_at=data.get("started_at", ""),
        completed_at=data.get("completed_at") or None,
    )
