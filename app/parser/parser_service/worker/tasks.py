import sys
from pathlib import Path as PathLib
import asyncio
import logging
import shutil
from pathlib import Path
import os
import time

# Добавляем родительскую директорию для импортов
sys.path.insert(0, str(PathLib(__file__).parent.parent.parent))

from celery_app import celery_app
from parser_service.universal_parser.universal_parser import UniversalParser
from parser_service.utils.opensearch_utils import bulk_store_to_opensearch, get_opensearch_client
from parser_service.exceptions import (
    ParserError,
    NoValidDataError,
)

# Мини-ELT Phase 1: S3 и PostgreSQL клиенты
from s3_storage import S3Storage
from db_client import PostgresClient

# Мини-ELT Phase 2: Entity Extractor и Source Tracker
from entity_extractor import EntityExtractor
from source_tracking import SourceTracker

# Redis progress cache
import progress_cache

logger = logging.getLogger(__name__)
parser = UniversalParser()

# Директория для неудачных файлов
FAILED_FILES_DIR = Path(__file__).parent.parent.parent / "failed_files"
FAILED_FILES_DIR.mkdir(exist_ok=True)

# SSD кеш для быстрого парсинга (примонтирован к SSD в docker-compose)
SSD_CACHE_DIR = Path(os.getenv("SSD_CACHE_DIR", "/app/ssd_cache"))
SSD_CACHE_DIR.mkdir(exist_ok=True)

# Размер batch для bulk операций (адаптивный на основе размера файла)
DEFAULT_BATCH_SIZE = int(os.getenv("BULK_BATCH_SIZE", "2000"))  # Увеличено с 500 до 2000

# Порог заполнения диска SSD кеша в % (начать эвикцию если диск заполнен больше)
SSD_CACHE_DISK_THRESHOLD = int(os.getenv("SSD_CACHE_DISK_THRESHOLD_PCT", "90"))

# Порог размера файла для выбора стратегии подсчёта строк (10 MB)
SMALL_FILE_THRESHOLD = 10_000_000  # 10 MB

# Порог качества: если доля строк с идентификаторами (email/phone/snils/ipn)
# ниже этого значения — файл помечается needs_review=True
QUALITY_REVIEW_THRESHOLD = float(os.getenv("QUALITY_REVIEW_THRESHOLD", "0.40"))

# Поля, наличие хотя бы одного из которых считается «строгим идентификатором»
_IDENTIFIER_FIELDS = frozenset({"email", "phone", "snils", "ipn"})

# Module-level cache: проверяем готовность индекса не чаще раза в 30 минут.
_opensearch_index_last_checked: float = 0.0
_OPENSEARCH_INDEX_CHECK_INTERVAL: float = 1800.0  # 30 минут


async def wait_for_index_ready(max_retries: int = 120, delay: int = 60):
    """
    Ожидает готовности индекса OpenSearch для парсинга данных.
    Проверяет, что индекс не в состоянии инициализации.

    Индекс может инициализироваться около 40 минут, поэтому ждем долго.

    Args:
        max_retries: Максимальное количество попыток проверки (по умолчанию 120)
        delay: Задержка между попытками в секундах (по умолчанию 60 секунд)

    Returns:
        True если индекс готов, False если превышено количество попыток

    Note:
        По умолчанию ждет до 2 часов (120 попыток × 60 секунд = 7200 секунд = 120 минут)
        Результат кэшируется на уровне процесса — проверка не чаще раза в 30 минут.
    """
    global _opensearch_index_last_checked
    if time.monotonic() - _opensearch_index_last_checked < _OPENSEARCH_INDEX_CHECK_INTERVAL:
        return True

    client = get_opensearch_client()

    try:
        for attempt in range(1, max_retries + 1):
            try:
                # Проверяем здоровье кластера
                health = await client.cluster.health(wait_for_status='yellow', timeout=5)
                status = health.get('status')
                initializing_shards = health.get('initializing_shards', 0)

                # Индекс готов, если статус green/yellow и нет инициализирующихся шардов
                if status in ['green', 'yellow'] and initializing_shards == 0:
                    logger.info(f"[OPENSEARCH] ✅ Index ready! Status: {status}, initializing_shards: {initializing_shards}")
                    _opensearch_index_last_checked = time.monotonic()
                    return True
                else:
                    elapsed_minutes = (attempt * delay) / 60
                    logger.warning(
                        f"[OPENSEARCH] ⏳ Attempt {attempt}/{max_retries} ({elapsed_minutes:.1f} min elapsed): "
                        f"Index not ready yet (status: {status}, initializing_shards: {initializing_shards}). "
                        f"Waiting {delay}s before next check..."
                    )
                    if attempt < max_retries:
                        await asyncio.sleep(delay)

            except Exception as e:
                elapsed_minutes = (attempt * delay) / 60
                logger.warning(
                    f"[OPENSEARCH] ⚠️ Attempt {attempt}/{max_retries} ({elapsed_minutes:.1f} min elapsed): "
                    f"Error checking index status: {e}. Waiting {delay}s before next check..."
                )
                if attempt < max_retries:
                    await asyncio.sleep(delay)

        logger.error(f"[OPENSEARCH] ❌ Index not ready after {max_retries} attempts ({(max_retries * delay) / 60:.1f} minutes)")
        return False

    finally:
        await client.close()


def calculate_optimal_batch_size(file_size_bytes: int) -> int:
    """
    Вычисляет оптимальный batch size на основе размера файла.

    Стратегия:
    - Маленькие файлы (<1MB): batch 1000 (быстрая обработка)
    - Средние файлы (1-10MB): batch 2000 (баланс)
    - Большие файлы (10-100MB): batch 5000 (меньше запросов к OpenSearch)
    - Огромные файлы (>100MB): batch 10000 (максимальная эффективность)

    Args:
        file_size_bytes: Размер файла в байтах

    Returns:
        Оптимальный batch size
    """
    file_size_mb = file_size_bytes / (1024 * 1024)

    if file_size_mb < 1:
        return 2000
    elif file_size_mb < 10:
        return 5000
    elif file_size_mb < 100:
        return 10000
    else:
        return 15000


def quick_count_rows(file_path: Path) -> int:
    """
    Быстрый подсчёт строк в файле БЕЗ полного парсинга.
    Используется для маленьких файлов (<10 MB) чтобы сразу показать total_rows.

    Args:
        file_path: Путь к файлу

    Returns:
        Примерное количество строк (для CSV/TXT) или 0 если не удалось посчитать
    """
    try:
        file_ext = file_path.suffix.lower()

        if file_ext in ['.csv', '.txt', '.sql']:
            # Для текстовых файлов - просто считаем строки
            with open(file_path, 'rb') as f:
                # Оптимизация: читаем большими чанками и считаем \n
                count = sum(chunk.count(b'\n') for chunk in iter(lambda: f.read(1024 * 1024), b''))
                # Вычитаем 1 если есть заголовок (приблизительно)
                return max(0, count - 1)

        elif file_ext in ['.xlsx', '.xls', '.xlsb']:
            # Для Excel - используем openpyxl/xlrd для быстрого подсчёта
            try:
                import openpyxl
                wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
                sheet = wb.active
                # max_row даёт быстрый подсчёт без чтения всех данных
                row_count = sheet.max_row
                wb.close()
                return max(0, row_count - 1)  # Вычитаем заголовок
            except Exception as e:
                logger.warning(f"[COUNT] Failed to count Excel rows: {e}")
                return 0

        else:
            # PDF и другие форматы - не считаем (слишком сложно)
            return 0

    except Exception as e:
        logger.warning(f"[COUNT] Failed to count rows in {file_path}: {e}")
        return 0


def calculate_adaptive_interval(records_count: int) -> int:
    """
    Вычисляет адаптивный интервал обновления прогресса в БД.
    Для больших файлов - реже обновляем, для маленьких - чаще.

    ОПТИМИЗИРОВАНО: Уменьшено количество обновлений БД в 2-4 раза для снижения нагрузки на PostgreSQL.

    Args:
        records_count: Текущее количество обработанных записей

    Returns:
        Интервал в количестве записей между обновлениями БД
    """
    if records_count < 10_000:
        return 2_000        # До 10k - каждые 2k (было 500, реже в 4 раза)
    elif records_count < 100_000:
        return 10_000       # 10k-100k - каждые 10k (было 5k, реже в 2 раза)
    elif records_count < 1_000_000:
        return 50_000       # 100k-1M - каждые 50k (без изменений)
    else:
        return 100_000      # >1M - каждые 100k (без изменений)


