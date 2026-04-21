"""
File upload service with chunked streaming.
Handles large files without loading into memory.
"""
import os
import asyncio
import httpx
import logging
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import List
from fastapi import UploadFile
from config import settings
from models import FileUploadResult

logger = logging.getLogger(__name__)


class FileUploadService:
    """Service for handling file uploads with streaming"""

    SUPPORTED_FORMATS = ('.csv', '.xls', '.xlsx', '.json', '.txt', '.pdf')

    def __init__(self):
        self.parser_url = settings.parser_url
        self.max_file_size = settings.max_file_size_mb * 1024 * 1024
        self.chunk_size = settings.upload_chunk_size_mb * 1024 * 1024
        self.timeout = settings.parser_timeout_seconds

    async def process_files(self, files: List[UploadFile]) -> List[FileUploadResult]:
        """
        Process multiple files with streaming upload.
        Each file is saved to disk in chunks to avoid memory issues.
        """
        results = []

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            for file in files:
                result = await self._process_single_file(file, client)
                results.append(result)

        return results

    async def _process_single_file(
        self,
        file: UploadFile,
        client: httpx.AsyncClient
    ) -> FileUploadResult:
        """Process a single file with chunked streaming"""

        # Validate filename
        if not file.filename:
            return FileUploadResult(
                filename="unknown",
                status="error",
                detail="Имя файла отсутствует"
            )

        # Type narrowing: from this point filename is guaranteed to be str
        filename: str = file.filename

        # Validate file format
        if not self._is_supported_format(filename):
            return FileUploadResult(
                filename=filename,
                status="error",
                detail=f"Неподдерживаемый формат. Поддерживаются: {', '.join(self.SUPPORTED_FORMATS)}"
            )

        # Save file to disk with streaming
        temp_file_path = None
        try:
            temp_file_path, file_size = await self._save_file_streaming(file)

            if temp_file_path is None:  # File exceeded size limit
                max_size_mb = self.max_file_size // (1024 * 1024)
                return FileUploadResult(
                    filename=filename,
                    status="error",
                    detail=f"Файл слишком большой. Максимальный размер: {max_size_mb}MB"
                )

            logger.info(f"File {filename} saved to {temp_file_path}, size: {file_size / (1024*1024):.2f}MB")

            # Send to parser service
            response = await self._send_to_parser(filename, temp_file_path, file.content_type, client)
            return response

        except httpx.RequestError as e:
            logger.error(f"Connection error for {filename}: {e}")
            return FileUploadResult(
                filename=filename,
                status="error",
                detail="Ошибка соединения с сервисом парсинга. Попробуйте позже."
            )
        except httpx.HTTPStatusError as e:
            logger.error(f"Parser returned error for {filename}: {e.response.text}")
            return FileUploadResult(
                filename=filename,
                status="error",
                detail="Ошибка обработки файла на стороне парсера. Попробуйте позже."
            )
        except Exception as e:
            logger.exception(f"Unexpected error processing {filename}")
            return FileUploadResult(
                filename=filename,
                status="error",
                detail="Ошибка при обработке файла. Попробуйте позже или обратитесь в поддержку."
            )
        finally:
            # Cleanup temporary file
            if temp_file_path and os.path.exists(temp_file_path):
                try:
                    os.unlink(temp_file_path)
                    logger.debug(f"Cleaned up temp file: {temp_file_path}")
                except Exception as e:
                    logger.warning(f"Failed to cleanup temp file {temp_file_path}: {e}")

    async def _save_file_streaming(self, file: UploadFile) -> tuple[str | None, int]:
        """
        Save uploaded file to disk using chunked streaming.
        Returns (temp_file_path, file_size) or (None, 0) if size limit exceeded.
        """
        # Type narrowing: filename is guaranteed to be non-None by caller validation
        assert file.filename is not None, "Filename must be validated before calling this method"

        suffix = Path(file.filename).suffix
        temp_dir = "/tmp" if os.path.exists("/tmp") else None

        with NamedTemporaryFile(delete=False, suffix=suffix, dir=temp_dir) as tmp:
            temp_file_path = tmp.name
            file_size = 0

            while True:
                chunk = await file.read(self.chunk_size)
                if not chunk:
                    break

                file_size += len(chunk)

                # Check size limit
                if file_size > self.max_file_size:
                    os.unlink(temp_file_path)
                    return None, 0

                # Write chunk to disk (non-blocking)
                await asyncio.to_thread(tmp.write, chunk)

        return temp_file_path, file_size

    async def _send_to_parser(
        self,
        filename: str,
        file_path: str,
        content_type: str | None,
        client: httpx.AsyncClient
    ) -> FileUploadResult:
        """Send file to parser service and get task_id using streaming upload"""

        # Stream file to parser without loading into memory
        # httpx automatically streams file handles
        def open_file():
            return open(file_path, 'rb')

        file_handle = await asyncio.to_thread(open_file)

        try:
            # Send file using streaming (httpx automatically chunks large files)
            resp = await client.post(
                f"{self.parser_url}/parse",
                files={"file": (filename, file_handle, content_type or "application/octet-stream")},
            )
            resp.raise_for_status()

            parser_response = resp.json()

            return FileUploadResult(
                filename=filename,
                status=parser_response.get("status", "queued"),
                task_id=parser_response.get("task_id"),
                data=parser_response
            )
        finally:
            # Ensure file handle is closed
            await asyncio.to_thread(file_handle.close)

    def _is_supported_format(self, filename: str) -> bool:
        """Check if file format is supported"""
        return filename.lower().endswith(self.SUPPORTED_FORMATS)
