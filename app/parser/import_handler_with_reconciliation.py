"""
Import Handler с функцией сопоставления (reconciliation) файлов

Этот модуль добавляет логику поиска существующих файлов по содержимому в OpenSearch.
При загрузке файла:
1. Читает первые строки
2. Ищет их в OpenSearch
3. Если найдены - использует существующий raw_file_id и пропускает парсинг
4. Если не найдены - создает новую запись и парсит
"""

import logging
import os
import time
import uuid
import tempfile
import pandas as pd
from datetime import datetime
from pathlib import Path
from typing import Optional, Dict, Any, List

from s3_storage import S3Storage
from parser_service.worker.tasks import parse_file_task

logger = logging.getLogger(__name__)

# Конфигурация
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@postgres:5432/k101_db")
OPENSEARCH_HOST = os.getenv("OPENSEARCH_HOST", "opensearch")
OPENSEARCH_PORT = int(os.getenv("OPENSEARCH_PORT", "9200"))

# Количество строк для проверки совпадений
RECONCILIATION_SAMPLE_SIZE = int(os.getenv("RECONCILIATION_SAMPLE_SIZE", "20"))


def _get_db_connection_with_retry(db_params: dict, max_retries: int = 5, initial_delay: int = 1):
    """
    Получить подключение к PostgreSQL с retry механизмом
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
                delay *= 2
            else:
                logger.error(f"[IMPORT] Не удалось подключиться к PostgreSQL после {max_retries} попыток: {e}")

    raise last_error


async def parse_sample_records(file_path: Path, sample_size: int = 20) -> List[Dict]:
    """
    Парсит первые N строк из файла

    Args:
        file_path: Путь к файлу
        sample_size: Количество строк для чтения

    Returns:
        Список словарей с данными
    """
    try:
        ext = file_path.suffix.lower()

        if ext == '.csv':
            # Читаем CSV
            df = pd.read_csv(file_path, nrows=sample_size, encoding='utf-8', on_bad_lines='skip')
        elif ext in ['.xlsx', '.xls']:
            # Читаем Excel
            df = pd.read_excel(file_path, nrows=sample_size)
        else:
            logger.warning(f"[RECONCILIATION] Unsupported file format: {ext}")
            return []

        # Конвертируем в список словарей
        records = df.to_dict('records')
        logger.info(f"[RECONCILIATION] Parsed {len(records)} sample records from {file_path.name}")
        return records

    except Exception as e:
        logger.error(f"[RECONCILIATION] Failed to parse sample records: {e}", exc_info=True)
        return []


async def find_existing_raw_file_id_in_opensearch(records: List[Dict]) -> Optional[str]:
    """
    Ищет существующие записи в OpenSearch по уникальным полям

    Args:
        records: Список записей из файла

    Returns:
        raw_file_id если найдено совпадение, иначе None
    """
    if not records:
        return None

    try:
        from opensearchpy import OpenSearch

        # Подключение к OpenSearch
        os_client = OpenSearch(
            hosts=[{'host': OPENSEARCH_HOST, 'port': OPENSEARCH_PORT}],
            http_compress=True,
            use_ssl=False,
            verify_certs=False,
            timeout=10
        )

        # Уникальные поля для поиска (в порядке приоритета)
        unique_fields = ['phone', 'email', 'snils', 'ipn']

        # Собираем значения из записей
        search_values = {}
        for field in unique_fields:
            values = []
            for record in records:
                value = record.get(field)
                if value and str(value).strip():
                    # Нормализуем значение
                    normalized = str(value).strip()
                    if field == 'phone':
                        # Убираем все кроме цифр и +
                        normalized = ''.join(c for c in normalized if c.isdigit() or c == '+')
                    values.append(normalized)

            if values:
                search_values[field] = list(set(values))[:10]  # Максимум 10 уникальных значений

        if not search_values:
            logger.info("[RECONCILIATION] No unique fields found for search")
            return None

        logger.info(f"[RECONCILIATION] Searching OpenSearch with fields: {list(search_values.keys())}")

        # Строим запрос: ищем документы с совпадениями по любому из полей
        should_queries = []
        for field, values in search_values.items():
            for value in values:
                should_queries.append({
                    "term": {
                        f"{field}.keyword": value
                    }
                })

        if not should_queries:
            return None

        # Выполняем поиск
        response = os_client.search(
            index="parsed_files",
            body={
                "size": 10,
                "query": {
                    "bool": {
                        "should": should_queries,
                        "minimum_should_match": 1
                    }
                },
                "aggs": {
                    "file_ids": {
                        "terms": {
                            "field": "raw_file_id.keyword",
                            "size": 5
                        }
                    }
                }
            }
        )

        total_hits = response['hits']['total']['value']
        if total_hits == 0:
            logger.info("[RECONCILIATION] No matches found in OpenSearch")
            return None

        # Получаем самый частый raw_file_id
        buckets = response['aggregations']['file_ids']['buckets']
        if not buckets:
            return None

        top_file_id = buckets[0]['key']
        match_count = buckets[0]['doc_count']

        logger.info(f"[RECONCILIATION] ✅ Found existing file: {top_file_id} ({match_count} matching records)")

        # Проверяем что совпадений достаточно (хотя бы 50% от sample)
        match_ratio = match_count / len(records)
        if match_ratio < 0.3:
            logger.warning(f"[RECONCILIATION] Low match ratio {match_ratio:.1%}, treating as new file")
            return None

        return top_file_id

    except Exception as e:
        logger.error(f"[RECONCILIATION] Error searching OpenSearch: {e}", exc_info=True)
        return None


async def import_file_from_minio_internal(
    s3_key: str,
    original_filename: Optional[str] = None,
    user_id: Optional[int] = None,
    enable_reconciliation: bool = True
    ) -> Dict[str, Any]:
    """
    Импорт файла из MinIO с возможностью сопоставления существующих файлов

    Args:
        s3_key: Путь к файлу в MinIO
        original_filename: Оригинальное имя файла
        user_id: ID пользователя
        enable_reconciliation: Включить ли поиск существующих файлов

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
    logger.info(f"[IMPORT] Reconciliation enabled: {enable_reconciliation}")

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

        # Валидация размера файла
        MIN_FILE_SIZE = 50
        if file_size < MIN_FILE_SIZE:
            logger.error(f"[IMPORT] Файл слишком мал ({file_size} байт): {s3_key}")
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
        existing_raw_file_id = None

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

                # ========== RECONCILIATION: Поиск существующего файла в OpenSearch ==========
                if enable_reconciliation and file_type in ['csv', 'excel']:
                    logger.info("[RECONCILIATION] Downloading file to check for existing data...")

                    # Скачиваем файл временно
                    with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp_file:
                        temp_path = Path(tmp_file.name)

                    try:
                        await storage.download_file(s3_key=s3_key, local_path=str(temp_path))
                        logger.info(f"[RECONCILIATION] File downloaded to {temp_path}")

                        # Парсим первые строки
                        sample_records = await parse_sample_records(temp_path, RECONCILIATION_SAMPLE_SIZE)

                        if sample_records:
                            # Ищем в OpenSearch
                            existing_raw_file_id = await find_existing_raw_file_id_in_opensearch(sample_records)

                    finally:
                        # Удаляем временный файл
                        if temp_path.exists():
                            temp_path.unlink()

                # ========== Создание или обновление записи ==========
                if existing_raw_file_id:
                    # Файл найден в OpenSearch - обновляем метаданные
                    logger.info(f"[RECONCILIATION] ✅ Updating existing file: {existing_raw_file_id}")

                    cur.execute(
                        """
                        UPDATE raw_files
                        SET file_name = %s,
                            s3_bucket = %s,
                            s3_key = %s,
                            s3_etag = %s,
                            file_size = %s,
                            file_hash = %s,
                            updated_at = %s
                        WHERE id = %s
                        RETURNING processing_status
                        """,
                        (
                            original_filename,
                            storage.bucket,
                            s3_key,
                            s3_etag,
                            file_size,
                            file_hash,
                            datetime.utcnow(),
                            existing_raw_file_id
                        )
                    )

                    result = cur.fetchone()
                    conn.commit()

                    if result:
                        processing_status = result['processing_status']
                        logger.info(f"[RECONCILIATION] ✅ Метаданные обновлены. Status: {processing_status}")

                        return {
                            "status": "reconciled",
                            "raw_file_id": existing_raw_file_id,
                            "message": f"File matched with existing data in OpenSearch. Metadata updated. Parsing skipped.",
                            "processing_status": processing_status,
                            "s3_key": s3_key
                        }
                    else:
                        logger.warning(f"[RECONCILIATION] Failed to update - file not found: {existing_raw_file_id}")
                        # Продолжаем как новый файл
                        existing_raw_file_id = None

                # Создание новой записи
                if not existing_raw_file_id:
                    raw_file_id = str(uuid.uuid4())
                    logger.info(f"[IMPORT] Creating new raw_files record: {raw_file_id}")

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

                    # Запуск Celery-задачи на парсинг
                    logger.info(f"[IMPORT] Запуск Celery задачи на парсинг...")
                    task = parse_file_task.apply_async(
                        args=[],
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

        finally:
            conn.close()

    except Exception as e:
        logger.error(f"[IMPORT] Ошибка импорта файла {s3_key}: {e}", exc_info=True)
        return {"status": "error", "message": str(e)}