def calculate_update_interval(total_rows: int, target_updates: int = 20) -> int:
    """
    Вычисляет интервал обновления на основе известного total_rows.
    Цель: сделать примерно target_updates обновлений за весь парсинг (каждые 5%).

    Args:
        total_rows: Общее количество строк в файле
        target_updates: Желаемое количество обновлений (по умолчанию 20 = каждые 5%)

    Returns:
        Интервал в количестве записей
    """
    if total_rows <= 0:
        return 500

    interval = max(500, total_rows // target_updates)
    # Ограничиваем максимум 100k, чтобы не ждать слишком долго
    return min(interval, 100_000)


async def verify_opensearch_data_indexed(raw_file_id: str, postgres: PostgresClient) -> bool:
    """
    Проверяет, что данные файла были успешно проиндексированы в OpenSearch.
    Обновляет флаг opensearch_verified в БД.

    Args:
        raw_file_id: UUID файла для проверки
        postgres: PostgreSQL клиент для обновления статуса

    Returns:
        True если данные найдены, False если нет
    """
    try:
        from parser_service.utils.opensearch_utils import get_opensearch_client

        client = get_opensearch_client()

        try:
            # Запрос к OpenSearch: проверяем наличие записей с этим raw_file_id
            query = {
                "query": {
                    "bool": {
                        "should": [
                            {"term": {"raw_file_id": raw_file_id}},
                            {"term": {"raw_file_id.keyword": raw_file_id}},
                            {"match": {"raw_file_id": raw_file_id}}
                        ],
                        "minimum_should_match": 1
                    }
                },
                "size": 0,  # Нам нужен только count
                "track_total_hits": True
            }

            response = await client.search(
                index="parsed_files",
                body=query
            )

            total_hits = response.get("hits", {}).get("total", {})
            records_count = total_hits.get("value", 0) if isinstance(total_hits, dict) else total_hits

            if records_count > 0:
                logger.info(f"[VERIFY] ✅ OpenSearch verification successful: {records_count} records found for file {raw_file_id}")

                # Обновляем флаг opensearch_verified в БД
                await postgres.connect()
                async with postgres.pool.acquire() as conn:
                    await conn.execute("""
                        UPDATE raw_files
                        SET opensearch_verified = TRUE,
                            updated_at = NOW()
                        WHERE id = $1::uuid
                    """, raw_file_id)

                return True
            else:
                logger.warning(f"[VERIFY] ❌ OpenSearch verification failed: no records found for file {raw_file_id}")

                # Отмечаем как не верифицированный
                await postgres.connect()
                async with postgres.pool.acquire() as conn:
                    await conn.execute("""
                        UPDATE raw_files
                        SET opensearch_verified = FALSE,
                            updated_at = NOW()
                        WHERE id = $1::uuid
                    """, raw_file_id)

                return False

        finally:
            await client.close()

    except Exception as e:
        logger.error(f"[VERIFY] Error verifying OpenSearch data for file {raw_file_id}: {e}", exc_info=True)

        # При ошибке помечаем как не верифицированный
        try:
            await postgres.connect()
            async with postgres.pool.acquire() as conn:
                await conn.execute("""
                    UPDATE raw_files
                    SET opensearch_verified = FALSE,
                        updated_at = NOW()
                    WHERE id = $1::uuid
                """, raw_file_id)
        except Exception as db_err:
            logger.error(f"[VERIFY] Failed to update verification status: {db_err}")

        return False


def cleanup_old_ssd_cache_files():
    """
    Очистка файлов из SSD кеша по давлению диска.
    Удаляет самые старые файлы (LRU) только если диск заполнен >= SSD_CACHE_DISK_THRESHOLD%.
    TTL не используется — парсинг крупных файлов может длиться часами.
    """
    try:
        disk = shutil.disk_usage(SSD_CACHE_DIR)
        disk_pct = disk.used * 100 // disk.total

        if disk_pct < SSD_CACHE_DISK_THRESHOLD:
            return

        logger.warning(
            f"[SSD_CACHE] Disk {disk_pct}% full (threshold {SSD_CACHE_DISK_THRESHOLD}%) "
            f"— evicting oldest cache files"
        )

        files = []
        for file_path in SSD_CACHE_DIR.glob("*"):
            if file_path.is_file():
                try:
                    stat = file_path.stat()
                    files.append((file_path, stat.st_mtime, stat.st_size))
                except Exception:
                    pass

        # Удаляем по LRU пока диск не освободится ниже порога
        files.sort(key=lambda x: x[1])
        cleaned_count = 0
        cleaned_size = 0
        for file_path, _, size in files:
            disk = shutil.disk_usage(SSD_CACHE_DIR)
            if disk.used * 100 // disk.total < SSD_CACHE_DISK_THRESHOLD:
                break
            try:
                file_path.unlink()
                cleaned_count += 1
                cleaned_size += size
                logger.info(f"[SSD_CACHE] Evicted: {file_path.name} ({size/1024**2:.1f} MB)")
            except Exception as e:
                logger.warning(f"[SSD_CACHE] Failed to evict {file_path.name}: {e}")

        if cleaned_count > 0:
            logger.info(f"[SSD_CACHE] Evicted {cleaned_count} files, {cleaned_size/1024**2:.1f} MB freed")

    except Exception as e:
        logger.warning(f"[SSD_CACHE] Cleanup failed: {e}")


# ============================================
# Phase 2: Extract Entities Task
# ============================================
@celery_app.task(name="extract_entities_task", bind=True)
def extract_entities_task(self, raw_file_id: str, filename: str, existing_job_id: str = None):
    async def _run():
        logger.info(f"[ENTITY] ========== НАЧАЛО ENTITY EXTRACTION ==========")
        logger.info(f"[ENTITY] raw_file_id: {raw_file_id}")
        logger.info(f"[ENTITY] filename: {filename}")

        # 🔧 Ожидаем готовности индекса OpenSearch перед извлечением сущностей
        logger.info("[ENTITY] Checking OpenSearch index readiness (may take up to 2 hours if index is initializing)...")
        index_ready = await wait_for_index_ready()

        if not index_ready:
            error_msg = "OpenSearch index not ready for entity extraction after 2 hours of waiting"
            logger.error(f"[ENTITY] {error_msg}")
            raise Exception(error_msg)

        logger.info("[ENTITY] ✅ OpenSearch index is ready, starting entity extraction...")

        extractor = EntityExtractor()
        tracker = SourceTracker()
        postgres = PostgresClient()
        job_id = existing_job_id

        try:
            if not job_id:
                job_id = await postgres.create_extraction_job(raw_file_id, self.request.id)
                await postgres.update_extraction_job(job_id, 'running')
                logger.info(f"[ENTITY] ✅ Создана extraction job: {job_id}")
            else:
                logger.info(f"[ENTITY] Используется существующий job_id: {job_id}")

            entities = await extractor.extract_from_parsed_files(
                raw_file_id=raw_file_id,
                filename=filename,
                batch_size=1000
            )

            logger.info(f"[ENTITY] ✅ Извлечено {len(entities)} уникальных сущностей")

            if not entities:
                await postgres.update_extraction_job(job_id, status='completed', entities_extracted=0)
                return {"status": "success", "entities_extracted": 0, "raw_file_id": raw_file_id}

            count = await extractor.upsert_entities(entities, batch_size=500)
            logger.info(f"[ENTITY] ✅ Upserted {count} entities в индекс")

            tracked = await tracker.track_entities(
                raw_file_id=raw_file_id,
                entities=entities,
                batch_size=1000
            )
            logger.info(f"[ENTITY] ✅ Tracked {tracked} entity sources")

            await postgres.update_extraction_job(job_id, status='completed', entities_extracted=count)
            await postgres.update_raw_file_status(raw_file_id, status='extracted', extracted_entities=count)

            logger.info(f"[ENTITY] ========== ENTITY EXTRACTION ЗАВЕРШЕН УСПЕШНО ==========")
            return {"status": "success", "entities_extracted": count, "raw_file_id": raw_file_id}

        except Exception as e:
            logger.error(f"[ENTITY] ❌ Ошибка: {e}", exc_info=True)
            if job_id:
                await postgres.update_extraction_job(job_id, status='failed', error_message=str(e))
            if raw_file_id:
                await postgres.update_raw_file_status(raw_file_id, status='failed', error_message=str(e))
            raise

    return asyncio.run(_run())


# ============================================
# Phase 1: Parse File Task
# ============================================
@celery_app.task(name="parse_file_task", bind=True)
def parse_file_task(
    self,
    *,
    file_path: str = None,
    user_id: int = None,
    existing_raw_file_id: str = None,
    s3_key: str = None,
    raw_file_id: str = None,
    filename: str = None,
    parse_all_rows: bool = False,
    dataset_id: str = None
):
    """
    Celery-задача: Обработка файла (Phase 1)

    Все аргументы keyword-only из-за bind=True

    Args:
        parse_all_rows: Если True, парсит ВСЕ строки (даже без идентификаторов)
    """

    async def _run():
        from uuid import UUID
        import tempfile

        # Обновляем статус: задача начата
        self.update_state(state='PROGRESS', meta={'status': 'starting', 'progress': 0})

        # ============================================
        # Global Pause Guard: check Redis flag before starting
        # ============================================
        try:
            import redis as _redis
            _redis_url = os.getenv("REDIS_URL", "redis://redis:6379/0")
            _r = _redis.from_url(_redis_url, decode_responses=True)
            _pause_data = _r.hgetall("global_parsing_paused")
            if _pause_data.get("paused") == "true":
                logger.info(f"[PARSE] Global pause is active (paused_by={_pause_data.get('paused_by')}). Skipping task.")
                # Update parsing_queue status to 'paused' with reason 'global'
                _pg = PostgresClient()
                try:
                    task_id = self.request.id
                    if task_id:
                        await _pg.connect()
                        async with _pg.pool.acquire() as conn:
                            await conn.execute("""
                                UPDATE parsing_queue
                                SET status = 'paused',
                                    paused_at = NOW(),
                                    pause_reason = 'global'
                                WHERE celery_task_id = $1
                                AND status IN ('queued', 'processing')
                            """, task_id)
                except Exception as _pg_err:
                    logger.warning(f"[PARSE] Failed to update parsing_queue for global pause: {_pg_err}")
                return {
                    "status": "paused",
                    "reason": "global_pause",
                    "message": "Task skipped due to global parsing pause"
                }
        except Exception as _redis_err:
            logger.warning(f"[PARSE] Failed to check global pause flag: {_redis_err}")
            # Continue with parsing if Redis is unavailable

        # Определяем raw_file_id и имя файла
        nonlocal filename
        logger.info(f"[PARSE] Starting _run with raw_file_id={raw_file_id}, filename={filename}, file_path={file_path}")
        if raw_file_id and filename:
            raw_file_id_obj = UUID(raw_file_id)
            path = Path(file_path) if file_path else None
            logger.info(f"[PARSE] Branch 1: raw_file_id_obj={raw_file_id_obj}, path={path}")
        else:
            path = Path(file_path)
            filename = path.name
            raw_file_id_obj = None
            logger.info(f"[PARSE] Branch 2: path={path}, filename={filename}")

        records_count = 0
        quality_count = 0  # строк с хотя бы одним строгим идентификатором
        batch = []
        temp_file_path = None
        file_group = "Неклассифицировано"  # По умолчанию; обновится после классификации

        # 🚀 Очистка старых файлов из SSD кеша перед началом новой задачи
        cleanup_old_ssd_cache_files()

        # Инициализация клиентов
        s3_storage = S3Storage()
        postgres = PostgresClient()
        job_id = None

        # Update parsing_queue status to 'processing'
        try:
            task_id = self.request.id
            if task_id:
                await postgres.update_parsing_queue_status(
                    celery_task_id=task_id,
                    status='processing'
                )
        except Exception as queue_err:
            logger.warning(f"[PARSE] Failed to update parsing_queue status: {queue_err}")

        try:
            # ================= EXTRACT / LOAD =================
            logger.info(f"[PARSE] Checking raw_file_id_obj={raw_file_id_obj}, path={path}")
            if raw_file_id_obj:
                # Если path не указан, скачиваем файл из S3
                if path is None:
                    logger.info(f"[PARSE] path is None, downloading from S3 for raw_file_id={raw_file_id_obj}")
                    raw_file_data = await postgres.get_raw_file(raw_file_id_obj)
                    if not raw_file_data:
                        raise ValueError(f"Raw file with id {raw_file_id_obj} not found")

                    s3_key = raw_file_data.get('s3_key')
                    if not s3_key:
                        raise ValueError(f"No s3_key found for raw file {raw_file_id_obj}")

                    # 🚀 ОПТИМИЗАЦИЯ: Скачиваем в SSD кеш вместо temp_data (HDD)
                    # Создаем путь в SSD кеше с уникальным именем (UUID + расширение)
                    # Не используем оригинальное имя файла — оно может превышать лимит ФС (255 байт)
                    file_ext = Path(filename).suffix or '.tmp'
                    cache_filename = f"{raw_file_id_obj}{file_ext}"
                    temp_file_path = str(SSD_CACHE_DIR / cache_filename)

                    # 🔧 FIX: Проверяем, что директория SSD_CACHE_DIR существует
                    if not SSD_CACHE_DIR.exists():
                        logger.warning(f"[PARSE] SSD cache directory does not exist: {SSD_CACHE_DIR}, creating...")
                        SSD_CACHE_DIR.mkdir(parents=True, exist_ok=True)
                        logger.info(f"[PARSE] Created SSD cache directory: {SSD_CACHE_DIR}")

                    # 🔧 FIX: Проверяем, существует ли файл уже в кэше (возможно retry задачи)
                    if Path(temp_file_path).exists():
                        logger.info(f"[PARSE] File already exists in SSD cache (retry?): {temp_file_path}")
                        path = Path(temp_file_path)
                    else:
                        logger.info(f"[PARSE] 🚀 SSD CACHE: Downloading from S3 to SSD cache")
                        logger.info(f"[PARSE] Downloading from S3: bucket={raw_file_data.get('s3_bucket')}, key={s3_key}, local_path={temp_file_path}")
                        # Скачиваем файл из S3 напрямую в SSD кеш
                        path = await s3_storage.download_file(
                            key=s3_key,
                            local_path=temp_file_path,
                            bucket=raw_file_data.get('s3_bucket')
                        )
                        logger.info(f"[PARSE] 🚀 File downloaded to SSD cache: {path}")

                    # 🔧 FIX: Проверяем, что файл действительно скачан
                    if not Path(temp_file_path).exists():
                        raise FileNotFoundError(f"File was not downloaded to SSD cache: {temp_file_path}")

                async def _classify_branch1():
                    if os.getenv("AUTO_CLASSIFY_FILES", "true").lower() != "true":
                        return None
                    try:
                        from file_classifier import create_file_classifier
                        logger.info(f"[CLASSIFY] Начало автоклассификации файла {filename}")
                        classifier = create_file_classifier()
                        if not classifier.enabled:
                            logger.info(f"[CLASSIFY] Ollama недоступен, пропускаем классификацию")
                            return None
                        _ext = Path(temp_file_path).suffix.lower().lstrip('.') if temp_file_path else 'unknown'
                        return await classifier.classify_file(
                            file_path=Path(temp_file_path),
                            file_type=_ext,
                            raw_file_id=str(raw_file_id_obj)
                        )
                    except Exception as e:
                        logger.error(f"[CLASSIFY] ❌ Ошибка классификации: {e}", exc_info=True)
                        return None

                # Параллельно: обновляем статус в БД + классифицируем файл
                _, classification_result = await asyncio.gather(
                    postgres.update_raw_file_status(raw_file_id_obj, 'extracting'),
                    _classify_branch1()
                )

                if classification_result:
                    try:
                        await postgres.update_file_classification(
                            file_id=raw_file_id_obj,
                            file_group=classification_result['group'],
                            ai_classified=True,
                            classification_details=classification_result
                        )
                        file_group = classification_result['group']
                        logger.info(
                            f"[CLASSIFY] ✅ Файл классифицирован: {classification_result['group']} "
                            f"(confidence: {classification_result['confidence']:.2f})"
                        )
                    except Exception as e:
                        logger.error(f"[CLASSIFY] ❌ Ошибка сохранения классификации: {e}", exc_info=True)
                else:
                    logger.warning(f"[CLASSIFY] Классификация не удалась, файл останется без группы")

                try:
                    job_id = await postgres.create_extraction_job(raw_file_id_obj, self.request.id)
                except ValueError as e:
                    logger.error(f"[PARSE] Cannot create extraction job: {e}")
                    # raw_file был удалён - прерываем задачу
                    raise Exception(f"raw_file {raw_file_id_obj} no longer exists in database")

                # Обновляем статус: начинаем парсинг
                self.update_state(state='PROGRESS', meta={'status': 'parsing', 'filename': filename, 'progress': 20})
            else:
                # ===== EXTRACT =====
                s3_meta = await s3_storage.upload_file(path, filename)
                # ===== LOAD =====
                raw_file_id_obj = await postgres.insert_raw_file(
                    file_name=filename,
                    file_hash=s3_meta['file_hash'],
                    file_size=s3_meta['file_size'],
                    file_type=path.suffix[1:] if path.suffix else 'unknown',
                    s3_bucket=s3_meta['s3_bucket'],
                    s3_key=s3_meta['s3_key'],
                    s3_etag=s3_meta.get('s3_etag'),
                    uploaded_by_user_id=user_id,
                    processing_status='uploaded',
                    file_available=True  # Файл доступен в MinIO
                )
                async def _classify_branch2():
                    if os.getenv("AUTO_CLASSIFY_FILES", "true").lower() != "true":
                        return None
                    try:
                        from file_classifier import create_file_classifier
                        logger.info(f"[CLASSIFY] Начало автоклассификации файла {filename}")
                        classifier = create_file_classifier()
                        if not classifier.enabled:
                            logger.info(f"[CLASSIFY] Ollama недоступен, пропускаем классификацию")
                            return None
                        _ext = path.suffix.lower().lstrip('.') if path.suffix else 'unknown'
                        return await classifier.classify_file(
                            file_path=path,
                            file_type=_ext,
                            raw_file_id=str(raw_file_id_obj)
                        )
                    except Exception as e:
                        logger.error(f"[CLASSIFY] ❌ Ошибка классификации: {e}", exc_info=True)
                        return None

                # Параллельно: обновляем статус в БД + классифицируем файл
                _, classification_result = await asyncio.gather(
                    postgres.update_raw_file_status(raw_file_id_obj, 'extracting'),
                    _classify_branch2()
                )

                if classification_result:
                    try:
                        await postgres.update_file_classification(
                            file_id=raw_file_id_obj,
                            file_group=classification_result['group'],
                            ai_classified=True,
                            classification_details=classification_result
                        )
                        file_group = classification_result['group']
                        logger.info(
                            f"[CLASSIFY] ✅ Файл классифицирован: {classification_result['group']} "
                            f"(confidence: {classification_result['confidence']:.2f})"
                        )
                    except Exception as e:
                        logger.error(f"[CLASSIFY] ❌ Ошибка сохранения классификации: {e}", exc_info=True)
                else:
                    logger.warning(f"[CLASSIFY] Классификация не удалась, файл останется без группы")

                try:
                    job_id = await postgres.create_extraction_job(raw_file_id_obj, self.request.id)
                except ValueError as e:
                    logger.error(f"[PARSE] Cannot create extraction job: {e}")
                    # raw_file был удалён - прерываем задачу
                    raise Exception(f"raw_file {raw_file_id_obj} no longer exists in database")

        except Exception as e:
            logger.error(f"[PARSE] Error during EXTRACT/LOAD phase: {e}", exc_info=True)
            if raw_file_id_obj:
                await postgres.update_raw_file_status(raw_file_id_obj, 'failed', error_message=str(e))

            # Update parsing_queue status to 'failed'
            try:
                task_id = self.request.id
                if task_id:
                    await postgres.update_parsing_queue_status(
                        celery_task_id=task_id,
                        status='failed',
                        error_message=str(e)
                    )
            except Exception as queue_err:
                logger.warning(f"[PARSE] Failed to update parsing_queue to failed: {queue_err}")

            # Очистка временного файла в случае ошибки скачивания/загрузки
            if temp_file_path and Path(temp_file_path).exists():
                try:
                    os.unlink(temp_file_path)
                    logger.info(f"[PARSE] Cleaned SSD cache after EXTRACT/LOAD error: {temp_file_path}")
                except Exception as cleanup_err:
                    logger.warning(f"[PARSE] Failed to cleanup SSD cache: {cleanup_err}")
            raise

        # ================= TRANSFORM =================
        # 🚀 КОМБО-СТРАТЕГИЯ: Выбираем подход в зависимости от размера файла
        last_progress_update = 0
        estimated_total_rows = 0
        file_id_str = str(raw_file_id_obj) if raw_file_id_obj else None

        try:
            # 🔧 Ожидаем готовности индекса OpenSearch перед парсингом
            logger.info("[PARSE] Checking OpenSearch index readiness (may take up to 2 hours if index is initializing)...")
            index_ready = await wait_for_index_ready()

            if not index_ready:
                error_msg = "OpenSearch index not ready for parsing after 2 hours of waiting"
                logger.error(f"[PARSE] {error_msg}")
                if raw_file_id_obj:
                    await postgres.update_raw_file_status(raw_file_id_obj, 'failed', error_message=error_msg)
                raise Exception(error_msg)

            logger.info("[PARSE] ✅ OpenSearch index is ready, starting parsing...")

            # 🔧 FIX: Проверяем файл перед парсингом (защита от race condition)
            if temp_file_path and not Path(temp_file_path).exists():
                raise FileNotFoundError(
                    f"File disappeared before parsing (race condition or cleanup): {temp_file_path}"
                )

            # Определяем размер файла
            file_size = path.stat().st_size if path.exists() else 0
            logger.info(f"[PARSE] File size: {file_size / 1024 / 1024:.2f} MB")

            # 🚀 ОПТИМИЗАЦИЯ: Адаптивный batch size на основе размера файла
            BATCH_SIZE = calculate_optimal_batch_size(file_size)
            logger.info(f"[PARSE] Using adaptive BATCH_SIZE: {BATCH_SIZE}")

            update_interval = BATCH_SIZE * 5  # Дефолтный интервал

            # Timestamp начала парсинга для Redis
            from datetime import datetime, timezone
            parsing_started_at = datetime.now(timezone.utc).isoformat()

            # 🎯 СТРАТЕГИЯ 1: Для маленьких файлов (<10 MB) - быстрый подсчёт строк
            if file_size < SMALL_FILE_THRESHOLD and file_size > 0:
                logger.info(f"[PARSE] Small file detected, quick counting rows...")
                estimated_total_rows = quick_count_rows(path)

                if estimated_total_rows > 0:
                    logger.info(f"[PARSE] Estimated rows: {estimated_total_rows}")

                    # Записываем начальный прогресс в Redis
                    if file_id_str:
                        progress_cache.set_progress(
                            file_id=file_id_str,
                            total_rows=estimated_total_rows,
                            extracted_entities=0,
                            status='extracting',
                            started_at=parsing_started_at,
                        )

                    # Вычисляем интервал на основе total_rows (каждые 5%)
                    update_interval = calculate_update_interval(estimated_total_rows, target_updates=20)
                    logger.info(f"[PARSE] Update interval: {update_interval} records (5% strategy)")
                else:
                    logger.warning(f"[PARSE] Could not count rows, falling back to adaptive strategy")
                    # Записываем начальный прогресс без total_rows
                    if file_id_str:
                        progress_cache.set_progress(
                            file_id=file_id_str,
                            total_rows=0,
                            extracted_entities=0,
                            status='extracting',
                            started_at=parsing_started_at,
                        )

            # 🎯 СТРАТЕГИЯ 2: Для больших файлов - адаптивный интервал (без предподсчёта)
            else:
                logger.info(f"[PARSE] Large file detected, using adaptive interval strategy")
                # Записываем начальный прогресс в Redis
                if file_id_str:
                    progress_cache.set_progress(
                        file_id=file_id_str,
                        total_rows=0,
                        extracted_entities=0,
                        status='extracting',
                        started_at=parsing_started_at,
                    )

            total_new_records = 0
            total_duplicate_records = 0

            # 🚀 PIPELINE: пока OpenSearch пишет батч N, парсер читает батч N+1
            pending_bulk_task: asyncio.Task = None

            async for record in parser.parse_file(path):
                records_count += 1
                if not record:
                    continue

                if raw_file_id_obj:
                    record["raw_file_id"] = str(raw_file_id_obj)
                    if filename:
                        record["file_name"] = filename

                if dataset_id:
                    record["dataset_id"] = dataset_id

                # Подсчёт строк с строгими идентификаторами для quality_score
                if any(record.get(f) for f in _IDENTIFIER_FIELDS):
                    quality_count += 1

                batch.append(record)
                if len(batch) >= BATCH_SIZE:
                    # Ждём предыдущий bulk перед отправкой нового
                    if pending_bulk_task:
                        b_new, b_dup, b_fail = await pending_bulk_task
                        total_new_records += b_new
                        total_duplicate_records += b_dup
                        pending_bulk_task = None

                    # Запускаем bulk в фоне, создаём новый batch
                    current_batch = batch
                    batch = []
                    pending_bulk_task = asyncio.create_task(
                        bulk_store_to_opensearch(current_batch, batch_size=BATCH_SIZE,
                                                 raw_file_id=str(raw_file_id_obj) if raw_file_id_obj else None,
                                                 parse_all_rows=parse_all_rows,
                                                 file_group=file_group)
                    )

                    # 🚀 АДАПТИВНАЯ СТРАТЕГИЯ: Обновляем интервал для больших файлов
                    if estimated_total_rows == 0:
                        update_interval = calculate_adaptive_interval(records_count)

                    # 🚀 ОПТИМИЗАЦИЯ: Обновляем прогресс в Redis (не в PostgreSQL!)
                    if records_count - last_progress_update >= update_interval:
                        if file_id_str:
                            if estimated_total_rows > 0:
                                # Маленький файл: total_rows уже известен
                                progress_cache.set_progress(
                                    file_id=file_id_str,
                                    total_rows=estimated_total_rows,
                                    extracted_entities=records_count,
                                    status='extracting',
                                    started_at=parsing_started_at,
                                )
                            else:
                                # Большой файл: оцениваем total_rows по средней длине строки
                                if records_count > 0 and file_size > 0:
                                    bytes_per_row = file_size / records_count
                                    extrapolated_total = max(
                                        records_count + 1,
                                        int(file_size / max(bytes_per_row, 1))
                                    )
                                else:
                                    extrapolated_total = records_count

                                progress_cache.set_progress(
                                    file_id=file_id_str,
                                    total_rows=extrapolated_total,
                                    extracted_entities=records_count,
                                    status='extracting',
                                    started_at=parsing_started_at,
                                    estimated_total=extrapolated_total,
                                )

                        last_progress_update = records_count
                        logger.info(f"[PARSE] Progress update (Redis): {records_count} records processed")

                    # Обновляем Celery state для внутреннего трекинга
                    if estimated_total_rows > 0:
                        progress = min(99, int((records_count / estimated_total_rows) * 100))
                    else:
                        progress = min(90, int((records_count / 10000) * 50) + 30)

                    self.update_state(state='PROGRESS', meta={
                        'status': 'processing',
                        'filename': filename,
                        'records_processed': records_count,
                        'progress': progress
                    })

            # Дожидаемся последнего pending bulk
            if pending_bulk_task:
                b_new, b_dup, b_fail = await pending_bulk_task
                total_new_records += b_new
                total_duplicate_records += b_dup

            # Финальный остаток батча
            if batch:
                b_new, b_dup, b_fail = await bulk_store_to_opensearch(batch, batch_size=BATCH_SIZE,
                                               raw_file_id=str(raw_file_id_obj) if raw_file_id_obj else None,
                                               parse_all_rows=parse_all_rows,
                                               file_group=file_group)
                total_new_records += b_new
                total_duplicate_records += b_dup
                batch.clear()

            # ============================================
            # Проверка: файл спарсен, но не содержит данных
            # ============================================
            if records_count == 0:
                raise NoValidDataError(
                    f"File '{filename}' was parsed successfully but produced no valid records. "
                    "The file may contain only a header row, have an unsupported structure, "
                    "or all rows failed validation."
                )

            # ============================================
            # Расчёт quality_score
            # ============================================
            quality_score = round(quality_count / records_count, 4)
            needs_review = quality_score < QUALITY_REVIEW_THRESHOLD

            if needs_review:
                logger.warning(
                    f"[PARSE] ⚠️ Low quality score for '{filename}': "
                    f"{quality_score:.1%} rows have identifiers "
                    f"({quality_count}/{records_count}). "
                    f"Threshold is {QUALITY_REVIEW_THRESHOLD:.0%}. "
                    f"File marked for review (needs_review=True)."
                )
            else:
                logger.info(
                    f"[PARSE] ✅ Quality OK for '{filename}': "
                    f"{quality_score:.1%} rows have identifiers "
                    f"({quality_count}/{records_count})."
                )

            if raw_file_id_obj:
                # Финальный статус + удаление прогресса — параллельно
                final_tasks = [
                    postgres.update_raw_file_status(
                        raw_file_id_obj,
                        status='extracted',
                        total_rows=records_count,
                        valid_rows=records_count,
                        invalid_rows=0,
                        extracted_entities=records_count,
                        quality_score=quality_score,
                        needs_review=needs_review,
                    )
                ]
                if job_id:
                    final_tasks.append(
                        postgres.update_extraction_job(job_id, status='completed', entities_extracted=records_count)
                    )
                await asyncio.gather(*final_tasks)

                # Удаляем прогресс из Redis (парсинг завершён)
                if file_id_str:
                    progress_cache.delete_progress(file_id_str)

                # ============================================
                # Верификация данных в OpenSearch
                # ============================================
                if total_new_records == 0 and total_duplicate_records > 0:
                    # Все записи — дубликаты с сильными идентификаторами (email/phone/etc.).
                    # Данные уже есть в OpenSearch, но под raw_file_id другого файла.
                    # Верификация по raw_file_id текущего файла заведомо вернёт 0 —
                    # помечаем файл как verified, т.к. данные в индексе присутствуют.
                    logger.info(f"[PARSE] All {total_duplicate_records} records are global duplicates — data exists in OpenSearch under other file IDs. Marking as verified.")
                    try:
                        await postgres.connect()
                        async with postgres.pool.acquire() as conn:
                            await conn.execute("""
                                UPDATE raw_files
                                SET opensearch_verified = TRUE,
                                    updated_at = NOW()
                                WHERE id = $1::uuid
                            """, raw_file_id_obj)
                    except Exception as db_err:
                        logger.error(f"[PARSE] Failed to set opensearch_verified for all-duplicate file: {db_err}")
                else:
                    # Проверяем, что новые данные действительно попали в OpenSearch
                    logger.info(f"[PARSE] Verifying OpenSearch data for file {raw_file_id_obj}...")
                    try:
                        verification_result = await verify_opensearch_data_indexed(
                            raw_file_id=str(raw_file_id_obj),
                            postgres=postgres
                        )

                        if verification_result:
                            logger.info(f"[PARSE] ✅ OpenSearch data verified for file {raw_file_id_obj}")
                        else:
                            logger.warning(f"[PARSE] ⚠️ OpenSearch verification failed for file {raw_file_id_obj} - preview will use MinIO")
                    except Exception as verify_err:
                        logger.error(f"[PARSE] Error during OpenSearch verification: {verify_err}", exc_info=True)

            elif job_id:
                await postgres.update_extraction_job(job_id, status='completed', entities_extracted=records_count)

            # Финальное обновление статуса: задача завершена
            self.update_state(state='PROGRESS', meta={
                'status': 'completed',
                'filename': filename,
                'records_processed': records_count,
                'progress': 100
            })

            # Update parsing_queue status to 'completed'
            try:
                task_id = self.request.id
                if task_id:
                    await postgres.update_parsing_queue_status(
                        celery_task_id=task_id,
                        status='completed'
                    )
            except Exception as queue_err:
                logger.warning(f"[PARSE] Failed to update parsing_queue to completed: {queue_err}")

            # 🚀 ОПТИМИЗАЦИЯ: Очистка SSD кеша после успешной обработки
            if temp_file_path and Path(temp_file_path).exists():
                try:
                    os.unlink(temp_file_path)
                    logger.info(f"[PARSE] 🚀 SSD cache cleaned: {temp_file_path}")
                except Exception as cleanup_err:
                    logger.warning(f"[PARSE] Failed to cleanup SSD cache: {cleanup_err}")

            return {
                "status": "success",
                "records_processed": records_count,
                "filename": filename,
                "raw_file_id": str(raw_file_id_obj) if raw_file_id_obj else None,
                "s3_key": s3_meta.get('s3_key') if 's3_meta' in locals() else s3_key,
                "job_id": str(job_id) if job_id else None,
                "quality_score": quality_score,
                "needs_review": needs_review,
            }

        except ParserError as e:
            # ---- Known format / content errors ----------------------------------------
            # These indicate a problem with the file itself (wrong format, empty, etc.).
            # Retrying will not help, so we:
            #   1. Record the structured error in the DB (status=failed + error_code)
            #   2. Clean the SSD cache (no point keeping it)
            #   3. Return an error dict instead of re-raising (no Celery retry)
            error_code = e.error_code
            error_msg = f"[{error_code}] {str(e)}"
            logger.error(
                f"[PARSE] ❌ Parser error ({error_code}) for '{filename}': {e}",
                exc_info=True,
            )

            if raw_file_id_obj:
                await postgres.update_raw_file_status(
                    raw_file_id_obj,
                    status='failed',
                    error_message=error_msg,
                    error_code=error_code,
                )
            if job_id:
                await postgres.update_extraction_job(
                    job_id,
                    status='failed',
                    error_message=error_msg,
                    error_code=error_code,
                )
            if file_id_str:
                progress_cache.delete_progress(file_id_str)

            try:
                task_id = self.request.id
                if task_id:
                    await postgres.update_parsing_queue_status(
                        celery_task_id=task_id,
                        status='failed',
                        error_message=error_msg,
                    )
            except Exception as queue_err:
                logger.warning(f"[PARSE] Failed to update parsing_queue: {queue_err}")

            # Clean SSD cache — retrying will not fix a format error
            if temp_file_path and Path(temp_file_path).exists():
                try:
                    os.unlink(temp_file_path)
                    logger.info(f"[PARSE] SSD cache cleaned after format error: {temp_file_path}")
                except Exception as cleanup_err:
                    logger.warning(f"[PARSE] Failed to clean SSD cache: {cleanup_err}")

            return {
                "status": "error",
                "error_code": error_code,
                "message": str(e),
                "filename": filename,
                "raw_file_id": str(raw_file_id_obj) if raw_file_id_obj else None,
            }

        except Exception as e:
            # ---- Unknown / infrastructure errors --------------------------------------
            # Could be transient (network, OpenSearch timeout, etc.) — keep SSD cache
            # so Celery can retry the task.
            logger.error(
                f"[PARSE] ❌ Unexpected error during TRANSFORM for '{filename}': {e}",
                exc_info=True,
            )
            if raw_file_id_obj:
                await postgres.update_raw_file_status(raw_file_id_obj, status='failed', error_message=str(e))
            if job_id:
                await postgres.update_extraction_job(job_id, status='failed', error_message=str(e))

            # Удаляем прогресс из Redis при ошибке
            if file_id_str:
                progress_cache.delete_progress(file_id_str)

            # Update parsing_queue status to 'failed'
            try:
                task_id = self.request.id
                if task_id:
                    await postgres.update_parsing_queue_status(
                        celery_task_id=task_id,
                        status='failed',
                        error_message=str(e)
                    )
            except Exception as queue_err:
                logger.warning(f"[PARSE] Failed to update parsing_queue to failed: {queue_err}")

            if file_path:
                failed_file_path = FAILED_FILES_DIR / filename
                shutil.move(file_path, failed_file_path)
            # 🚀 ВАЖНО: НЕ удаляем файл из SSD кеша при ошибке!
            # Celery может повторить задачу автоматически (retry), и файл понадобится.
            # Файл будет очищен только после успешной обработки или при окончательном провале задачи.
            logger.warning(f"[PARSE] Task failed, keeping SSD cache for potential retry: {temp_file_path}")
            raise

    result = asyncio.run(_run())

    # ================= PHASE 2: Extract Entities =================
    # ОТКЛЮЧЕНО: Для снижения нагрузки на OpenSearch entity extraction запускается вручную
    # Используйте скрипт manual_entity_extraction.py для обработки файлов
    AUTO_EXTRACT_ENTITIES = os.getenv("AUTO_EXTRACT_ENTITIES", "false").lower() == "true"

    if AUTO_EXTRACT_ENTITIES and result.get("raw_file_id") and result.get("status") == "success":
        try:
            extract_entities_task.apply_async(
                kwargs={
                    "raw_file_id": result["raw_file_id"],
                    "filename": result["filename"],
                    "existing_job_id": result.get("job_id")
                },
                countdown=5
            )
        except Exception as e:
            logger.error(f"Failed to launch entity extraction: {e}")

    # ============================================
    # Dataset callback: check if all files parsed → auto-merge
    # ============================================
    if dataset_id and result.get("status") == "success":
        try:
            async def _check_dataset():
                pg = PostgresClient()
                try:
                    from uuid import UUID as _UUID
                    ds_id = _UUID(dataset_id)
                    all_parsed = await pg.check_all_dataset_files_parsed(ds_id)
                    if all_parsed:
                        ds = await pg.get_dataset(ds_id)
                        if ds and ds.get("status") in ("pending", "detecting", "ready"):
                            logger.info(f"[DATASET] All files parsed for dataset {dataset_id}, triggering merge check")
                            # If linking column already confirmed → merge
                            if ds.get("linking_column_confirmed") and ds.get("linking_column_name"):
                                merge_dataset_task.apply_async(
                                    kwargs={
                                        "dataset_id": dataset_id,
                                        "linking_column_name": ds["linking_column_name"],
                                    },
                                    countdown=5,
                                )
                            else:
                                # Run auto-detection
                                merge_dataset_task.apply_async(
                                    kwargs={"dataset_id": dataset_id},
                                    countdown=5,
                                )
                    else:
                        logger.info(f"[DATASET] Not all files parsed yet for dataset {dataset_id}")
                finally:
                    await pg.close()

            asyncio.run(_check_dataset())
        except Exception as e:
            logger.error(f"[DATASET] Error in dataset callback: {e}", exc_info=True)

    return result


# ================= MERGE DATASET TASK =================
# Merge multi-file dataset by linking column

@celery_app.task(name="merge_dataset_task", bind=True)
def merge_dataset_task(
    self,
    *,
    dataset_id: str,
    linking_column_name: str = None,
    per_file_columns: dict = None,  # {raw_file_id: column_name}
):
    """
    Celery task: Merge records from multiple files in a dataset by linking_id.

    If linking_column_name is not provided, runs auto-detection first.
    If auto-detection finds a high-confidence candidate (>0.3), proceeds automatically.
    Otherwise, sets status='detecting' and waits for user confirmation.

    Args:
        dataset_id: UUID of the dataset
        linking_column_name: Name of the linking column (optional, auto-detected if missing)
    """
    async def _run():
        nonlocal linking_column_name
        from uuid import UUID
        import json

        postgres = PostgresClient()
        ds_id = UUID(dataset_id)

        try:
            await postgres.connect()

            # 1. Get dataset and its files
            ds = await postgres.get_dataset(ds_id)
            if not ds:
                raise ValueError(f"Dataset {dataset_id} not found")

            dataset_files = await postgres.get_dataset_files(ds_id)
            if len(dataset_files) < 2:
                await postgres.update_dataset_status(
                    ds_id, 'failed',
                    error_message="Dataset needs at least 2 files for linking"
                )
                return {"status": "failed", "error": "Need at least 2 files"}

            # 2. Check all files are parsed
            all_parsed = await postgres.check_all_dataset_files_parsed(ds_id)
            if not all_parsed:
                await postgres.update_dataset_status(
                    ds_id, 'pending',
                    error_message="Not all files have been parsed yet"
                )
                return {"status": "pending", "error": "Not all files parsed"}

            file_ids = [str(df['raw_file_id']) for df in dataset_files]

            # 3. Auto-detect linking column if not provided
            if not linking_column_name:
                await postgres.update_dataset_status(ds_id, 'detecting')
                logger.info(f"[DATASET] Auto-detecting linking column for dataset {dataset_id}")

                from dataset_linker import detect_linking_column
                candidates = await detect_linking_column(file_ids)

                if candidates:
                    auto_detected = [
                        {
                            "name": c["name"],
                            "confidence": c["confidence"],
                            "overlap_ratio": c["overlap_ratio"],
                            "sample_values": c["sample_values"],
                            "per_file_names": c.get("per_file_names", {}),
                        }
                        for c in candidates[:5]
                    ]

                    best = candidates[0]
                    logger.info(
                        f"[DATASET] Best candidate: {best['name']} "
                        f"(confidence={best['confidence']}, overlap={best['overlap_ratio']})"
                    )

                    if best["confidence"] > 0.3:
                        # High confidence → auto-confirm and proceed
                        linking_column_name = best["name"]
                        await postgres.update_dataset_linking_column(
                            ds_id,
                            linking_column_name=linking_column_name,
                            confirmed=True,
                            auto_detected_columns=auto_detected,
                        )
                        logger.info(f"[DATASET] Auto-confirmed linking column: {linking_column_name}")
                    else:
                        # Low confidence → save candidates and wait for user
                        await postgres.update_dataset_linking_column(
                            ds_id,
                            linking_column_name=best["name"],
                            confirmed=False,
                            auto_detected_columns=auto_detected,
                        )
                        await postgres.update_dataset_status(ds_id, 'ready')
                        return {
                            "status": "needs_confirmation",
                            "candidates": auto_detected,
                            "message": "Linking column detected but needs user confirmation",
                        }
                else:
                    await postgres.update_dataset_status(
                        ds_id, 'ready',
                        error_message="No linking column candidates found"
                    )
                    await postgres.update_dataset_linking_column(
                        ds_id,
                        linking_column_name=None,
                        confirmed=False,
                        auto_detected_columns=[],
                    )
                    return {
                        "status": "no_candidates",
                        "message": "Could not auto-detect a linking column. Please specify manually.",
                    }

            # 4. Run merge
            await postgres.update_dataset_status(
                ds_id, 'merging',
                merge_celery_task_id=self.request.id
            )
            logger.info(f"[DATASET] Starting merge for dataset {dataset_id} with column={linking_column_name}")

            # Build per-file linking names: API-provided takes priority, then DB values
            per_file_names = {}
            # 1. From DB (dataset_files.linking_column_name)
            for df in dataset_files:
                fid = str(df['raw_file_id'])
                if df.get('linking_column_name'):
                    per_file_names[fid] = df['linking_column_name']
            # 2. From per_file_columns (explicitly passed from API) — overrides DB values
            if per_file_columns:
                per_file_names.update(per_file_columns)

            from dataset_linker import merge_dataset_records
            result = await merge_dataset_records(
                dataset_id=dataset_id,
                file_ids=file_ids,
                linking_column=linking_column_name,
                per_file_linking_names=per_file_names,
            )

            # 5. Update stats
            merged_count = result.get("merged_entities", 0)
            unlinked = result.get("unlinked_rows", 0)
            unique_ids = result.get("unique_linking_ids", 0)

            final_status = 'merged' if merged_count > 0 else 'partial'
            if merged_count == 0 and unlinked > 0:
                final_status = 'partial'

            await postgres.update_dataset_status(
                ds_id, final_status,
                unique_linking_ids=unique_ids,
                merged_entities_count=merged_count,
                unlinked_rows_count=unlinked,
            )

            logger.info(
                f"[DATASET] Merge complete: {merged_count} entities, "
                f"{unique_ids} linking IDs, {unlinked} unlinked rows"
            )

            return {
                "status": "success",
                "dataset_id": dataset_id,
                "merged_entities": merged_count,
                "unique_linking_ids": unique_ids,
                "unlinked_rows": unlinked,
            }

        except Exception as e:
            logger.error(f"[DATASET] Merge failed: {e}", exc_info=True)
            try:
                await postgres.update_dataset_status(
                    ds_id, 'failed', error_message=str(e)
                )
            except Exception:
                pass
            raise
        finally:
            await postgres.close()

    return asyncio.run(_run())


# ================= CORRECT FILE TASK =================
# Исправление всех записей из файла в OpenSearch

@celery_app.task(name="correct_file_task", bind=True)
def correct_file_task(
    self,
    *,
    raw_file_id: str,
    field_updates: dict,
    user_id: int,
    reason: str = None
):
    """
    Исправить все записи из файла в OpenSearch.

    Находит все документы с указанным raw_file_id и применяет field_updates.
    Результаты записываются в PostgreSQL для аудита.

    Args:
        raw_file_id: UUID файла в raw_files
        field_updates: Dict с полями для обновления {field_name: new_value}
        user_id: ID пользователя, делающего исправление
        reason: Причина исправления (опционально)

    Returns:
        Dict with correction results
    """

    async def _run():
        import asyncpg
        from uuid import uuid4
        from datetime import datetime, timezone
        import json

        DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@postgres:5432/k101_db")

        # Valid fields that can be updated
        VALID_FIELDS = {
            "first_name", "last_name", "middle_name",
            "email", "phone", "age", "gender", "birthday",
            "snils", "ipn", "address", "city"
        }

        task_id = self.request.id
        logger.info(f"[CORRECT] Starting correction for file {raw_file_id} (task {task_id})")
        logger.info(f"[CORRECT] Field updates: {field_updates}")

        # Validate fields
        invalid_fields = [f for f in field_updates.keys()
                         if f not in VALID_FIELDS and not f.startswith("additional_data.")]
        if invalid_fields:
            return {
                "status": "error",
                "message": f"Invalid fields: {invalid_fields}",
                "raw_file_id": raw_file_id,
                "total_updated": 0,
                "total_failed": 0
            }

        from opensearch_client_factory import create_opensearch_client
        import correction_progress_cache as cpc

        client = create_opensearch_client(timeout=120)

        batch_id = str(uuid4())
        total_updated = 0
        total_failed_count = 0
        SCROLL_BATCH_SIZE = 500
        SCROLL_TTL = "5m"

        # Build document field dict for bulk updates
        doc_fields: dict = {}
        for field_name, new_value in field_updates.items():
            if field_name.startswith("additional_data."):
                # handled per-document below
                pass
            else:
                doc_fields[field_name] = new_value

        has_additional_updates = any(
            k.startswith("additional_data.") for k in field_updates.keys()
        )
        additional_updates = {
            k.replace("additional_data.", ""): v
            for k, v in field_updates.items()
            if k.startswith("additional_data.")
        }

        file_query = {
            "query": {
                "bool": {
                    "should": [
                        {"term": {"raw_file_id": raw_file_id}},
                        {"term": {"raw_file_id.keyword": raw_file_id}},
                        {"match": {"raw_file_id": raw_file_id}}
                    ],
                    "minimum_should_match": 1
                }
            }
        }

        try:
            # 1. Count total documents
            count_response = await client.count(index="parsed_files", body=file_query)
            total_docs = count_response["count"]
            logger.info(f"[CORRECT] Found {total_docs} documents for file {raw_file_id}")

            if total_docs == 0:
                cpc.set_correction_progress(
                    task_id, total_docs=0, status="failed",
                    raw_file_id=raw_file_id, operation="correct"
                )
                return {
                    "status": "error",
                    "message": f"No documents found for file {raw_file_id}",
                    "raw_file_id": raw_file_id,
                    "total_updated": 0,
                    "total_failed": 0
                }

            # 2. Init progress in Redis
            started_at = datetime.now(timezone.utc).isoformat()
            cpc.set_correction_progress(
                task_id,
                total_docs=total_docs,
                processed_docs=0,
                updated_docs=0,
                failed_docs=0,
                status="processing",
                started_at=started_at,
                raw_file_id=raw_file_id,
                operation="correct"
            )
            self.update_state(state="PROGRESS", meta={"status": "processing", "progress": 0, "total": total_docs})

            # 3. Scroll + bulk update with progress tracking
            scroll_response = await client.search(
                index="parsed_files",
                body={**file_query, "size": SCROLL_BATCH_SIZE, "_source": has_additional_updates},
                scroll=SCROLL_TTL
            )
            scroll_id = scroll_response["_scroll_id"]
            hits = scroll_response["hits"]["hits"]
            processed_docs = 0

            try:
                while hits:
                    bulk_body = []
                    for hit in hits:
                        update_doc = dict(doc_fields)

                        # Merge additional_data updates
                        if has_additional_updates:
                            existing_ad = (hit.get("_source") or {}).get("additional_data") or {}
                            merged_ad = {**existing_ad, **additional_updates}
                            update_doc["additional_data"] = merged_ad

                        bulk_body.append({"update": {"_index": "parsed_files", "_id": hit["_id"]}})
                        bulk_body.append({"doc": update_doc})

                    # Execute bulk
                    bulk_response = await client.bulk(body=bulk_body, refresh=False)
                    items = bulk_response.get("items", [])
                    batch_updated = sum(1 for i in items if i.get("update", {}).get("status") in (200, 201))
                    batch_failed = len(items) - batch_updated

                    total_updated += batch_updated
                    total_failed_count += batch_failed
                    processed_docs += len(hits)

                    # Update Redis progress after each batch
                    cpc.set_correction_progress(
                        task_id,
                        total_docs=total_docs,
                        processed_docs=processed_docs,
                        updated_docs=total_updated,
                        failed_docs=total_failed_count,
                        status="processing",
                        started_at=started_at,
                        raw_file_id=raw_file_id,
                        operation="correct"
                    )
                    pct = round(processed_docs / total_docs * 100)
                    self.update_state(state="PROGRESS", meta={
                        "status": "processing",
                        "progress": pct,
                        "processed": processed_docs,
                        "total": total_docs,
                        "updated": total_updated
                    })
                    logger.info(f"[CORRECT] Progress: {processed_docs}/{total_docs} ({pct}%)")

                    # Next scroll page
                    scroll_response = await client.scroll(scroll_id=scroll_id, scroll=SCROLL_TTL)
                    scroll_id = scroll_response["_scroll_id"]
                    hits = scroll_response["hits"]["hits"]

            finally:
                # Always clear scroll context
                try:
                    await client.clear_scroll(scroll_id=scroll_id)
                except Exception:
                    pass

            # Refresh index after all batches
            await client.indices.refresh(index="parsed_files")

            logger.info(f"[CORRECT] Update completed: {total_updated} updated, {total_failed_count} failed")

            # 4. Mark progress as completed
            cpc.set_correction_progress(
                task_id,
                total_docs=total_docs,
                processed_docs=total_docs,
                updated_docs=total_updated,
                failed_docs=total_failed_count,
                status="completed",
                started_at=started_at,
                raw_file_id=raw_file_id,
                operation="correct"
            )

            # 5. Record correction in PostgreSQL
            try:
                db_url = DATABASE_URL.replace("postgresql://", "").replace("postgres://", "")
                user_pass, host_db = db_url.split("@")
                db_user, db_pass = user_pass.split(":")
                host_port, db_name = host_db.split("/")
                db_host, db_port = host_port.split(":") if ":" in host_port else (host_port, "5432")

                conn = await asyncpg.connect(
                    user=db_user, password=db_pass,
                    database=db_name, host=db_host, port=int(db_port)
                )
                try:
                    await conn.execute("""
                        INSERT INTO document_corrections
                        (doc_id, raw_file_id, correction_type, changes_json,
                         corrected_by_user_id, reason, metadata)
                        VALUES ($1, $2, $3, $4, $5, $6, $7)
                    """,
                        f"file:{raw_file_id}",
                        raw_file_id,
                        "bulk",
                        json.dumps(field_updates),
                        user_id,
                        reason,
                        json.dumps({
                            "batch_id": batch_id,
                            "total_updated": total_updated,
                            "total_failed": total_failed_count,
                            "task_id": task_id
                        })
                    )
                    logger.info(f"[CORRECT] Correction recorded in PostgreSQL")
                finally:
                    await conn.close()

            except Exception as db_error:
                logger.error(f"[CORRECT] Failed to record correction in DB: {db_error}")

            return {
                "status": "success",
                "message": f"Updated {total_updated} documents",
                "raw_file_id": raw_file_id,
                "batch_id": batch_id,
                "total_documents": total_docs,
                "total_updated": total_updated,
                "total_failed": total_failed_count,
                "field_updates": field_updates,
                "task_id": task_id
            }

        except Exception as e:
            logger.error(f"[CORRECT] Error correcting file {raw_file_id}: {e}", exc_info=True)
            cpc.set_correction_progress(
                task_id, status="failed",
                raw_file_id=raw_file_id, operation="correct"
            )
            return {
                "status": "error",
                "message": str(e),
                "raw_file_id": raw_file_id,
                "total_updated": total_updated,
                "total_failed": total_failed_count
            }
        finally:
            await client.close()

    return asyncio.run(_run())


@celery_app.task(name="reindex_file_fields_task", bind=True)
def reindex_file_fields_task(
    self,
    *,
    raw_file_id: str,
    field_mappings: list,
    user_id: int,
):
    """
    Переименовать/продвинуть поля из additional_data по всем записям файла.

    Обрабатывает все маппинги за один проход (один scroll), применяет:
    - additional_data[X] → additional_data[display_name]  (переименование, target_field=None)
    - additional_data[X] → top-level field Y               (продвижение, target_field='phone' и т.д.)

    Маппинги с is_additional=False (стандартные поля) пропускаются — для них
    reindex не нужен, display_name уже применяется через field_mappings таблицу.

    Args:
        raw_file_id: UUID файла
        field_mappings: список dict с ключами:
            - original_field_name: ключ в additional_data
            - target_field: куда продвигаем (None = переименование внутри additional_data)
            - is_additional: True если источник — additional_data
            - display_name: новое имя (для переименования внутри additional_data)
            - mapping_id: ID записи в field_mappings для обновления статуса
        user_id: ID пользователя
    """

    async def _run():
        from datetime import datetime, timezone

        DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@postgres:5432/k101_db")
        task_id = self.request.id

        logger.info(f"[REINDEX_FIELDS] Starting for file {raw_file_id}, {len(field_mappings)} mappings (task {task_id})")

        from opensearch_client_factory import create_opensearch_client
        import correction_progress_cache as cpc

        client = create_opensearch_client(timeout=300)

        # Фильтруем только маппинги из additional_data — остальным reindex не нужен
        active_mappings = [m for m in field_mappings if m.get("is_additional", False)]
        mapping_ids = [m["mapping_id"] for m in active_mappings if m.get("mapping_id")]

        if not active_mappings:
            logger.info(f"[REINDEX_FIELDS] No additional_data mappings to process, marking done")
            await _update_reindex_status(DATABASE_URL, mapping_ids, "done", task_id)
            return {"status": "success", "message": "No additional_data fields to reindex", "total_updated": 0}

        total_updated = 0
        total_failed = 0
        SCROLL_BATCH_SIZE = 500
        SCROLL_TTL = "5m"

        query = {
            "query": {
                "bool": {
                    "should": [
                        {"term": {"raw_file_id": raw_file_id}},
                        {"term": {"raw_file_id.keyword": raw_file_id}},
                        {"match": {"raw_file_id": raw_file_id}},
                    ],
                    "minimum_should_match": 1
                }
            }
        }

        try:
            count_response = await client.count(index="parsed_files_*", body=query)
            total_docs = count_response["count"]
            logger.info(f"[REINDEX_FIELDS] Found {total_docs} documents for file {raw_file_id}")

            if total_docs == 0:
                await _update_reindex_status(DATABASE_URL, mapping_ids, "done", task_id)
                return {"status": "success", "message": "No documents found for this file", "total_updated": 0}

            started_at = datetime.now(timezone.utc).isoformat()
            await _update_reindex_status(DATABASE_URL, mapping_ids, "running", task_id)

            cpc.set_correction_progress(
                task_id,
                total_docs=total_docs, processed_docs=0, updated_docs=0,
                failed_docs=0, status="processing", started_at=started_at,
                raw_file_id=raw_file_id, operation="reindex_fields"
            )
            self.update_state(state="PROGRESS", meta={"status": "processing", "progress": 0, "total": total_docs})

            scroll_response = await client.search(
                index="parsed_files_*",
                body={**query, "size": SCROLL_BATCH_SIZE, "_source": True},
                scroll=SCROLL_TTL
            )
            scroll_id = scroll_response["_scroll_id"]
            hits = scroll_response["hits"]["hits"]
            processed_docs = 0

            try:
                while hits:
                    bulk_body = []

                    for hit in hits:
                        source = hit.get("_source") or {}
                        additional_data = dict(source.get("additional_data") or {})
                        doc_update = {}

                        for m in active_mappings:
                            orig = m["original_field_name"]
                            if orig not in additional_data:
                                continue

                            value = additional_data.pop(orig)
                            target = m.get("target_field")

                            if target == "__delete__":
                                # Удаление поля из additional_data
                                pass
                            elif target:
                                # Продвижение: additional_data[orig] → top-level target
                                doc_update[target] = value
                            else:
                                # Переименование внутри additional_data
                                new_name = m.get("display_name", orig)
                                additional_data[new_name] = value

                        doc_update["additional_data"] = additional_data

                        bulk_body.append({"update": {"_index": hit["_index"], "_id": hit["_id"]}})
                        bulk_body.append({"doc": doc_update})

                    if bulk_body:
                        bulk_response = await client.bulk(body=bulk_body, refresh=False)
                        items = bulk_response.get("items", [])
                        batch_ok = sum(1 for i in items if i.get("update", {}).get("status") in (200, 201))
                        batch_fail = len(items) - batch_ok
                        total_updated += batch_ok
                        total_failed += batch_fail

                    processed_docs += len(hits)

                    pct = round(processed_docs / total_docs * 100)
                    cpc.set_correction_progress(
                        task_id,
                        total_docs=total_docs, processed_docs=processed_docs,
                        updated_docs=total_updated, failed_docs=total_failed,
                        status="processing", started_at=started_at,
                        raw_file_id=raw_file_id, operation="reindex_fields"
                    )
                    self.update_state(state="PROGRESS", meta={
                        "status": "processing", "progress": pct,
                        "processed": processed_docs, "total": total_docs, "updated": total_updated
                    })
                    logger.info(f"[REINDEX_FIELDS] Progress: {processed_docs}/{total_docs} ({pct}%)")

                    scroll_response = await client.scroll(scroll_id=scroll_id, scroll=SCROLL_TTL)
                    scroll_id = scroll_response["_scroll_id"]
                    hits = scroll_response["hits"]["hits"]

            finally:
                try:
                    await client.clear_scroll(scroll_id=scroll_id)
                except Exception:
                    pass

            await client.indices.refresh(index="parsed_files_*")
            logger.info(f"[REINDEX_FIELDS] Done: {total_updated} updated, {total_failed} failed")

            cpc.set_correction_progress(
                task_id,
                total_docs=total_docs, processed_docs=total_docs,
                updated_docs=total_updated, failed_docs=total_failed,
                status="completed", started_at=started_at,
                raw_file_id=raw_file_id, operation="reindex_fields"
            )

            final_status = "done" if total_failed == 0 else "failed"
            await _update_reindex_status(DATABASE_URL, mapping_ids, final_status, task_id)

            return {
                "status": "success",
                "message": f"Reindexed {total_updated} documents for file {raw_file_id}",
                "raw_file_id": raw_file_id,
                "total_documents": total_docs,
                "total_updated": total_updated,
                "total_failed": total_failed,
                "task_id": task_id,
            }

        except Exception as e:
            logger.error(f"[REINDEX_FIELDS] Error: {e}", exc_info=True)
            await _update_reindex_status(DATABASE_URL, mapping_ids, "failed", task_id)
            cpc.set_correction_progress(
                task_id, status="failed",
                raw_file_id=raw_file_id, operation="reindex_fields"
            )
            return {"status": "error", "message": str(e), "raw_file_id": raw_file_id}
        finally:
            await client.close()

    return asyncio.run(_run())


async def _update_reindex_status(db_url: str, mapping_ids: list, status: str, task_id: str):
    """Обновить reindex_status и reindex_task_id в field_mappings."""
    if not mapping_ids:
        return
    try:
        import asyncpg
        url = db_url.replace("postgresql://", "").replace("postgres://", "")
        user_pass, host_db = url.split("@")
        db_user, db_pass = user_pass.split(":")
        host_port, db_name = host_db.split("/")
        db_host, db_port = host_port.split(":") if ":" in host_port else (host_port, "5432")

        conn = await asyncpg.connect(
            user=db_user, password=db_pass,
            database=db_name, host=db_host, port=int(db_port)
        )
        try:
            await conn.execute(
                "UPDATE field_mappings SET reindex_status=$1, reindex_task_id=$2 WHERE id = ANY($3)",
                status, task_id, mapping_ids
            )
        finally:
            await conn.close()
    except Exception as e:
        logger.error(f"[REINDEX_FIELDS] Failed to update reindex_status in DB: {e}")


@celery_app.task(name="rename_file_column_task", bind=True)
def rename_file_column_task(
    self,
    *,
    raw_file_id: str,
    old_column: str,
    new_column: str,
    user_id: int,
    reason: str = None
):
    """
    Переименовать ключ в additional_data по всем записям файла.

    Находит все документы с указанным raw_file_id и переименовывает
    additional_data[old_column] → additional_data[new_column].
    """

    async def _run():
        import asyncpg
        from uuid import uuid4
        from datetime import datetime, timezone
        import json

        DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@postgres:5432/k101_db")

        task_id = self.request.id
        logger.info(f"[RENAME_COLUMN] Starting rename for file {raw_file_id}: '{old_column}' → '{new_column}' (task {task_id})")

        from opensearch_client_factory import create_opensearch_client
        import correction_progress_cache as cpc

        client = create_opensearch_client(timeout=300)

        batch_id = str(uuid4())
        total_updated = 0
        total_failed_count = 0
        SCROLL_BATCH_SIZE = 500
        SCROLL_TTL = "5m"

        # Query: docs from this file that have the old column in additional_data
        query = {
            "query": {
                "bool": {
                    "must": [
                        {
                            "bool": {
                                "should": [
                                    {"term": {"raw_file_id": raw_file_id}},
                                    {"term": {"raw_file_id.keyword": raw_file_id}},
                                    {"match": {"raw_file_id": raw_file_id}}
                                ],
                                "minimum_should_match": 1
                            }
                        },
                        {"exists": {"field": f"additional_data.{old_column}"}}
                    ]
                }
            }
        }

        try:
            count_response = await client.count(index="parsed_files", body=query)
            total_docs = count_response["count"]
            logger.info(f"[RENAME_COLUMN] Found {total_docs} documents with column '{old_column}'")

            if total_docs == 0:
                # Diagnose: check if any records exist for this file at all
                file_count_query = {
                    "query": {
                        "bool": {
                            "should": [
                                {"term": {"raw_file_id": raw_file_id}},
                                {"term": {"raw_file_id.keyword": raw_file_id}},
                                {"match": {"raw_file_id": raw_file_id}}
                            ],
                            "minimum_should_match": 1
                        }
                    }
                }
                file_count = (await client.count(index="parsed_files", body=file_count_query))["count"]
                if file_count == 0:
                    message = f"File {raw_file_id} not found in parsed_files (no records)"
                else:
                    message = (
                        f"File has {file_count} records, but none have '{old_column}' in additional_data. "
                        f"Note: '{old_column}' may be a main field rather than an additional_data key."
                    )
                cpc.set_correction_progress(
                    task_id, total_docs=0, status="failed",
                    raw_file_id=raw_file_id, operation="rename_column"
                )
                return {"status": "error", "message": message, "raw_file_id": raw_file_id,
                        "total_updated": 0, "total_failed": 0}

            # Init progress
            started_at = datetime.now(timezone.utc).isoformat()
            cpc.set_correction_progress(
                task_id,
                total_docs=total_docs,
                processed_docs=0,
                updated_docs=0,
                failed_docs=0,
                status="processing",
                started_at=started_at,
                raw_file_id=raw_file_id,
                operation="rename_column"
            )
            self.update_state(state="PROGRESS", meta={"status": "processing", "progress": 0, "total": total_docs})

            # Scroll + bulk: read old value, write with new key, remove old key
            scroll_response = await client.search(
                index="parsed_files",
                body={**query, "size": SCROLL_BATCH_SIZE, "_source": [f"additional_data.{old_column}"]},
                scroll=SCROLL_TTL
            )
            scroll_id = scroll_response["_scroll_id"]
            hits = scroll_response["hits"]["hits"]
            processed_docs = 0

            try:
                while hits:
                    bulk_body = []
                    for hit in hits:
                        source = hit.get("_source") or {}
                        ad = source.get("additional_data") or {}
                        old_value = ad.get(old_column)

                        # Inline script via bulk: use update with script
                        # Simpler: just set new key and null old key via doc update
                        # We read old_value from _source, then set new=old, remove old
                        new_ad = dict(ad)
                        new_ad[new_column] = old_value
                        new_ad.pop(old_column, None)

                        bulk_body.append({"update": {"_index": "parsed_files", "_id": hit["_id"]}})
                        bulk_body.append({"doc": {"additional_data": new_ad}})

                    bulk_response = await client.bulk(body=bulk_body, refresh=False)
                    items = bulk_response.get("items", [])
                    batch_updated = sum(1 for i in items if i.get("update", {}).get("status") in (200, 201))
                    batch_failed = len(items) - batch_updated

                    total_updated += batch_updated
                    total_failed_count += batch_failed
                    processed_docs += len(hits)

                    cpc.set_correction_progress(
                        task_id,
                        total_docs=total_docs,
                        processed_docs=processed_docs,
                        updated_docs=total_updated,
                        failed_docs=total_failed_count,
                        status="processing",
                        started_at=started_at,
                        raw_file_id=raw_file_id,
                        operation="rename_column"
                    )
                    pct = round(processed_docs / total_docs * 100)
                    self.update_state(state="PROGRESS", meta={
                        "status": "processing", "progress": pct,
                        "processed": processed_docs, "total": total_docs, "updated": total_updated
                    })
                    logger.info(f"[RENAME_COLUMN] Progress: {processed_docs}/{total_docs} ({pct}%)")

                    scroll_response = await client.scroll(scroll_id=scroll_id, scroll=SCROLL_TTL)
                    scroll_id = scroll_response["_scroll_id"]
                    hits = scroll_response["hits"]["hits"]

            finally:
                try:
                    await client.clear_scroll(scroll_id=scroll_id)
                except Exception:
                    pass

            await client.indices.refresh(index="parsed_files")

            logger.info(f"[RENAME_COLUMN] Done: {total_updated} updated, {total_failed_count} failed")

            # Mark completed in Redis
            cpc.set_correction_progress(
                task_id,
                total_docs=total_docs,
                processed_docs=total_docs,
                updated_docs=total_updated,
                failed_docs=total_failed_count,
                status="completed",
                started_at=started_at,
                raw_file_id=raw_file_id,
                operation="rename_column"
            )

            # Audit log in PostgreSQL
            try:
                db_url = DATABASE_URL.replace("postgresql://", "").replace("postgres://", "")
                user_pass, host_db = db_url.split("@")
                db_user, db_pass = user_pass.split(":")
                host_port, db_name = host_db.split("/")
                db_host, db_port = host_port.split(":") if ":" in host_port else (host_port, "5432")

                conn = await asyncpg.connect(
                    user=db_user, password=db_pass,
                    database=db_name, host=db_host, port=int(db_port)
                )
                try:
                    await conn.execute("""
                        INSERT INTO document_corrections
                        (doc_id, raw_file_id, correction_type, changes_json,
                         corrected_by_user_id, reason, metadata)
                        VALUES ($1, $2, $3, $4, $5, $6, $7)
                    """,
                        f"file:{raw_file_id}",
                        raw_file_id,
                        "bulk",
                        json.dumps({"old_column": old_column, "new_column": new_column}),
                        user_id,
                        reason,
                        json.dumps({
                            "batch_id": batch_id,
                            "operation": "rename_column",
                            "total_updated": total_updated,
                            "total_failed": total_failed_count,
                            "task_id": task_id
                        })
                    )
                finally:
                    await conn.close()
            except Exception as db_error:
                logger.error(f"[RENAME_COLUMN] Failed to record in DB: {db_error}")

            return {
                "status": "success",
                "message": f"Renamed '{old_column}' → '{new_column}' in {total_updated} documents",
                "raw_file_id": raw_file_id,
                "batch_id": batch_id,
                "old_column": old_column,
                "new_column": new_column,
                "total_documents": total_docs,
                "total_updated": total_updated,
                "total_failed": total_failed_count,
                "task_id": task_id
            }

        except Exception as e:
            logger.error(f"[RENAME_COLUMN] Error: {e}", exc_info=True)
            cpc.set_correction_progress(
                task_id, status="failed",
                raw_file_id=raw_file_id, operation="rename_column"
            )
            return {
                "status": "error",
                "message": str(e),
                "raw_file_id": raw_file_id,
                "total_updated": total_updated,
                "total_failed": total_failed_count
            }
        finally:
            await client.close()

    return asyncio.run(_run())