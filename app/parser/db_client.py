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
import asyncio
import random

logger = logging.getLogger(__name__)

# Process-level singleton pool — один пул на весь процесс воркера,
# не создаётся заново на каждую задачу
_process_pool: Optional[asyncpg.Pool] = None
_process_pool_dsn: Optional[str] = None


class PostgresClient:
    """Клиент PostgreSQL для метаданных"""

    def __init__(self, dsn: str = None):
        self.dsn = dsn or os.getenv(
            "DB_URL",
            "postgresql://postgres:postgres@postgres:5432/k101_db"
        )
        self.pool: Optional[asyncpg.Pool] = None

    async def connect(self):
        """Reuse process-level connection pool, recreate if event loop changed."""
        global _process_pool, _process_pool_dsn

        current_loop = asyncio.get_running_loop()
        pool_loop = getattr(_process_pool, '_loop', None)
        needs_new_pool = (
            _process_pool is None
            or _process_pool_dsn != self.dsn
            or pool_loop is not current_loop
        )

        if needs_new_pool:
            if _process_pool is not None:
                try:
                    await _process_pool.close()
                except Exception:
                    pass
            _process_pool = await asyncpg.create_pool(
                self.dsn,
                min_size=1,
                max_size=3,
                command_timeout=120
            )
            _process_pool_dsn = self.dsn
            logger.info("[DB] Created process-level PostgreSQL pool")

        self.pool = _process_pool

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
        error_code: str = None,
        total_rows: int = None,
        valid_rows: int = None,
        invalid_rows: int = None,
        extracted_entities: int = None,
        quality_score: float = None,
        needs_review: bool = None,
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
                        error_code = COALESCE($3, error_code),
                        total_rows = COALESCE($4, total_rows),
                        valid_rows = COALESCE($5, valid_rows),
                        invalid_rows = COALESCE($6, invalid_rows),
                        extracted_entities = COALESCE($7, extracted_entities),
                        processing_started_at = COALESCE($8, processing_started_at),
                        processing_completed_at = COALESCE($9, processing_completed_at),
                        quality_score = COALESCE($10, quality_score),
                        needs_review = COALESCE($11, needs_review),
                        updated_at = NOW()
                    WHERE id = $12
                """, status, error_message, error_code, total_rows, valid_rows, invalid_rows,
                    extracted_entities, processing_started_at, processing_completed_at,
                    quality_score, needs_review, file_id)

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
                        raw_file_id, celery_task_id, status, started_at
                    ) VALUES ($1, $2, 'running', NOW())
                    RETURNING id
                """, raw_file_id, celery_task_id)

                return row['id']

    async def update_extraction_job(
        self,
        job_id: UUID,
        status: str,
        entities_extracted: int = None,
        error_message: str = None,
        error_code: str = None,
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
                    error_code = COALESCE($4, error_code),
                    started_at = COALESCE($5, started_at),
                    completed_at = COALESCE($6, completed_at),
                    duration_seconds = CASE
                        WHEN $6 IS NOT NULL AND started_at IS NOT NULL
                        THEN EXTRACT(EPOCH FROM ($6 - started_at))::INTEGER
                        ELSE duration_seconds
                    END
                WHERE id = $7
            """, status, entities_extracted, error_message, error_code,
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

    async def update_file_classification(
        self,
        file_id: UUID,
        file_group: str = None,
        ai_classified: bool = None,
        manually_verified: bool = None,
        classification_details: Dict[str, Any] = None
    ) -> bool:
        """
        Обновить классификацию файла

        Args:
            file_id: UUID файла
            file_group: Группа файла (например: "Личная информация")
            ai_classified: Классифицировано LLM
            manually_verified: Проверено вручную
            classification_details: Детали (confidence, reasoning, etc.)

        Returns:
            bool: True если успешно
        """
        await self.connect()
        async with self.pool.acquire() as conn:
            try:
                import json

                # Строим динамический UPDATE запрос
                updates = []
                values = []
                param_count = 1

                if file_group is not None:
                    updates.append(f"file_group = ${param_count}")
                    values.append(file_group)
                    param_count += 1

                if ai_classified is not None:
                    updates.append(f"ai_classified = ${param_count}")
                    values.append(ai_classified)
                    param_count += 1

                if manually_verified is not None:
                    updates.append(f"manually_verified = ${param_count}")
                    values.append(manually_verified)
                    param_count += 1

                if classification_details is not None:
                    updates.append(f"classification_details = ${param_count}")
                    values.append(json.dumps(classification_details))
                    param_count += 1

                if not updates:
                    logger.warning(f"[DB] Нет полей для обновления классификации файла {file_id}")
                    return False

                updates.append(f"updated_at = NOW()")
                values.append(file_id)

                query = f"""
                    UPDATE raw_files
                    SET {', '.join(updates)}
                    WHERE id = ${param_count}
                """

                await conn.execute(query, *values)

                logger.info(f"[DB] Обновлена классификация файла {file_id}: group={file_group}")
                return True

            except Exception as e:
                logger.error(f"[DB] Ошибка обновления классификации: {e}", exc_info=True)
                return False

    async def get_files_by_group(
        self,
        file_group: str,
        limit: int = 100,
        offset: int = 0
    ) -> List[Dict[str, Any]]:
        """
        Получить файлы определенной группы

        Args:
            file_group: Название группы (например: "Личная информация")
            limit: Максимум файлов
            offset: Смещение

        Returns:
            List[Dict]: Список файлов с классификацией
        """
        await self.connect()
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("""
                SELECT * FROM files_with_classification
                WHERE file_group = $1
                ORDER BY created_at DESC
                LIMIT $2 OFFSET $3
            """, file_group, limit, offset)

            return [dict(row) for row in rows]

    async def get_unverified_classifications(
        self,
        limit: int = 100,
        offset: int = 0
    ) -> List[Dict[str, Any]]:
        """
        Получить файлы с автоклассификацией, требующие проверки

        Returns:
            List[Dict]: Файлы где ai_classified=true И manually_verified=false
        """
        await self.connect()
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("""
                SELECT * FROM files_with_classification
                WHERE classification_status = 'needs_review'
                ORDER BY created_at DESC
                LIMIT $1 OFFSET $2
            """, limit, offset)

            return [dict(row) for row in rows]

    async def get_classification_stats(self) -> List[Dict[str, Any]]:
        """
        Получить статистику по группам файлов

        Returns:
            List[Dict]: Статистика по каждой группе
                - file_group
                - total_files
                - total_size_bytes
                - ai_classified_count
                - manually_verified_count
                - needs_review_count
        """
        await self.connect()
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("""
                SELECT * FROM classification_stats
                ORDER BY total_files DESC
            """)

            return [dict(row) for row in rows]

    async def update_parsing_queue_status(
        self,
        celery_task_id: str,
        status: str,
        error_message: str = None
    ):
        """
        Update parsing queue status by celery_task_id

        Args:
            celery_task_id: Celery task ID
            status: New status (queued, processing, completed, failed, cancelled)
            error_message: Optional error message
        """
        await self.connect()

        if status == 'processing':
            started_at = datetime.utcnow()
            completed_at = None
        elif status in ['completed', 'failed', 'cancelled']:
            started_at = None
            completed_at = datetime.utcnow()
        else:
            started_at = None
            completed_at = None

        for attempt in range(10):
            try:
                async with self.pool.acquire() as conn:
                    await conn.execute("""
                        UPDATE parsing_queue
                        SET status = $1,
                            error_message = $2,
                            started_at = COALESCE($3, started_at),
                            completed_at = COALESCE($4, completed_at)
                        WHERE celery_task_id = $5
                    """, status, error_message, started_at, completed_at, celery_task_id)
                logger.info(f"[DB] Updated parsing_queue for task {celery_task_id}: status={status}")
                return
            except asyncpg.exceptions.DeadlockDetectedError:
                if attempt < 9:
                    # Exponential backoff + jitter для 16 воркеров
                    base = 0.05 * (2 ** min(attempt, 5))
                    delay = base + random.random() * base
                    delay = min(delay, 3.0)
                    await asyncio.sleep(delay)
                    logger.warning(f"[DB] Deadlock on parsing_queue update, retry {attempt + 1}/10")
                else:
                    raise

    # ============================================
    # Dataset Methods
    # ============================================

    async def create_dataset(
        self,
        dataset_name: str,
        description: str = None,
        created_by_user_id: int = None
    ) -> UUID:
        """Create a new dataset and return its UUID"""
        await self.connect()
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("""
                INSERT INTO datasets (dataset_name, description, created_by_user_id)
                VALUES ($1, $2, $3)
                RETURNING id
            """, dataset_name, description, created_by_user_id)
            dataset_id = row['id']
            logger.info(f"[DB] Created dataset: {dataset_id}, name={dataset_name}")
            return dataset_id

    async def get_dataset(self, dataset_id: UUID) -> Optional[Dict[str, Any]]:
        """Get dataset by ID"""
        await self.connect()
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("""
                SELECT * FROM datasets WHERE id = $1
            """, dataset_id)
            return dict(row) if row else None

    async def get_datasets(
        self,
        limit: int = 100,
        offset: int = 0,
        created_by_user_id: int = None
    ) -> List[Dict[str, Any]]:
        """Get list of datasets"""
        await self.connect()
        async with self.pool.acquire() as conn:
            if created_by_user_id is not None:
                rows = await conn.fetch("""
                    SELECT * FROM datasets
                    WHERE created_by_user_id = $1
                    ORDER BY created_at DESC
                    LIMIT $2 OFFSET $3
                """, created_by_user_id, limit, offset)
            else:
                rows = await conn.fetch("""
                    SELECT * FROM datasets
                    ORDER BY created_at DESC
                    LIMIT $1 OFFSET $2
                """, limit, offset)
            return [dict(row) for row in rows]

    async def add_file_to_dataset(
        self,
        dataset_id: UUID,
        raw_file_id: UUID,
        linking_column_name: str = None,
        linking_column_index: int = None,
        upload_order: int = 0,
        file_role: str = 'secondary'
    ) -> UUID:
        """Add a file to a dataset"""
        await self.connect()
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow("""
                    INSERT INTO dataset_files (
                        dataset_id, raw_file_id, linking_column_name,
                        linking_column_index, upload_order, file_role
                    ) VALUES ($1, $2, $3, $4, $5, $6)
                    ON CONFLICT (raw_file_id) DO UPDATE
                    SET dataset_id = $1, linking_column_name = $3,
                        linking_column_index = $4, upload_order = $5, file_role = $6
                    RETURNING id
                """, dataset_id, raw_file_id, linking_column_name,
                    linking_column_index, upload_order, file_role)

                # Update raw_files denormalized column
                await conn.execute("""
                    UPDATE raw_files SET dataset_id = $1, updated_at = NOW() WHERE id = $2
                """, dataset_id, raw_file_id)

                # Update total_files count
                await conn.execute("""
                    UPDATE datasets
                    SET total_files = (SELECT COUNT(*) FROM dataset_files WHERE dataset_id = $1),
                        updated_at = NOW()
                    WHERE id = $1
                """, dataset_id)

                logger.info(f"[DB] Added file {raw_file_id} to dataset {dataset_id}")
                return row['id']

    async def get_dataset_files(self, dataset_id: UUID) -> List[Dict[str, Any]]:
        """Get all files in a dataset with raw_files info"""
        await self.connect()
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("""
                SELECT df.*, rf.file_name, rf.file_type, rf.file_size,
                       rf.processing_status, rf.total_rows, rf.valid_rows
                FROM dataset_files df
                JOIN raw_files rf ON rf.id = df.raw_file_id
                WHERE df.dataset_id = $1
                ORDER BY df.upload_order
            """, dataset_id)
            return [dict(row) for row in rows]

    async def update_dataset_status(
        self,
        dataset_id: UUID,
        status: str,
        error_message: str = None,
        unique_linking_ids: int = None,
        merged_entities_count: int = None,
        unlinked_rows_count: int = None,
        merge_celery_task_id: str = None
    ):
        """Update dataset status and statistics"""
        await self.connect()
        async with self.pool.acquire() as conn:
            await conn.execute("""
                UPDATE datasets
                SET status = $1,
                    error_message = $2,
                    unique_linking_ids = COALESCE($3, unique_linking_ids),
                    merged_entities_count = COALESCE($4, merged_entities_count),
                    unlinked_rows_count = COALESCE($5, unlinked_rows_count),
                    merge_celery_task_id = COALESCE($6, merge_celery_task_id),
                    updated_at = NOW()
                WHERE id = $7
            """, status, error_message, unique_linking_ids,
                merged_entities_count, unlinked_rows_count,
                merge_celery_task_id, dataset_id)
            logger.info(f"[DB] Updated dataset {dataset_id}: status={status}")

    async def update_dataset_linking_column(
        self,
        dataset_id: UUID,
        linking_column_name: str,
        confirmed: bool = False,
        auto_detected_columns: dict = None
    ):
        """Update the linking column for a dataset"""
        await self.connect()
        import json
        async with self.pool.acquire() as conn:
            await conn.execute("""
                UPDATE datasets
                SET linking_column_name = $1,
                    linking_column_confirmed = $2,
                    auto_detected_columns = $3,
                    updated_at = NOW()
                WHERE id = $4
            """, linking_column_name, confirmed,
                json.dumps(auto_detected_columns) if auto_detected_columns else None,
                dataset_id)
            logger.info(f"[DB] Updated linking column for dataset {dataset_id}: {linking_column_name}, confirmed={confirmed}")

    async def update_dataset_file_stats(
        self,
        dataset_file_id: UUID,
        rows_linked: int = None,
        rows_unlinked: int = None,
        linking_column_name: str = None
    ):
        """Update per-file stats after merge"""
        await self.connect()
        async with self.pool.acquire() as conn:
            await conn.execute("""
                UPDATE dataset_files
                SET rows_linked = COALESCE($1, rows_linked),
                    rows_unlinked = COALESCE($2, rows_unlinked),
                    linking_column_name = COALESCE($3, linking_column_name)
                WHERE id = $4
            """, rows_linked, rows_unlinked, linking_column_name, dataset_file_id)

    async def set_file_linking_column(
        self,
        raw_file_id: UUID,
        linking_column_name: str,
    ) -> None:
        """Set linking column name for a specific file in dataset_files by raw_file_id"""
        await self.connect()
        async with self.pool.acquire() as conn:
            await conn.execute("""
                UPDATE dataset_files
                SET linking_column_name = $1, updated_at = NOW()
                WHERE raw_file_id = $2
            """, linking_column_name, raw_file_id)
            logger.info(f"[DB] Set linking_column={linking_column_name} for file {raw_file_id}")

    async def check_all_dataset_files_parsed(self, dataset_id: UUID) -> bool:
        """Check if all files in a dataset have been parsed (status='extracted')"""
        await self.connect()
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("""
                SELECT
                    COUNT(*) as total,
                    COUNT(*) FILTER (WHERE rf.processing_status = 'extracted') as parsed
                FROM dataset_files df
                JOIN raw_files rf ON rf.id = df.raw_file_id
                WHERE df.dataset_id = $1
            """, dataset_id)
            total = row['total']
            parsed = row['parsed']
            return total > 0 and total == parsed

    async def close(self):
        """Close database connection pool"""
        global _process_pool, _process_pool_dsn
        if self.pool:
            pool = self.pool
            self.pool = None
            if pool is _process_pool:
                _process_pool = None
                _process_pool_dsn = None
            await pool.close()
            logger.info("[DB] Closed PostgreSQL connection pool")
