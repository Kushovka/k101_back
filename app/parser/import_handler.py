"""
Import Handler - внутренняя логика импорта файлов из MinIO

Этот модуль содержит функцию для импорта файлов, которую можно
вызывать как из FastAPI endpoint, так и из auto_import_service.
"""

import logging
import os
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional, Dict, Any

from s3_storage import S3Storage
from parser_service.worker.tasks import parse_file_task

logger = logging.getLogger(__name__)

# Конфигурация
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@postgres:5432/k101_db")


def _get_db_connection_with_retry(db_params: dict, max_retries: int = 5, initial_delay: int = 1):
    """
    Получить подключение к PostgreSQL с retry механизмом

    Args:
        db_params: Параметры подключения к БД
        max_retries: Максимальное количество попыток подключения
        initial_delay: Начальная задержка в секундах (удваивается с каждой попыткой)

    Returns:
        Подключение к PostgreSQL

    Raises:
        Exception: Если не удалось подключиться после всех попыток
    """
    import psycopg2

    delay = initial_delay
    last_error = None

    for attempt in range(max_retries):
        try:
            conn = psycopg2.connect(**db_params)
            if attempt > 0:
                logger.info(f"[IMPORT] Подключение к PostgreSQL успешно установлено после {attempt + 1} попыток")
            return conn
        except (psycopg2.OperationalError, Exception) as e:
            last_error = e
            if attempt < max_retries - 1:
                logger.warning(f"[IMPORT] Ошибка подключения к PostgreSQL (попытка {attempt + 1}/{max_retries}): {e}")
                logger.info(f"[IMPORT] Повторная попытка через {delay} секунд...")
                time.sleep(delay)
                delay *= 2  # Exponential backoff
            else:
                logger.error(f"[IMPORT] Не удалось подключиться к PostgreSQL после {max_retries} попыток: {e}")

    raise last_error


