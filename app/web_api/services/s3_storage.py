"""
S3 Storage service for MinIO integration (Web API)
Handles file uploads to MinIO
"""
import aioboto3
import asyncio
from pathlib import Path
from hashlib import sha256
from datetime import datetime
from typing import Dict, Any
import logging
import os
from urllib.parse import quote, unquote
from chardet import detect as detect_encoding

logger = logging.getLogger(__name__)


class S3Storage:
    """S3-compatible storage client for MinIO"""

    def __init__(
        self,
        endpoint_url: str = None,
        access_key: str = None,
        secret_key: str = None,
        bucket: str = None
    ):
        self.endpoint_url = endpoint_url or os.getenv("MINIO_URL", "http://minio:9000")
        self.access_key = access_key or os.getenv("MINIO_ACCESS_KEY", "")
        self.secret_key = secret_key or os.getenv("MINIO_SECRET_KEY", "")
        if not self.access_key or not self.secret_key:
            logger.warning("MINIO_ACCESS_KEY or MINIO_SECRET_KEY not set! S3 operations will fail.")
        self.bucket = bucket or os.getenv("MINIO_BUCKET", "raw-files")

        self.session = aioboto3.Session()

    async def upload_file(self, file_path: Path, original_filename: str) -> Dict[str, Any]:
        """
        Upload file to MinIO

        Args:
            file_path: Local file path
            original_filename: Original filename (for extension)

        Returns:
            Dict with upload metadata:
            {
                "s3_bucket": "raw-files",
                "s3_key": "2025/01/15/abc123...def.csv",
                "s3_etag": "\"abc123...\"",
                "file_hash": "abc123...",
                "file_size": 1024000
            }
        """
        try:
            # Calculate file hash
            file_hash = await self._calculate_hash(file_path)
            file_size = file_path.stat().st_size

            # Generate S3 key with date hierarchy
            s3_key = self._generate_key(original_filename, file_hash)

            logger.info(f"[S3] Uploading {original_filename} ({file_size} bytes) to {s3_key}")

            # Upload to S3
            async with self.session.client(
                's3',
                endpoint_url=self.endpoint_url,
                aws_access_key_id=self.access_key,
                aws_secret_access_key=self.secret_key
            ) as s3:
                # Check if file exists (deduplication)
                try:
                    head = await s3.head_object(Bucket=self.bucket, Key=s3_key)
                    logger.info(f"[S3] File already exists: {s3_key}, skipping upload")
                    return {
                        "s3_bucket": self.bucket,
                        "s3_key": s3_key,
                        "s3_etag": head.get('ETag'),
                        "file_hash": file_hash,
                        "file_size": file_size,
                        "already_exists": True
                    }
                except (s3.exceptions.NoSuchKey, Exception):
                    # File doesn't exist, continue upload
                    pass

                # Upload file
                with open(file_path, 'rb') as f:
                    response = await s3.upload_fileobj(
                        f,
                        self.bucket,
                        s3_key,
                        ExtraArgs={
                            'Metadata': {
                                'original_filename': quote(original_filename, safe=''),
                                'file_hash': file_hash,
                                'upload_date': datetime.utcnow().isoformat()
                            }
                        }
                    )

                # Get ETag
                head = await s3.head_object(Bucket=self.bucket, Key=s3_key)
                etag = head.get('ETag', '')

                logger.info(f"[S3] Upload successful: {s3_key}, ETag: {etag}")

                return {
                    "s3_bucket": self.bucket,
                    "s3_key": s3_key,
                    "s3_etag": etag,
                    "file_hash": file_hash,
                    "file_size": file_size,
                    "already_exists": False
                }

        except Exception as e:
            logger.error(f"[S3] Upload failed for {original_filename}: {e}", exc_info=True)
            raise

    def _generate_key(self, filename: str, file_hash: str) -> str:
        """
        Generate S3 key with date hierarchy
        Format: YYYY/MM/DD/{hash}.{ext}
        """
        now = datetime.utcnow()
        date_path = now.strftime("%Y/%m/%d")
        ext = Path(filename).suffix or '.bin'
        return f"{date_path}/{file_hash}{ext}"

    async def _calculate_hash(self, file_path: Path) -> str:
        """Calculate SHA256 hash of file"""
        hash_sha256 = sha256()

        loop = asyncio.get_event_loop()

        def _hash_file():
            with open(file_path, 'rb') as f:
                for chunk in iter(lambda: f.read(65536), b""):
                    hash_sha256.update(chunk)
            return hash_sha256.hexdigest()

        return await loop.run_in_executor(None, _hash_file)

    async def create_multipart_upload(self, filename: str, file_hash: str) -> Dict[str, Any]:
        """
        Initialize multipart upload for large file (>5GB)

        Args:
            filename: Original filename
            file_hash: SHA256 hash of file (can be partial if streaming)

        Returns:
            Dict with:
            {
                "upload_id": "upload-id-from-minio",
                "s3_key": "2025/01/15/abc123...def.csv",
                "s3_bucket": "raw-files"
            }
        """
        try:
            s3_key = self._generate_key(filename, file_hash)

            logger.info(f"[S3] Creating multipart upload for {filename} at {s3_key}")

            async with self.session.client(
                's3',
                endpoint_url=self.endpoint_url,
                aws_access_key_id=self.access_key,
                aws_secret_access_key=self.secret_key
            ) as s3:
                response = await s3.create_multipart_upload(
                    Bucket=self.bucket,
                    Key=s3_key,
                    Metadata={
                        'original_filename': quote(filename, safe=''),
                        'file_hash': file_hash,
                        'upload_date': datetime.utcnow().isoformat()
                    }
                )

                upload_id = response['UploadId']
                logger.info(f"[S3] Multipart upload created: upload_id={upload_id}, key={s3_key}")

                return {
                    "upload_id": upload_id,
                    "s3_key": s3_key,
                    "s3_bucket": self.bucket
                }

        except Exception as e:
            logger.error(f"[S3] Failed to create multipart upload for {filename}: {e}", exc_info=True)
            raise

    async def upload_part(
        self,
        s3_key: str,
        upload_id: str,
        part_number: int,
        data: bytes
    ) -> Dict[str, Any]:
        """
        Upload one part (chunk) of multipart upload

        Args:
            s3_key: S3 key of the file
            upload_id: Multipart upload ID from create_multipart_upload
            part_number: Part number (1, 2, 3, ...)
            data: Chunk data (bytes)

        Returns:
            Dict with:
            {
                "part_number": 1,
                "etag": "\"abc123...\"",
                "size": 10485760
            }
        """
        try:
            logger.info(f"[S3] Uploading part {part_number} for {s3_key} (size: {len(data)} bytes)")

            async with self.session.client(
                's3',
                endpoint_url=self.endpoint_url,
                aws_access_key_id=self.access_key,
                aws_secret_access_key=self.secret_key
            ) as s3:
                response = await s3.upload_part(
                    Bucket=self.bucket,
                    Key=s3_key,
                    PartNumber=part_number,
                    UploadId=upload_id,
                    Body=data
                )

                etag = response['ETag']
                logger.info(f"[S3] Part {part_number} uploaded: etag={etag}")

                return {
                    "part_number": part_number,
                    "etag": etag,
                    "size": len(data)
                }

        except Exception as e:
            logger.error(f"[S3] Failed to upload part {part_number} for {s3_key}: {e}", exc_info=True)
            raise

    async def complete_multipart_upload(
        self,
        s3_key: str,
        upload_id: str,
        parts: list[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """
        Complete multipart upload - assemble all parts into final file

        Args:
            s3_key: S3 key of the file
            upload_id: Multipart upload ID
            parts: List of parts with part_number and etag:
                [{"part_number": 1, "etag": "\"abc123...\""}, ...]

        Returns:
            Dict with:
            {
                "s3_bucket": "raw-files",
                "s3_key": "2025/01/15/abc123...def.csv",
                "s3_etag": "\"final-etag\""
            }
        """
        try:
            # Sort parts by part_number
            sorted_parts = sorted(parts, key=lambda p: p['part_number'])

            # Format parts for S3 API
            multipart_upload = {
                'Parts': [
                    {
                        'PartNumber': part['part_number'],
                        'ETag': part['etag']
                    }
                    for part in sorted_parts
                ]
            }

            logger.info(f"[S3] Completing multipart upload for {s3_key} ({len(sorted_parts)} parts)")

            async with self.session.client(
                's3',
                endpoint_url=self.endpoint_url,
                aws_access_key_id=self.access_key,
                aws_secret_access_key=self.secret_key
            ) as s3:
                response = await s3.complete_multipart_upload(
                    Bucket=self.bucket,
                    Key=s3_key,
                    UploadId=upload_id,
                    MultipartUpload=multipart_upload
                )

                etag = response.get('ETag', '')
                logger.info(f"[S3] Multipart upload completed: {s3_key}, ETag: {etag}")

                return {
                    "s3_bucket": self.bucket,
                    "s3_key": s3_key,
                    "s3_etag": etag
                }

        except Exception as e:
            logger.error(f"[S3] Failed to complete multipart upload for {s3_key}: {e}", exc_info=True)
            raise

    async def abort_multipart_upload(self, s3_key: str, upload_id: str) -> None:
        """
        Abort multipart upload - cleanup incomplete upload

        Args:
            s3_key: S3 key of the file
            upload_id: Multipart upload ID
        """
        try:
            logger.info(f"[S3] Aborting multipart upload for {s3_key}")

            async with self.session.client(
                's3',
                endpoint_url=self.endpoint_url,
                aws_access_key_id=self.access_key,
                aws_secret_access_key=self.secret_key
            ) as s3:
                await s3.abort_multipart_upload(
                    Bucket=self.bucket,
                    Key=s3_key,
                    UploadId=upload_id
                )

                logger.info(f"[S3] Multipart upload aborted: {s3_key}")

        except Exception as e:
            logger.error(f"[S3] Failed to abort multipart upload for {s3_key}: {e}", exc_info=True)
            # Don't raise - abort is cleanup operation

    async def download_file_lines(
        self,
        s3_key: str,
        max_lines: int = 50,
        max_bytes: int = 1024 * 1024  # 1 MB
    ) -> list[str]:
        """
        Download first N lines from file in MinIO for preview.

        Args:
            s3_key: S3 key of the file
            max_lines: Maximum number of lines to read
            max_bytes: Maximum bytes to download (prevents loading huge files)

        Returns:
            List of lines (first N lines from file)
        """
        try:
            logger.info(f"[S3] Downloading first {max_lines} lines from {s3_key}")

            async with self.session.client(
                's3',
                endpoint_url=self.endpoint_url,
                aws_access_key_id=self.access_key,
                aws_secret_access_key=self.secret_key
            ) as s3:
                # Download first N bytes (enough for preview)
                response = await s3.get_object(
                    Bucket=self.bucket,
                    Key=s3_key,
                    Range=f'bytes=0-{max_bytes - 1}'
                )

                # Read content
                content_bytes = await response['Body'].read()

                content = None

                # Always try UTF-8 first — chardet can misidentify Cyrillic UTF-8 as CP437/CP866
                for utf_enc in ('utf-8-sig', 'utf-8'):
                    try:
                        content = content_bytes.decode(utf_enc)
                        logger.info(f"[S3] Decoded with {utf_enc}")
                        break
                    except UnicodeDecodeError:
                        continue

                # Fallback: chardet then common Cyrillic encodings
                if content is None:
                    detected = detect_encoding(content_bytes[:51200])
                    detected_encoding = detected.get('encoding')
                    confidence = detected.get('confidence', 0)
                    logger.info(f"[S3] chardet: {detected_encoding} (confidence: {confidence:.2f})")

                    if detected_encoding and confidence >= 0.7:
                        try:
                            content = content_bytes.decode(detected_encoding)
                            logger.info(f"[S3] Decoded with chardet encoding: {detected_encoding}")
                        except (UnicodeDecodeError, LookupError) as e:
                            logger.warning(f"[S3] chardet decode failed ({detected_encoding}): {e}")

                if content is None:
                    for encoding in ['windows-1251', 'cp866', 'koi8-r', 'cp1252', 'latin-1']:
                        try:
                            content = content_bytes.decode(encoding)
                            logger.info(f"[S3] Decoded with fallback encoding: {encoding}")
                            break
                        except UnicodeDecodeError:
                            continue

                # Last resort: utf-8 with replacement
                if content is None:
                    content = content_bytes.decode('utf-8', errors='replace')
                    logger.warning(f"[S3] Using UTF-8 with replacement characters for {s3_key}")

                # Split into lines and return first N
                lines = content.split('\n')[:max_lines]

                logger.info(f"[S3] Downloaded {len(lines)} lines from {s3_key}")
                return lines

        except Exception as e:
            logger.error(f"[S3] Failed to download file lines from {s3_key}: {e}", exc_info=True)
            raise

    async def download_file_bytes(
        self,
        s3_key: str,
        max_bytes: int = 10 * 1024 * 1024  # 10 MB
    ) -> bytes:
        """
        Download file content as bytes from MinIO.

        Args:
            s3_key: S3 key of the file
            max_bytes: Maximum bytes to download (default 10MB)

        Returns:
            File content as bytes
        """
        try:
            logger.info(f"[S3] Downloading file bytes from {s3_key} (max {max_bytes} bytes)")

            async with self.session.client(
                's3',
                endpoint_url=self.endpoint_url,
                aws_access_key_id=self.access_key,
                aws_secret_access_key=self.secret_key
            ) as s3:
                response = await s3.get_object(
                    Bucket=self.bucket,
                    Key=s3_key,
                    Range=f'bytes=0-{max_bytes - 1}'
                )

                content_bytes = await response['Body'].read()
                logger.info(f"[S3] Downloaded {len(content_bytes)} bytes from {s3_key}")
                return content_bytes

        except Exception as e:
            logger.error(f"[S3] Failed to download file bytes from {s3_key}: {e}", exc_info=True)
            raise

    async def close(self):
        """Close S3 client sessions"""
        # aioboto3.Session creates clients on-demand via context managers,
        # no persistent connections to close. This is intentionally a no-op
        # because all S3 operations use `async with self.session.client(...)`.
        logger.debug("S3Storage close called (session uses context managers)")
