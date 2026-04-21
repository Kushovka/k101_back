"""
Сервис для chunked upload больших файлов.
Поддерживает загрузку файлов по частям с последующей сборкой.
"""
import asyncpg
import asyncio
import hashlib
import logging
import os
from pathlib import Path
from typing import Optional, Dict, Any, List
from uuid import UUID
import uuid
from datetime import datetime, timedelta
from fastapi import UploadFile, HTTPException

logger = logging.getLogger(__name__)


class ChunkedUploadService:
    """Сервис для управления chunked upload"""

    def __init__(self):
        self.db_url = os.getenv(
            "DB_URL",
            "postgresql://postgres:postgres@postgres:5432/k101_db"
        )
        self.chunks_bucket = "upload-chunks"
        self.chunk_storage_path = Path("/tmp/upload_chunks")
        self.chunk_storage_path.mkdir(parents=True, exist_ok=True)

    async def create_upload_session(
        self,
        file_name: str,
        file_size: int,
        file_type: str,
        total_chunks: int,
        chunk_size: int,
        file_hash: Optional[str] = None,
        user_id: Optional[int] = None
    ) -> Dict[str, Any]:
        """
        Создать новую сессию загрузки файла по частям.

        Args:
            file_name: Имя файла
            file_size: Общий размер файла в байтах
            file_type: Тип файла (csv, xlsx, json, txt, pdf, sql)
            total_chunks: Общее количество частей
            chunk_size: Размер одной части в байтах
            file_hash: SHA256 хэш всего файла (опционально)
            user_id: ID пользователя (опционально)

        Returns:
            Dict с информацией о сессии (session_id, expires_at, etc.)
        """
        conn = await asyncpg.connect(self.db_url)
        try:
            row = await conn.fetchrow("""
                INSERT INTO upload_sessions (
                    file_name, file_size, file_type,
                    total_chunks, chunk_size,
                    file_hash, uploaded_by_user_id
                ) VALUES ($1, $2, $3, $4, $5, $6, $7)
                RETURNING id, created_at, expires_at, status
            """, file_name, file_size, file_type,
                 total_chunks, chunk_size,
                 file_hash, user_id)

            session_id = row['id']
            logger.info(
                f"[CHUNKED] Created upload session {session_id} for {file_name} "
                f"({file_size / (1024**3):.2f}GB, {total_chunks} chunks)"
            )

            return {
                "session_id": str(session_id),
                "file_name": file_name,
                "total_chunks": total_chunks,
                "uploaded_chunks": 0,
                "status": row['status'],
                "created_at": row['created_at'].isoformat(),
                "expires_at": row['expires_at'].isoformat()
            }

        except Exception as e:
            logger.error(f"[CHUNKED] Failed to create session: {e}", exc_info=True)
            raise HTTPException(
                status_code=500,
                detail="Failed to create upload session. Please try again later."
            )
        finally:
            await conn.close()

    async def upload_chunk(
        self,
        session_id: str,
        chunk_number: int,
        chunk_file: UploadFile
    ) -> Dict[str, Any]:
        """
        Загрузить один чанк файла.

        Args:
            session_id: ID сессии загрузки
            chunk_number: Номер части (0-indexed)
            chunk_file: Файл с данными части

        Returns:
            Dict с информацией о загруженном чанке
        """
        session_uuid = UUID(session_id)

        # Проверить сессию
        session = await self._get_session(session_uuid)
        if not session:
            raise HTTPException(status_code=404, detail=f"Session {session_id} not found")

        if session['status'] != 'active':
            raise HTTPException(
                status_code=400,
                detail=f"Session {session_id} is not active (status: {session['status']})"
            )

        if session['expires_at'] < datetime.now():
            raise HTTPException(status_code=400, detail=f"Session {session_id} has expired")

        if chunk_number >= session['total_chunks']:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid chunk number {chunk_number} (total chunks: {session['total_chunks']})"
            )

        # Проверить, не загружен ли уже этот чанк
        existing_chunk = await self._get_chunk(session_uuid, chunk_number)
        if existing_chunk:
            logger.info(f"[CHUNKED] Chunk {chunk_number} already uploaded for session {session_id}")
            return {
                "session_id": session_id,
                "chunk_number": chunk_number,
                "status": "already_uploaded",
                "uploaded_at": existing_chunk['uploaded_at'].isoformat()
            }

        # Сохранить чанк на диск
        chunk_dir = self.chunk_storage_path / str(session_id)
        chunk_dir.mkdir(parents=True, exist_ok=True)
        chunk_path = chunk_dir / f"chunk_{chunk_number:06d}"

        chunk_data = await chunk_file.read()
        chunk_size = len(chunk_data)

        # Вычислить MD5 хэш чанка
        chunk_hash = hashlib.md5(chunk_data).hexdigest()

        # Сохранить на диск
        with open(chunk_path, 'wb') as f:
            f.write(chunk_data)

        logger.info(
            f"[CHUNKED] Saved chunk {chunk_number} for session {session_id} "
            f"({chunk_size / (1024**2):.2f}MB, hash: {chunk_hash})"
        )

        # Записать в базу данных
        conn = await asyncpg.connect(self.db_url)
        try:
            s3_key = f"sessions/{session_id}/chunk_{chunk_number:06d}"

            row = await conn.fetchrow("""
                INSERT INTO upload_chunks (
                    session_id, chunk_number, chunk_size,
                    chunk_hash, s3_bucket, s3_key, status
                ) VALUES ($1, $2, $3, $4, $5, $6, 'uploaded')
                RETURNING id, uploaded_at
            """, session_uuid, chunk_number, chunk_size,
                 chunk_hash, self.chunks_bucket, s3_key)

            chunk_id = row['id']
            uploaded_at = row['uploaded_at']

            logger.info(f"[CHUNKED] Recorded chunk {chunk_id} in database")

            # Проверить, все ли чанки загружены
            session = await self._get_session(session_uuid)
            if session['uploaded_chunks'] == session['total_chunks']:
                logger.info(
                    f"[CHUNKED] All chunks uploaded for session {session_id}. "
                    f"Ready for assembly."
                )
                # Можно автоматически запустить сборку
                # await self._trigger_assembly(session_uuid)

            return {
                "session_id": session_id,
                "chunk_number": chunk_number,
                "chunk_id": str(chunk_id),
                "chunk_size": chunk_size,
                "chunk_hash": chunk_hash,
                "status": "uploaded",
                "uploaded_at": uploaded_at.isoformat(),
                "progress": {
                    "uploaded_chunks": session['uploaded_chunks'],
                    "total_chunks": session['total_chunks'],
                    "percent": round((session['uploaded_chunks'] / session['total_chunks']) * 100, 2)
                }
            }

        except asyncpg.UniqueViolationError:
            logger.warning(f"[CHUNKED] Chunk {chunk_number} already exists for session {session_id}")
            raise HTTPException(
                status_code=409,
                detail=f"Chunk {chunk_number} already uploaded"
            )
        except Exception as e:
            logger.error(f"[CHUNKED] Failed to upload chunk: {e}", exc_info=True)
            if chunk_path.exists():
                chunk_path.unlink()
            raise HTTPException(
                status_code=500,
                detail="Failed to upload chunk. Please try again later."
            )
        finally:
            await conn.close()

    async def get_session_status(self, session_id: str) -> Dict[str, Any]:
        """
        Получить статус сессии загрузки.

        Args:
            session_id: ID сессии

        Returns:
            Dict с информацией о сессии
        """
        session_uuid = UUID(session_id)
        session = await self._get_session(session_uuid)

        if not session:
            raise HTTPException(status_code=404, detail=f"Session {session_id} not found")

        # Получить список загруженных чанков
        chunks = await self._get_session_chunks(session_uuid)

        return {
            "session_id": session_id,
            "file_name": session['file_name'],
            "file_size": session['file_size'],
            "file_type": session['file_type'],
            "total_chunks": session['total_chunks'],
            "uploaded_chunks": session['uploaded_chunks'],
            "progress_percent": round((session['uploaded_chunks'] / session['total_chunks']) * 100, 2),
            "status": session['status'],
            "created_at": session['created_at'].isoformat(),
            "expires_at": session['expires_at'].isoformat(),
            "is_complete": session['uploaded_chunks'] == session['total_chunks'],
            "uploaded_chunk_numbers": sorted([chunk['chunk_number'] for chunk in chunks]),
            "missing_chunks": [
                i for i in range(session['total_chunks'])
                if i not in [chunk['chunk_number'] for chunk in chunks]
            ]
        }

    async def assemble_file(self, session_id: str) -> Dict[str, Any]:
        """
        Собрать файл из всех загруженных чанков.

        Args:
            session_id: ID сессии

        Returns:
            Dict с информацией о собранном файле и задаче парсинга
        """
        session_uuid = UUID(session_id)
        session = await self._get_session(session_uuid)

        if not session:
            raise HTTPException(status_code=404, detail=f"Session {session_id} not found")

        if session['status'] != 'active':
            raise HTTPException(
                status_code=400,
                detail=f"Session {session_id} is not active (status: {session['status']})"
            )

        if session['uploaded_chunks'] != session['total_chunks']:
            raise HTTPException(
                status_code=400,
                detail=f"Not all chunks uploaded: {session['uploaded_chunks']}/{session['total_chunks']}"
            )

        # Обновить статус на 'assembling'
        await self._update_session_status(session_uuid, 'assembling')

        try:
            # Собрать файл из чанков
            chunk_dir = self.chunk_storage_path / str(session_id)
            assembled_file = self.chunk_storage_path / f"assembled_{session_id}{Path(session['file_name']).suffix}"

            logger.info(f"[CHUNKED] Assembling file for session {session_id}")

            # Получить все чанки отсортированные по номеру
            chunks = await self._get_session_chunks(session_uuid)
            chunks_sorted = sorted(chunks, key=lambda x: x['chunk_number'])

            # Собрать файл
            with open(assembled_file, 'wb') as outfile:
                for chunk in chunks_sorted:
                    chunk_path = chunk_dir / f"chunk_{chunk['chunk_number']:06d}"
                    if not chunk_path.exists():
                        raise FileNotFoundError(f"Chunk file {chunk_path} not found")

                    with open(chunk_path, 'rb') as infile:
                        outfile.write(infile.read())

            # Проверить размер собранного файла
            assembled_size = assembled_file.stat().st_size
            if assembled_size != session['file_size']:
                logger.error(
                    f"[CHUNKED] Assembled file size mismatch: "
                    f"expected {session['file_size']}, got {assembled_size}"
                )
                raise ValueError(
                    f"File size mismatch: expected {session['file_size']}, got {assembled_size}"
                )

            logger.info(
                f"[CHUNKED] File assembled successfully: {assembled_file} "
                f"({assembled_size / (1024**3):.2f}GB)"
            )

            # Вычислить SHA256 хэш собранного файла
            file_hash = await self._compute_file_hash(assembled_file)
            logger.info(f"[CHUNKED] Computed file hash: {file_hash}")

            # Если был передан хэш при создании сессии, проверить его
            if session['file_hash'] and session['file_hash'] != file_hash:
                logger.error(
                    f"[CHUNKED] File hash mismatch: "
                    f"expected {session['file_hash']}, got {file_hash}"
                )
                raise ValueError(
                    f"File hash mismatch: expected {session['file_hash']}, got {file_hash}"
                )

            # Загрузить собранный файл в MinIO через Parser API
            import httpx

            parser_url = os.getenv("PARSER_URL", "http://parser:8000")

            logger.info(f"[CHUNKED] Uploading assembled file to Parser API: {parser_url}/parse")

            # Открыть собранный файл и отправить на парсинг
            with open(assembled_file, 'rb') as f:
                files = {'file': (session['file_name'], f, 'application/octet-stream')}

                async with httpx.AsyncClient(timeout=300.0) as client:
                    response = await client.post(
                        f"{parser_url}/parse",
                        files=files
                    )
                    response.raise_for_status()
                    parse_result = response.json()

            logger.info(
                f"[CHUNKED] File sent to parser, task_id: {parse_result.get('task_id')}"
            )

            # Обновить статус на 'completed'
            await self._update_session_status(session_uuid, 'completed')

            # Очистить временные файлы
            await self._cleanup_session_chunks(session_uuid, chunk_dir)

            # Удалить собранный файл
            if assembled_file.exists():
                assembled_file.unlink()
                logger.info(f"[CHUNKED] Cleaned up assembled file: {assembled_file}")

            return {
                "session_id": session_id,
                "status": "completed",
                "file_name": session['file_name'],
                "file_size": assembled_size,
                "file_hash": file_hash,
                "assembled_at": datetime.now().isoformat(),
                "task_id": parse_result.get('task_id'),
                "message": "File assembled successfully and queued for processing"
            }

        except Exception as e:
            logger.error(f"[CHUNKED] Failed to assemble file: {e}", exc_info=True)
            await self._update_session_status(session_uuid, 'failed', str(e))
            raise HTTPException(
                status_code=500,
                detail="Failed to assemble file. Please try again later."
            )

    # ============================================
    # Вспомогательные методы
    # ============================================

    async def _get_session(self, session_id: UUID) -> Optional[Dict[str, Any]]:
        """Получить сессию по ID"""
        conn = await asyncpg.connect(self.db_url)
        try:
            row = await conn.fetchrow("""
                SELECT * FROM upload_sessions WHERE id = $1
            """, session_id)

            if row:
                return dict(row)
            return None
        finally:
            await conn.close()

    async def _get_chunk(self, session_id: UUID, chunk_number: int) -> Optional[Dict[str, Any]]:
        """Получить чанк по номеру"""
        conn = await asyncpg.connect(self.db_url)
        try:
            row = await conn.fetchrow("""
                SELECT * FROM upload_chunks
                WHERE session_id = $1 AND chunk_number = $2
            """, session_id, chunk_number)

            if row:
                return dict(row)
            return None
        finally:
            await conn.close()

    async def _get_session_chunks(self, session_id: UUID) -> List[Dict[str, Any]]:
        """Получить все чанки сессии"""
        conn = await asyncpg.connect(self.db_url)
        try:
            rows = await conn.fetch("""
                SELECT * FROM upload_chunks
                WHERE session_id = $1
                ORDER BY chunk_number
            """, session_id)

            return [dict(row) for row in rows]
        finally:
            await conn.close()

    async def _update_session_status(
        self,
        session_id: UUID,
        status: str,
        error_message: Optional[str] = None
    ):
        """Обновить статус сессии"""
        conn = await asyncpg.connect(self.db_url)
        try:
            await conn.execute("""
                UPDATE upload_sessions
                SET status = $1,
                    error_message = $2,
                    completed_at = CASE WHEN $1 IN ('completed', 'failed') THEN NOW() ELSE completed_at END,
                    updated_at = NOW()
                WHERE id = $3
            """, status, error_message, session_id)

            logger.info(f"[CHUNKED] Updated session {session_id} status to {status}")
        finally:
            await conn.close()

    async def _compute_file_hash(self, file_path: Path) -> str:
        """Вычислить SHA256 хэш файла"""
        sha256_hash = hashlib.sha256()
        with open(file_path, 'rb') as f:
            for chunk in iter(lambda: f.read(4096 * 1024), b""):  # 4MB chunks
                sha256_hash.update(chunk)
        return sha256_hash.hexdigest()

    async def _cleanup_session_chunks(self, session_id: UUID, chunk_dir: Path):
        """Удалить временные файлы чанков"""
        try:
            if chunk_dir.exists():
                import shutil
                shutil.rmtree(chunk_dir)
                logger.info(f"[CHUNKED] Cleaned up chunks directory for session {session_id}")
        except Exception as e:
            logger.warning(f"[CHUNKED] Failed to cleanup chunks directory: {e}")

    async def delete_session(self, session_id: str):
        """Удалить сессию и все связанные чанки"""
        session_uuid = UUID(session_id)

        # Удалить файлы чанков с диска
        chunk_dir = self.chunk_storage_path / str(session_id)
        await self._cleanup_session_chunks(session_uuid, chunk_dir)

        # Удалить из базы данных (каскадно удалятся и чанки)
        conn = await asyncpg.connect(self.db_url)
        try:
            await conn.execute("""
                DELETE FROM upload_sessions WHERE id = $1
            """, session_uuid)

            logger.info(f"[CHUNKED] Deleted session {session_id}")
        finally:
            await conn.close()