async def import_file_from_minio_internal(
    s3_key: str,
    original_filename: Optional[str] = None,
    user_id: Optional[int] = None
    ) -> Dict[str, Any]:
    """
    Импорт файла из MinIO и запуск Celery-задачи на парсинг.

    Args:
        s3_key: Путь к файлу в MinIO
        original_filename: Оригинальное имя файла
        user_id: ID пользователя (None для системного импорта)

    Returns:
        dict с результатом импорта

    Note:
        file_hash ВСЕГДА вычисляется, так как это обязательное поле в БД (NOT NULL constraint).
        Хеш используется для дедупликации файлов.
    """
    import psycopg2
    from psycopg2.extras import RealDictCursor
    from urllib.parse import urlparse

    if not original_filename:
        original_filename = s3_key.split('/')[-1]

    logger.info(f"[IMPORT] Начало импорта: s3_key={s3_key}, filename={original_filename}")

    try:
        # Инициализация S3Storage
        storage = S3Storage()

        # Проверка наличия файла в MinIO
        if not await storage.file_exists(s3_key):
            logger.error(f"[IMPORT] Файл не найден в MinIO: {s3_key}")
            return {"status": "error", "message": f"File not found in MinIO: {s3_key}"}

        metadata = await storage.get_file_metadata(s3_key)
        file_size = metadata['content_length']
        s3_etag = metadata['etag'].strip('"')

        # Валидация размера файла (минимум 50 байт для корректного CSV)
        MIN_FILE_SIZE = 50
        if file_size < MIN_FILE_SIZE:
            logger.error(f"[IMPORT] Файл слишком мал ({file_size} байт, минимум {MIN_FILE_SIZE}): {s3_key}")
            return {
                "status": "error",
                "message": f"File too small ({file_size} bytes, minimum {MIN_FILE_SIZE} bytes)",
                "file_size": file_size
            }

        # Вычисление хэша файла (ВСЕГДА требуется, так как file_hash NOT NULL в БД)
        # Хеш используется для дедупликации и является обязательным полем
        file_hash = await storage.calculate_hash_from_s3(s3_key)
        logger.info(f"[IMPORT] Вычислен SHA256 hash: {file_hash[:16]}...")

        # Определение типа файла
        ext = Path(original_filename).suffix.lower()
        file_type = 'csv' if ext == '.csv' else 'excel' if ext in ['.xlsx', '.xls'] else 'unknown'

        # Подключение к PostgreSQL
        parsed = urlparse(DATABASE_URL)
        db_params = {
            'host': parsed.hostname,
            'port': parsed.port or 5432,
            'database': parsed.path[1:],
            'user': parsed.username,
            'password': parsed.password
        }

        conn = _get_db_connection_with_retry(db_params)
        try:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                # Проверка по s3_key
                cur.execute(
                    "SELECT id, file_name, processing_status FROM raw_files WHERE s3_key = %s LIMIT 1",
                    (s3_key,)
                )
                existing = cur.fetchone()
                if existing:
                    logger.warning(f"[IMPORT] Файл уже импортирован: {existing['id']}")
                    return {
                        "status": "duplicate",
                        "raw_file_id": str(existing['id']),
                        "message": f"File already imported (s3_key: {s3_key})",
                        "existing_status": existing['processing_status']
                    }

                # Проверка по file_hash
                if file_hash:
                    cur.execute(
                        "SELECT id, file_name, s3_key, processing_status FROM raw_files WHERE file_hash = %s LIMIT 1",
                        (file_hash,)
                    )
                    existing_hash = cur.fetchone()
                    if existing_hash:
                        logger.warning(f"[IMPORT] Найден дубликат по хэшу: {existing_hash['id']}")
                        return {
                            "status": "duplicate",
                            "raw_file_id": str(existing_hash['id']),
                            "message": f"Duplicate file detected (same hash as {existing_hash['s3_key']})",
                            "existing_status": existing_hash['processing_status']
                        }

                # Создание записи в raw_files
                raw_file_id = str(uuid.uuid4())
                cur.execute(
                    """
                    INSERT INTO raw_files (
                        id, file_name, file_type, file_size, file_hash,
                        s3_bucket, s3_key, s3_etag,
                        processing_status, upload_date, uploaded_by_user_id
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (
                        raw_file_id,
                        original_filename,
                        file_type,
                        file_size,
                        file_hash,
                        storage.bucket,
                        s3_key,
                        s3_etag,
                        'pending',
                        datetime.utcnow(),
                        user_id
                    )
                )
                conn.commit()
                logger.info(f"[IMPORT] Создана запись в raw_files: {raw_file_id}")
        finally:
            conn.close()

        # ============================================
        # Global Pause Guard: check Redis flag before dispatching
        # ============================================
        global_paused = False
        try:
            import redis as _redis
            _redis_url = os.getenv("REDIS_URL", "redis://redis:6379/0")
            _r = _redis.from_url(_redis_url, decode_responses=True)
            _pause_data = _r.hgetall("global_parsing_paused")
            if _pause_data.get("paused") == "true":
                global_paused = True
                logger.info(f"[IMPORT] Global pause is active. File saved but parsing not started.")
        except Exception as _redis_err:
            logger.warning(f"[IMPORT] Failed to check global pause flag: {_redis_err}")

        if global_paused:
            # File is saved in raw_files but we don't start a Celery task.
            # Create a parsing_queue entry with status='paused' and pause_reason='global'
            try:
                conn2 = _get_db_connection_with_retry(db_params, max_retries=3)
                try:
                    with conn2.cursor() as cur2:
                        cur2.execute(
                            """
                            INSERT INTO parsing_queue (
                                raw_file_id, celery_task_id, status, priority,
                                queued_at, paused_at, pause_reason
                            ) VALUES (%s, NULL, 'paused', 100, NOW(), NOW(), 'global')
                            """,
                            (raw_file_id,)
                        )

                        # Also update raw_files processing_status
                        cur2.execute(
                            """
                            UPDATE raw_files
                            SET processing_status = 'paused'
                            WHERE id = %s::uuid
                            """,
                            (raw_file_id,)
                        )
                        conn2.commit()
                except Exception:
                    conn2.rollback()
                    raise
                finally:
                    conn2.close()
            except Exception as db_err:
                logger.error(f"[IMPORT] Failed to create paused queue entry: {db_err}")

            return {
                "status": "paused",
                "raw_file_id": raw_file_id,
                "task_id": None,
                "s3_key": s3_key,
                "file_size": file_size,
                "file_hash": file_hash,
                "message": "File saved but parsing paused due to global pause"
            }

        # Запуск Celery-задачи на парсинг (ИСПРАВЛЕНО)
        logger.info(f"[IMPORT] Запуск Celery задачи на парсинг...")
        task = parse_file_task.apply_async(
            args=[], # Позиционные аргументы пусты
            kwargs={
                "raw_file_id": str(raw_file_id),
                "filename": original_filename,
                "s3_key": s3_key
            }
        )

        logger.info(f"[IMPORT] ✅ Файл успешно импортирован: raw_file_id={raw_file_id}, task_id={task.id}")

        return {
            "status": "success",
            "raw_file_id": raw_file_id,
            "task_id": task.id,
            "s3_key": s3_key,
            "file_size": file_size,
            "file_hash": file_hash,
            "message": "File queued for processing"
        }

    except Exception as e:
        logger.error(f"[IMPORT] Ошибка импорта файла {s3_key}: {e}", exc_info=True)
        return {"status": "error", "message": str(e)}