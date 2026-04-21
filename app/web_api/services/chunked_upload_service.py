"""
Chunked upload service for managing multipart uploads of large files (>5GB).
Coordinates between PostgreSQL DB and MinIO S3 storage.
"""
import logging
from typing import Optional, Dict, Any, List
from uuid import UUID
import uuid
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
import httpx
from services.s3_storage import S3Storage
from hashlib import sha256

logger = logging.getLogger(__name__)


class ChunkedUploadService:
    """Service for managing chunked (multipart) file uploads"""

    def __init__(self, db: AsyncSession, parser_url: str = "http://parser:8000"):
        self.db = db
        self.parser_url = parser_url
        self.s3_storage = S3Storage()

    async def create_upload(
        self,
        user_id: int,
        filename: str,
        file_size: Optional[int] = None,
        chunk_size: int = 200 * 1024 * 1024,  # 200MB default
        total_chunks: Optional[int] = None,
        metadata: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Initialize new chunked upload.

        Args:
            user_id: User ID who is uploading
            filename: Original filename
            file_size: Total file size in bytes (optional)
            chunk_size: Size of each chunk in bytes (default 10MB)
            total_chunks: Total number of chunks (optional, calculated if file_size provided)
            metadata: Additional metadata

        Returns:
            Dict with upload information:
            {
                "upload_id": "uuid",
                "s3_upload_id": "minio-upload-id",
                "s3_key": "2025/01/15/hash.csv",
                "s3_bucket": "raw-files",
                "chunk_size": 10485760,
                "expires_at": "2025-01-16T12:00:00Z"
            }
        """
        try:
            # Generate temporary hash for S3 key (will be recalculated after complete)
            temp_hash = sha256(f"{filename}{user_id}".encode()).hexdigest()[:16]

            # Create multipart upload in S3
            s3_result = await self.s3_storage.create_multipart_upload(filename, temp_hash)

            # Calculate total_chunks if file_size is known
            if file_size and not total_chunks:
                total_chunks = (file_size + chunk_size - 1) // chunk_size

            # Create record in database
            upload_id = uuid.uuid4()
            query = """
                INSERT INTO chunked_uploads (
                    id, user_id, filename, file_size, chunk_size, total_chunks,
                    s3_upload_id, s3_key, s3_bucket, status, metadata
                )
                VALUES (
                    :id, :user_id, :filename, :file_size, :chunk_size, :total_chunks,
                    :s3_upload_id, :s3_key, :s3_bucket, 'initialized', :metadata
                )
                RETURNING *
            """

            import json
            result = await self.db.execute(
                text(query),
                {
                    "id": str(upload_id),
                    "user_id": user_id,
                    "filename": filename,
                    "file_size": file_size,
                    "chunk_size": chunk_size,
                    "total_chunks": total_chunks,
                    "s3_upload_id": s3_result["upload_id"],
                    "s3_key": s3_result["s3_key"],
                    "s3_bucket": s3_result["s3_bucket"],
                    "metadata": json.dumps(metadata) if metadata else None
                }
            )

            await self.db.commit()

            row = result.fetchone()
            upload_data = dict(row._mapping)

            logger.info(
                f"Created chunked upload: upload_id={upload_id}, filename={filename}, "
                f"file_size={file_size}, chunks={total_chunks}"
            )

            return {
                "upload_id": str(upload_id),
                "s3_upload_id": s3_result["upload_id"],
                "s3_key": s3_result["s3_key"],
                "s3_bucket": s3_result["s3_bucket"],
                "chunk_size": chunk_size,
                "total_chunks": total_chunks,
                "expires_at": upload_data["expires_at"].isoformat() if upload_data.get("expires_at") else None
            }

        except Exception as e:
            await self.db.rollback()
            logger.error(f"Error creating chunked upload: {e}", exc_info=True)
            raise

    async def upload_chunk(
        self,
        upload_id: UUID,
        part_number: int,
        data: bytes
    ) -> Dict[str, Any]:
        """
        Upload one chunk (part) of the file.

        Args:
            upload_id: Upload ID
            part_number: Part number (1, 2, 3, ...)
            data: Chunk data (bytes)

        Returns:
            Dict with part information:
            {
                "part_number": 1,
                "etag": "\"abc123...\"",
                "size": 10485760,
                "uploaded_chunks": 5,
                "total_chunks": 10
            }
        """
        try:
            # Get upload info
            upload = await self.get_upload(upload_id)

            if not upload:
                raise ValueError(f"Upload not found: {upload_id}")

            if upload["status"] not in ["initialized", "uploading"]:
                raise ValueError(f"Upload is {upload['status']}, cannot upload chunks")

            # Upload part to S3
            part_result = await self.s3_storage.upload_part(
                s3_key=upload["s3_key"],
                upload_id=upload["s3_upload_id"],
                part_number=part_number,
                data=data
            )

            # Save part info to database
            part_query = """
                INSERT INTO chunked_upload_parts (upload_id, part_number, etag, size)
                VALUES (:upload_id, :part_number, :etag, :size)
                ON CONFLICT (upload_id, part_number)
                DO UPDATE SET etag = EXCLUDED.etag, size = EXCLUDED.size, uploaded_at = NOW()
                RETURNING *
            """

            await self.db.execute(
                text(part_query),
                {
                    "upload_id": str(upload_id),
                    "part_number": part_number,
                    "etag": part_result["etag"],
                    "size": part_result["size"]
                }
            )

            # Update upload status and count
            update_query = """
                UPDATE chunked_uploads
                SET
                    uploaded_chunks = (
                        SELECT COUNT(DISTINCT part_number)
                        FROM chunked_upload_parts
                        WHERE upload_id = :upload_id
                    ),
                    status = CASE
                        WHEN status = 'initialized' THEN 'uploading'
                        ELSE status
                    END
                WHERE id = :upload_id
                RETURNING uploaded_chunks, total_chunks
            """

            result = await self.db.execute(text(update_query), {"upload_id": str(upload_id)})
            await self.db.commit()

            row = result.fetchone()
            uploaded_chunks = row[0] if row else part_number
            total_chunks = row[1] if row else upload.get("total_chunks")

            logger.info(
                f"Uploaded chunk {part_number} for upload {upload_id}: "
                f"size={part_result['size']}, progress={uploaded_chunks}/{total_chunks}"
            )

            return {
                "part_number": part_number,
                "etag": part_result["etag"],
                "size": part_result["size"],
                "uploaded_chunks": uploaded_chunks,
                "total_chunks": total_chunks
            }

        except Exception as e:
            await self.db.rollback()
            logger.error(f"Error uploading chunk {part_number} for {upload_id}: {e}", exc_info=True)
            raise

    async def complete_upload(self, upload_id: UUID) -> Dict[str, Any]:
        """
        Complete chunked upload - finalize S3 multipart upload and trigger parsing.

        Args:
            upload_id: Upload ID

        Returns:
            Dict with completion info:
            {
                "success": True,
                "upload_id": "uuid",
                "file_id": "uuid",
                "task_id": "celery-task-id",
                "status": "completed",
                "message": "Upload completed and queued for parsing"
            }
        """
        try:
            # Get upload info
            upload = await self.get_upload(upload_id)

            if not upload:
                return {
                    "success": False,
                    "message": f"Upload not found: {upload_id}"
                }

            if upload["status"] not in ["uploading"]:
                return {
                    "success": False,
                    "message": f"Cannot complete: upload is {upload['status']}"
                }

            # Update status to completing
            await self.db.execute(
                text("UPDATE chunked_uploads SET status = 'completing' WHERE id = :id"),
                {"id": str(upload_id)}
            )
            await self.db.commit()

            # Get all parts
            parts = await self.get_upload_parts(upload_id)

            if not parts:
                return {
                    "success": False,
                    "message": "No chunks uploaded"
                }

            # Complete S3 multipart upload
            s3_result = await self.s3_storage.complete_multipart_upload(
                s3_key=upload["s3_key"],
                upload_id=upload["s3_upload_id"],
                parts=[{"part_number": p["part_number"], "etag": p["etag"]} for p in parts]
            )

            logger.info(f"S3 multipart upload completed for {upload_id}: {s3_result['s3_key']}")

            # Trigger parsing via Parser API
            async with httpx.AsyncClient(timeout=60.0) as client:
                parser_url = f"{self.parser_url}/files/import-from-minio"

                import_request = {
                    "s3_key": s3_result["s3_key"],
                    "original_filename": upload["filename"],
                    "user_id": upload["user_id"]
                    # NOTE: file_hash теперь ВСЕГДА вычисляется (NOT NULL в БД)
                }

                response = await client.post(parser_url, json=import_request)
                response.raise_for_status()

                parser_result = response.json()

                # Update upload status to completed
                complete_query = """
                    UPDATE chunked_uploads
                    SET status = 'completed', completed_at = NOW()
                    WHERE id = :id
                """

                await self.db.execute(text(complete_query), {"id": str(upload_id)})
                await self.db.commit()

                logger.info(
                    f"Chunked upload completed: upload_id={upload_id}, "
                    f"file_id={parser_result.get('raw_file_id')}, "
                    f"task_id={parser_result.get('task_id')}"
                )

                return {
                    "success": True,
                    "upload_id": str(upload_id),
                    "file_id": parser_result.get("raw_file_id"),
                    "task_id": parser_result.get("task_id"),
                    "status": "completed",
                    "message": "Upload completed and queued for parsing"
                }

        except httpx.HTTPStatusError as e:
            await self._mark_failed(upload_id, f"Parser error: {e.response.text}")
            logger.error(f"Parser returned error: {e.response.status_code} - {e.response.text}")
            return {
                "success": False,
                "message": f"Parser error: {e.response.text}"
            }
        except Exception as e:
            await self._mark_failed(upload_id, str(e))
            logger.error(f"Error completing upload {upload_id}: {e}", exc_info=True)
            return {
                "success": False,
                "message": f"Failed to complete upload: {str(e)}"
            }

    async def abort_upload(self, upload_id: UUID) -> Dict[str, Any]:
        """
        Abort chunked upload - cleanup S3 and mark as aborted.

        Args:
            upload_id: Upload ID

        Returns:
            Dict with result
        """
        try:
            upload = await self.get_upload(upload_id)

            if not upload:
                return {
                    "success": False,
                    "message": f"Upload not found: {upload_id}"
                }

            if upload["status"] in ["completed", "aborted"]:
                return {
                    "success": False,
                    "message": f"Upload is already {upload['status']}"
                }

            # Abort S3 multipart upload
            await self.s3_storage.abort_multipart_upload(
                s3_key=upload["s3_key"],
                upload_id=upload["s3_upload_id"]
            )

            # Update status
            await self.db.execute(
                text("UPDATE chunked_uploads SET status = 'aborted' WHERE id = :id"),
                {"id": str(upload_id)}
            )
            await self.db.commit()

            logger.info(f"Chunked upload aborted: {upload_id}")

            return {
                "success": True,
                "upload_id": str(upload_id),
                "status": "aborted",
                "message": "Upload aborted successfully"
            }

        except Exception as e:
            await self.db.rollback()
            logger.error(f"Error aborting upload {upload_id}: {e}", exc_info=True)
            return {
                "success": False,
                "message": f"Failed to abort upload: {str(e)}"
            }

    async def get_upload(self, upload_id: UUID) -> Optional[Dict[str, Any]]:
        """Get upload information by ID"""
        query = "SELECT * FROM chunked_uploads WHERE id = :id"
        result = await self.db.execute(text(query), {"id": str(upload_id)})
        row = result.fetchone()

        if row:
            return dict(row._mapping)
        return None

    async def get_upload_parts(self, upload_id: UUID) -> List[Dict[str, Any]]:
        """Get all uploaded parts for an upload"""
        query = """
            SELECT part_number, etag, size, uploaded_at
            FROM chunked_upload_parts
            WHERE upload_id = :upload_id
            ORDER BY part_number ASC
        """
        result = await self.db.execute(text(query), {"upload_id": str(upload_id)})
        return [dict(row._mapping) for row in result.fetchall()]

    async def get_user_uploads(
        self,
        user_id: int,
        status: Optional[str] = None,
        limit: int = 50
    ) -> List[Dict[str, Any]]:
        """Get uploads for a specific user"""
        where_clause = "WHERE user_id = :user_id"
        params = {"user_id": user_id, "limit": limit}

        if status:
            where_clause += " AND status = :status"
            params["status"] = status

        query = f"""
            SELECT * FROM chunked_uploads_with_progress
            {where_clause}
            ORDER BY created_at DESC
            LIMIT :limit
        """

        result = await self.db.execute(text(query), params)
        return [dict(row._mapping) for row in result.fetchall()]

    async def _mark_failed(self, upload_id: UUID, error_message: str):
        """Internal method to mark upload as failed"""
        try:
            await self.db.execute(
                text("UPDATE chunked_uploads SET status = 'failed', error_message = :error WHERE id = :id"),
                {"id": str(upload_id), "error": error_message}
            )
            await self.db.commit()
        except Exception as e:
            logger.error(f"Failed to mark upload as failed: {e}")
