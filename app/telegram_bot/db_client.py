"""
Клиент PostgreSQL для БД метаданных
Обрабатывает таблицы raw_files и entity_extraction_jobs
"""
import asyncpg
from typing import Optional, Dict, Any, List
from uuid import UUID
from datetime import datetime
import logging
import os

logger = logging.getLogger(__name__)

class PostgresClient:
    """Клиент PostgreSQL для метаданных"""

    def __init__(self, dsn: str = None):
        self.dsn = dsn or os.getenv(
            "DB_URL",
            "postgresql://postgres:postgres@postgres:5432/k101_db"
        )
        self.pool: Optional[asyncpg.Pool] = None

    async def connect(self):
        """Create connection pool"""
        if not self.pool:
            self.pool = await asyncpg.create_pool(
                self.dsn,
                min_size=1,
                max_size=10,
                command_timeout=60
            )
            logger.info("[DB] Connected to PostgreSQL with connection pool")

    async def insert_raw_file(
        self,
        file_name: str,
        file_hash: str,
        file_size: int,
        file_type: str,
        s3_bucket: str,
        s3_key: str,
        s3_etag: str = None,
        uploaded_by_user_id: int = None,
        processing_status: str = 'uploaded',
        file_available: bool = True
    ) -> UUID:
        await self.connect()
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow("""
                    INSERT INTO raw_files (
                        file_name, file_hash, file_size, file_type,
                        s3_bucket, s3_key, s3_etag,
                        uploaded_by_user_id, processing_status, file_available
                    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
                    ON CONFLICT (file_hash) DO UPDATE
                    SET updated_at = NOW()
                    RETURNING id
                """, file_name, file_hash, file_size, file_type,
                    s3_bucket, s3_key, s3_etag,
                    uploaded_by_user_id, processing_status, file_available)

                file_id = row['id']
                logger.info(f"[DB] Вставлен raw_file: {file_id}, hash: {file_hash}, file_available: {file_available}")
                return file_id

    async def update_raw_file_status(
        self,
        file_id: UUID,
        status: str,
        error_message: str = None,
        total_rows: int = None,
        valid_rows: int = None,
        invalid_rows: int = None,
        extracted_entities: int = None
    ):
        await self.connect()
        async with self.pool.acquire() as conn:
            async with conn.transaction():

                if status == 'extracting':
                    processing_started_at = datetime.utcnow()
                    processing_completed_at = None
                elif status in ['extracted', 'failed']:
                    processing_started_at = None
                    processing_completed_at = datetime.utcnow()
                else:
                    processing_started_at = None
                    processing_completed_at = None

                await conn.execute("""
                    UPDATE raw_files
                    SET processing_status = $1,
                        error_message = $2,
                        total_rows = COALESCE($3, total_rows),
                        valid_rows = COALESCE($4, valid_rows),
                        invalid_rows = COALESCE($5, invalid_rows),
                        extracted_entities = COALESCE($6, extracted_entities),
                        processing_started_at = COALESCE($7, processing_started_at),
                        processing_completed_at = COALESCE($8, processing_completed_at),
                        updated_at = NOW()
                    WHERE id = $9
                """, status, error_message, total_rows, valid_rows, invalid_rows,
                    extracted_entities, processing_started_at, processing_completed_at, file_id)

    async def get_raw_file(self, file_id: UUID) -> Optional[Dict[str, Any]]:
        """Получить метаданные исходного файла по ID"""
        await self.connect()
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("""
                SELECT * FROM raw_files WHERE id = $1
            """, file_id)

            if row:
                return dict(row)
            return None

    async def get_raw_files(
        self,
        status: str = None,
        date_from: Optional[datetime] = None,
        date_to: Optional[datetime] = None,
        limit: int = 100,
        offset: int = 0
    ) -> List[Dict[str, Any]]:
        """Получить список исходных файлов с опциональной фильтрацией"""
        await self.connect()
        async with self.pool.acquire() as conn:
            # Build dynamic query based on filters
            conditions = []
            params = []
            param_count = 0

            if status:
                param_count += 1
                conditions.append(f"processing_status = ${param_count}")
                params.append(status)

            if date_from:
                param_count += 1
                conditions.append(f"created_at >= ${param_count}")
                params.append(date_from)

            if date_to:
                param_count += 1
                conditions.append(f"created_at <= ${param_count}")
                params.append(date_to)

            where_clause = "WHERE " + " AND ".join(conditions) if conditions else ""

            # Add limit and offset
            param_count += 1
            limit_param = f"${param_count}"
            params.append(limit)

            param_count += 1
            offset_param = f"${param_count}"
            params.append(offset)

            query = f"""
                SELECT * FROM raw_files
                {where_clause}
                ORDER BY created_at DESC
                LIMIT {limit_param} OFFSET {offset_param}
            """

            rows = await conn.fetch(query, *params)
            return [dict(row) for row in rows]

    async def create_extraction_job(
        self,
        raw_file_id: UUID,
        celery_task_id: str = None
    ) -> UUID:
        await self.connect()
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                # Проверяем существование raw_file
                exists = await conn.fetchval("""
                    SELECT EXISTS(SELECT 1 FROM raw_files WHERE id = $1)
                """, raw_file_id)

                if not exists:
                    raise ValueError(f"raw_file_id {raw_file_id} not found in raw_files table")

                row = await conn.fetchrow("""
                    INSERT INTO entity_extraction_jobs (
                        raw_file_id, celery_task_id, status
                    ) VALUES ($1, $2, 'pending')
                    RETURNING id
                """, raw_file_id, celery_task_id)

                return row['id']

    async def update_extraction_job(
        self,
        job_id: UUID,
        status: str,
        entities_extracted: int = None,
        error_message: str = None
    ):
        """Обновить статус задачи извлечения сущностей"""
        await self.connect()
        async with self.pool.acquire() as conn:
            if status == 'running':
                started_at = datetime.utcnow()
                completed_at = None
            elif status in ['completed', 'failed']:
                started_at = None
                completed_at = datetime.utcnow()
            else:
                started_at = None
                completed_at = None

            await conn.execute("""
                UPDATE entity_extraction_jobs
                SET status = $1,
                    entities_extracted = COALESCE($2, entities_extracted),
                    error_message = $3,
                    started_at = COALESCE($4, started_at),
                    completed_at = COALESCE($5, completed_at),
                    duration_seconds = CASE
                        WHEN $5 IS NOT NULL AND started_at IS NOT NULL
                        THEN EXTRACT(EPOCH FROM ($5 - started_at))::INTEGER
                        ELSE duration_seconds
                    END
                WHERE id = $6
            """, status, entities_extracted, error_message,
                 started_at, completed_at, job_id)

            logger.info(f"[DB] Обновлена задача извлечения {job_id}: status={status}")

    async def update_raw_file_reprocessed(
        self,
        file_id: UUID
    ):
        """
        Обновить статус файла после reprocessing

        Устанавливает:
        - processing_status = 'reprocessed'
        - updated_at = NOW()
        """
        await self.connect()
        async with self.pool.acquire() as conn:
            try:
                await conn.execute("""
                    UPDATE raw_files
                    SET processing_status = 'reprocessed',
                        updated_at = NOW()
                    WHERE id = $1
                """, file_id)

                logger.info(f"[DB] Файл {file_id} помечен как reprocessed")
            except Exception as e:
                logger.error(f"[DB] Не удалось обновить reprocessed статус: {e}", exc_info=True)
                raise

    async def update_file_description(
        self,
        file_id: UUID,
        description: str
    ) -> bool:
        """
        Обновить описание файла для пользователей

        Args:
            file_id: UUID файла
            description: Описание базы данных (например: "База клиентов 2024")

        Returns:
            bool: True если успешно
        """
        await self.connect()
        async with self.pool.acquire() as conn:
            try:
                await conn.execute("""
                    UPDATE raw_files
                    SET file_description = $1, updated_at = NOW()
                    WHERE id = $2
                """, description, file_id)
                logger.info(f"[DB] Обновлено описание файла {file_id}: {description}")
                return True
            except Exception as e:
                logger.error(f"[DB] Ошибка обновления описания файла: {e}")
                return False

    async def get_file_with_description(
        self,
        file_id: UUID
    ) -> Optional[Dict[str, Any]]:
        """
        Получить файл с описанием через VIEW

        Returns:
            Dict с полями: id, file_name, file_description, display_name, и др.
        """
        await self.connect()
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("""
                SELECT * FROM files_with_descriptions
                WHERE id = $1
            """, file_id)

            if row:
                return dict(row)
            return None

    async def get_files_with_descriptions(
        self,
        limit: int = 100,
        offset: int = 0,
        status: str = None
    ) -> List[Dict[str, Any]]:
        """
        Получить список файлов с описаниями через VIEW

        Args:
            limit: Максимум записей
            offset: Смещение
            status: Фильтр по статусу (optional)

        Returns:
            List[Dict]: Список файлов с полями:
                - id, file_name, file_description
                - display_name (приоритет: description > file_name)
                - file_size, file_type, processing_status
                - upload_date, created_at, updated_at
        """
        await self.connect()
        async with self.pool.acquire() as conn:
            if status:
                rows = await conn.fetch("""
                    SELECT * FROM files_with_descriptions
                    WHERE processing_status = $1
                    ORDER BY created_at DESC
                    LIMIT $2 OFFSET $3
                """, status, limit, offset)
            else:
                rows = await conn.fetch("""
                    SELECT * FROM files_with_descriptions
                    ORDER BY created_at DESC
                    LIMIT $1 OFFSET $2
                """, limit, offset)

            return [dict(row) for row in rows]

    async def get_files_by_ids(
        self,
        file_ids: List[UUID]
    ) -> List[Dict[str, Any]]:
        """
        Получить файлы по списку ID (batch запрос)

        Args:
            file_ids: Список UUID файлов

        Returns:
            List[Dict]: Файлы с описаниями
        """
        if not file_ids:
            return []

        await self.connect()
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("""
                SELECT * FROM files_with_descriptions
                WHERE id = ANY($1::uuid[])
            """, file_ids)

            return [dict(row) for row in rows]

    async def close(self):
        """Close database connection pool"""
        if self.pool:
            await self.pool.close()
            logger.info("[DB] Closed PostgreSQL connection pool")
