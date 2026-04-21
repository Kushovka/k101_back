from opensearchpy import AsyncOpenSearch
from opensearchpy.helpers import async_bulk
from hashlib import sha1
from typing import List, Dict, Any, Tuple, Optional
import os
import logging
import sys
from pathlib import Path

# Для импорта GROUP_SLUG_MAP и get_write_alias из init_opensearch
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

logger = logging.getLogger(__name__)

OPENSEARCH_HOST = os.getenv("OPENSEARCH_HOST", "opensearch")
OPENSEARCH_PORT = int(os.getenv("OPENSEARCH_PORT", 9200))
INDEX_NAME = "parsed_files"

# Маппинг групп → slug (дублируем здесь чтобы избежать circular import)
_GROUP_SLUG_MAP = {
    "Личная информация": "personal",
    "Телеграм базы": "telegram",
    "Доставка/Логистика": "delivery",
    "HR/Кадры": "hr",
    "Финансовые данные": "finance",
    "Автомобильные данные": "vehicle",
    "Компании и организации": "company",
    "Неклассифицировано": "unclassified",
    "Пользовательская группа": "custom",
}


def get_write_index(file_group: Optional[str] = None) -> str:
    """
    Получить имя write alias для указанной группы файлов.
    Если группа не указана — пишем в unclassified.
    """
    if not file_group:
        return "parsed_files_unclassified_write"
    slug = _GROUP_SLUG_MAP.get(file_group, "unclassified")
    return f"parsed_files_{slug}_write"


def get_opensearch_client() -> AsyncOpenSearch:
    """
    Create a new OpenSearch client instance.
    Important: Create new client in each task to avoid event loop issues with Celery fork.
    """
    from opensearch_client_factory import create_opensearch_client
    return create_opensearch_client(timeout=600, max_retries=3, retry_on_timeout=True, http_compress=True)


def generate_doc_id(record: Dict[str, Any], raw_file_id: str = None, row_number: int = None) -> str:
    """
    Генерирует уникальный ID для записи в parsed_files.

    Каждая запись уникальна по: raw_file_id + row_number + основной идентификатор
    Это позволяет хранить одного человека из разных файлов как разные записи,
    которые потом объединятся в entities индексе.

    Args:
        record: Данные записи
        raw_file_id: UUID файла источника
        row_number: Номер строки в файле

    Приоритет основного идентификатора:
    1. Email (уникален и стабилен)
    2. Телефон (уникален и стабилен)
    3. Комбинация имени (может быть не уникальна)

    Environment Variables:
        PARSE_ALL_ROWS: Если True, создает ID для ВСЕХ строк (даже без идентификаторов)
                        используя позицию в файле. По умолчанию False.

    Raises:
        ValueError: Если недостаточно данных для генерации ID (только если PARSE_ALL_ROWS=False)
    """
    email = str(record.get("email") or "").strip().lower()
    phone = str(record.get("phone") or "").strip()
    first_name = str(record.get("first_name") or "").strip()
    last_name = str(record.get("last_name") or "").strip()
    middle_name = str(record.get("middle_name") or "").strip()

    # Определяем основной идентификатор
    primary_id = None

    # Приоритет 1: Email
    if email:
        primary_id = f"email:{email}"
    # Приоритет 2: Телефон
    elif phone:
        primary_id = f"phone:{phone}"
    # Приоритет 3: SNILS (уникальный идентификатор)
    elif record.get("snils"):
        primary_id = f"snils:{record.get('snils')}"
    # Приоритет 4: IPN (уникальный идентификатор)
    elif record.get("ipn"):
        primary_id = f"ipn:{record.get('ipn')}"
    # Приоритет 5: ФИО + дополнительное поле (ТОЛЬКО birthday или address)
    elif first_name and last_name:
        birthday = record.get("birthday")
        address = record.get("address")

        if birthday:
            # ФИО + дата рождения - хорошая комбинация
            name_key = f"name+birthday:{last_name}_{first_name}_{middle_name}|{birthday}".lower()
            primary_id = name_key
        elif address:
            # ФИО + адрес
            name_key = f"name+address:{last_name}_{first_name}_{middle_name}|{address}".lower()
            primary_id = name_key
        elif raw_file_id and row_number is not None:
            # ФИО + позиция в файле (fallback для parsed_files)
            # Это нормально для parsed_files, т.к. каждая строка уникальна в рамках файла
            name_key = f"name:{last_name}_{first_name}_{middle_name}".lower()
            primary_id = name_key
            logger.warning(f"Using name+file position: {last_name} {first_name} at row {row_number}")
        else:
            # ТОЛЬКО ФИО без дополнительных полей
            parse_all_rows = os.getenv("PARSE_ALL_ROWS", "False").lower() == "true"

            if parse_all_rows:
                # В режиме PARSE_ALL_ROWS разрешаем создавать ID только по ФИО
                name_key = f"name_only:{last_name}_{first_name}_{middle_name}".lower()
                primary_id = name_key
                logger.info(f"[PARSE_ALL_ROWS] Using name only: {last_name} {first_name}")
            else:
                # Стандартный режим: пропускаем
                logger.warning(f"Cannot generate ID from name only (no birthday/address): {last_name} {first_name}")
                raise ValueError(f"Insufficient data: name only without birthday/address")
    # Приоритет 6: FALLBACK - используем только файл и строку
    elif raw_file_id and row_number is not None:
        primary_id = f"anonymous:row_{row_number}"
        logger.warning(f"No identifiers found, using file position: row {row_number}")
    else:
        # Проверяем режим PARSE_ALL_ROWS
        parse_all_rows = os.getenv("PARSE_ALL_ROWS", "False").lower() == "true"

        if parse_all_rows:
            # В режиме PARSE_ALL_ROWS создаем ID для всех строк
            # Используем хеш от всех доступных полей (даже если это только additional_data)
            import json
            # Сортируем ключи для детерминированности
            sorted_data = dict(sorted(record.items()))
            data_str = json.dumps(sorted_data, sort_keys=True, ensure_ascii=False)
            primary_id = f"hash:{sha1(data_str.encode('utf-8')).hexdigest()[:16]}"
            logger.info(f"[PARSE_ALL_ROWS] Creating ID from data hash for row {row_number}")
        else:
            # Стандартный режим: пропускаем запись
            logger.error(f"Cannot generate stable ID: insufficient data in record {record}")
            raise ValueError(f"Insufficient data to generate ID: need at least one identifier (email, phone, name, or file position)")

    # Сильные идентификаторы — глобальный ID (без file prefix) для дедупликации через upsert.
    # Слабые — file-specific чтобы избежать ложных мержей.
    strong_prefixes = ("email:", "phone:", "snils:", "ipn:", "name+birthday:", "name+address:")
    primary_id_is_strong = primary_id and any(primary_id.startswith(p) for p in strong_prefixes)

    if primary_id_is_strong:
        # Глобальный ID — одинаковые люди из разных файлов получат одинаковый ID
        unique_key = primary_id
    elif raw_file_id and row_number is not None:
        # Слабый идентификатор — привязка к файлу
        unique_key = f"file:{raw_file_id}:row:{row_number}:{primary_id}"
    else:
        unique_key = primary_id

    return sha1(unique_key.encode("utf-8")).hexdigest()


def normalize_record(record: Dict[str, Any]) -> Dict[str, Any]:
    """Нормализация: trim, lowercase emails, normalize phones, удаление None."""
    import re

    def normalize_phone(phone: str) -> str:
        """Normalize phone to E.164 format (+7XXXXXXXXXX)"""
        digits = re.sub(r'[^\d+]', '', phone)
        if digits.startswith('+'):
            digits = digits[1:]
        if digits.startswith('8') and len(digits) == 11:
            digits = '7' + digits[1:]
        if digits.startswith('7') and len(digits) == 11:
            return '+' + digits
        if len(digits) == 10:
            return '+7' + digits
        if len(digits) >= 10:
            return '+' + digits
        return phone  # Return as-is if can't normalize

    NAME_FIELDS = {"first_name", "last_name", "middle_name"}

    norm = {}
    for k, v in record.items():
        if v is None:
            continue
        if isinstance(v, str):
            val = v.strip()
            if "email" in k.lower():
                val = val.lower()
            elif "phone" in k.lower() or k.lower() == "телефон":
                val = normalize_phone(val)
            elif k in NAME_FIELDS:
                val = val.title()
            norm[k] = val
        else:
            norm[k] = v
    return norm


async def _execute_bulk_operation(
    opensearch: AsyncOpenSearch,
    actions: List[Dict[str, Any]],
    skip_duplicates: bool
) -> Tuple[int, int, int]:
    """
    Выполняет bulk операцию в OpenSearch.

    Args:
        opensearch: OpenSearch client
        actions: Список операций для bulk API
        skip_duplicates: Режим обработки дубликатов

    Returns:
        Tuple[success_count, duplicate_count, actual_failed_count]
    """
    import time

    start_time = time.time()
    success, failed_items = await async_bulk(
        opensearch,
        actions,
        raise_on_error=False,
        stats_only=False,
        refresh=False,  # НЕ делать refresh после каждого батча (КРИТИЧНО!)
        chunk_size=5000,  # ОПТИМИЗИРОВАНО: увеличено до 5000 для throughput
        request_timeout=900  # 15 минут для больших файлов
    )
    elapsed = time.time() - start_time

    # Подсчитываем дубликаты (version_conflict_engine_exception)
    batch_duplicates = 0
    other_errors = []

    if failed_items:
        for item in failed_items:
            error_info = item.get('create', {}) or item.get('update', {})
            error = error_info.get('error', {})
            error_type = error.get('type', '')

            if error_type == 'version_conflict_engine_exception':
                batch_duplicates += 1
            else:
                other_errors.append({
                    'type': error_type,
                    'reason': error.get('reason', 'unknown'),
                    'doc_id': error_info.get('_id', 'unknown'),
                    'caused_by': error.get('caused_by', {}).get('type', '')
                })

    failed = len(failed_items) if failed_items else 0
    actual_failed = failed - batch_duplicates

    if skip_duplicates:
        logger.info(f"[OK] Bulk create: {success} новых, {batch_duplicates} дубликатов пропущено, {actual_failed} ошибок ({elapsed:.2f}s)")
    else:
        logger.info(f"[OK] Bulk upsert: {success} успешно, {failed} ошибок ({elapsed:.2f}s)")

    if actual_failed > 0:
        logger.error(f"[ERROR] {actual_failed} records FAILED during bulk operation!")

        # Группируем ошибки по типам
        error_summary = {}
        for err in other_errors:
            err_type = err['type']
            if err_type not in error_summary:
                error_summary[err_type] = []
            error_summary[err_type].append(err)

        # Логируем каждый тип ошибки с примерами
        for err_type, errors in error_summary.items():
            logger.error(f"[ERROR] {len(errors)} records failed with '{err_type}'")
            for err in errors[:3]:
                logger.error(f"  - doc_id={err['doc_id']}, reason={err['reason']}, caused_by={err['caused_by']}")

    return success, batch_duplicates, actual_failed


async def bulk_store_to_opensearch(records: List[Dict[str, Any]], batch_size: int = 2000, raw_file_id: str = None, skip_duplicates: bool = None, parse_all_rows: bool = None, file_group: str = None, opensearch_client: AsyncOpenSearch = None) -> Tuple[int, int, int]:
    """
    Массово сохраняет записи в OpenSearch с использованием bulk API.

    Args:
        records: Список записей для сохранения
        batch_size: Размер батча для отправки (по умолчанию 2000)
        raw_file_id: UUID файла источника (для генерации уникальных ID)
        skip_duplicates: Если True, пропускает дубликаты (используя op_type=create).
                        Если False, обновляет существующие записи (используя upsert).
        parse_all_rows: Если True, создает ID для ВСЕХ строк (даже без идентификаторов).
                       Если None, берется из ENV переменной PARSE_ALL_ROWS.

    Returns:
        Tuple[int, int, int]: (новых записей, дубликатов пропущено, ошибок)

    Raises:
        Exception: При критических ошибках записи в OpenSearch
    """
    if not records:
        logger.debug("No records to store")
        return 0, 0, 0

    # Если skip_duplicates не задан явно, берем из ENV
    if skip_duplicates is None:
        skip_duplicates = os.getenv("SKIP_DUPLICATES_IN_PARSED_FILES", "False").lower() == "true"

    # Если parse_all_rows не задан явно, берем из ENV
    if parse_all_rows is None:
        parse_all_rows = os.getenv("PARSE_ALL_ROWS", "False").lower() == "true"

    # Временно переопределяем ENV для generate_doc_id
    original_parse_all_rows = os.environ.get("PARSE_ALL_ROWS")
    os.environ["PARSE_ALL_ROWS"] = "true" if parse_all_rows else "false"

    logger.info(f"[BULK] Starting bulk store: {len(records)} records, raw_file_id={raw_file_id}, file_group={file_group}, skip_duplicates={skip_duplicates}, parse_all_rows={parse_all_rows}")

    # Переиспользуем клиент если передан, иначе создаём новый
    opensearch = opensearch_client or get_opensearch_client()
    own_client = opensearch_client is None

    # Определяем целевой индекс (write alias группы или fallback на legacy)
    target_index = get_write_index(file_group)
    try:
        alias_exists = await opensearch.indices.exists_alias(name=target_index)
        if not alias_exists:
            logger.warning(f"[BULK] Write alias '{target_index}' not found, falling back to '{INDEX_NAME}'")
            target_index = INDEX_NAME
    except Exception:
        logger.warning(f"[BULK] Could not check alias '{target_index}', falling back to '{INDEX_NAME}'")
        target_index = INDEX_NAME
    logger.info(f"[BULK] Target index: {target_index}")

    actions: List[Dict[str, Any]] = []
    skipped_records = 0
    duplicate_records = 0
    new_records = 0
    total_failed = 0

    for idx, record in enumerate(records):
        try:
            norm = normalize_record(record)
            # Логируем первые 3 записи для диагностики
            if idx < 3:
                logger.info(f"[BULK] Record {idx}: first_name={record.get('first_name')}, last_name={record.get('last_name')}, phone={record.get('phone')}, email={record.get('email')}")
            # Передаем raw_file_id и row_number для уникальности
            doc_id = generate_doc_id(norm, raw_file_id=raw_file_id, row_number=idx)

            # Добавляем source_files для отслеживания источников
            if raw_file_id:
                norm["source_files"] = [{"raw_file_id": raw_file_id, "row_number": idx}]

            # Добавляем file_group в запись
            if file_group:
                norm["file_group"] = file_group

            if skip_duplicates:
                # Режим skip дубликатов: используем op_type=create (вернет ошибку если документ существует)
                actions.append({
                    "_op_type": "create",
                    "_index": target_index,
                    "_id": doc_id,
                    "_source": norm
                })
            else:
                # Режим upsert: обновляем существующие записи
                actions.append({
                    "_op_type": "update",
                    "_index": target_index,
                    "_id": doc_id,
                    "script": {
                        "source": """
                            // 1. Merge source_files with dedup by raw_file_id
                            if (params.data.containsKey('source_files')) {
                                if (ctx._source.source_files == null) {
                                    ctx._source.source_files = params.data.source_files;
                                } else {
                                    for (sf in params.data.source_files) {
                                        boolean exists = false;
                                        for (existing in ctx._source.source_files) {
                                            if (existing.raw_file_id == sf.raw_file_id) {
                                                exists = true; break;
                                            }
                                        }
                                        if (!exists) { ctx._source.source_files.add(sf); }
                                    }
                                }
                            }
                            // 2. Generic merge (skip source_files)
                            for (entry in params.data.entrySet()) {
                                def k = entry.getKey();
                                def v = entry.getValue();
                                if (v == null || k == 'source_files') continue;
                                if (!ctx._source.containsKey(k) || ctx._source[k] == null) {
                                    ctx._source[k] = v;
                                } else if (ctx._source[k] instanceof List && v instanceof List) {
                                    for (item in v) {
                                        if (!ctx._source[k].contains(item)) {
                                            ctx._source[k].add(item);
                                        }
                                    }
                                }
                            }
                        """,
                        "lang": "painless",
                        "params": {"data": norm}
                    },
                    "upsert": norm
                })

            # Отправляем батчами
            if len(actions) >= batch_size:
                try:
                    success, batch_duplicates, actual_failed = await _execute_bulk_operation(
                        opensearch, actions, skip_duplicates
                    )
                    new_records += success
                    duplicate_records += batch_duplicates
                    total_failed += actual_failed
                except Exception as e:
                    logger.error(f"[ERROR] Bulk operation error: {e}", exc_info=True)
                    raise
                actions.clear()

        except ValueError as e:
            # Пропускаем записи с недостаточными данными
            logger.debug(f"Skipping record due to insufficient data: {e}")
            skipped_records += 1
            continue
        except Exception as e:
            logger.error(f"Error processing record: {e}", exc_info=True)
            skipped_records += 1
            continue

    # Отправляем оставшиеся
    if actions:
        try:
            logger.info(f"[BULK] Sending final batch of {len(actions)} actions")
            success, batch_duplicates, actual_failed = await _execute_bulk_operation(
                opensearch, actions, skip_duplicates
            )
            new_records += success
            duplicate_records += batch_duplicates
            total_failed += actual_failed
        except Exception as e:
            logger.error(f"[ERROR] Final bulk operation error: {e}", exc_info=True)
            raise

    # Итоговая статистика
    total_processed = len(records)
    if skipped_records > 0:
        logger.warning(f"[SKIP] Skipped {skipped_records} records due to validation errors")
    if duplicate_records > 0:
        logger.info(f"[SKIP] Skipped {duplicate_records} duplicate records (already in parsed_files)")

    logger.info(f"[SUMMARY] Processed: {total_processed}, New: {new_records}, Skipped validation: {skipped_records}, Skipped duplicates: {duplicate_records}, Failed: {total_failed}")

    # Восстанавливаем оригинальную ENV переменную
    if original_parse_all_rows is not None:
        os.environ["PARSE_ALL_ROWS"] = original_parse_all_rows
    else:
        os.environ.pop("PARSE_ALL_ROWS", None)

    # Close client connection only if we created it
    if own_client:
        await opensearch.close()

    return new_records, duplicate_records, total_failed


async def store_to_opensearch(record: dict):
    """
    Сохраняет одиночный документ в OpenSearch.
    ВНИМАНИЕ: Для больших объемов данных используйте bulk_store_to_opensearch!
    """
    client = get_opensearch_client()
    try:
        norm = normalize_record(record)
        doc_id = generate_doc_id(norm)

        await client.update(
            index=INDEX_NAME,
            id=doc_id,
            body={
                "script": {
                    "source": """
                        // 1. Merge source_files with dedup by raw_file_id
                        if (params.data.containsKey('source_files')) {
                            if (ctx._source.source_files == null) {
                                ctx._source.source_files = params.data.source_files;
                            } else {
                                for (sf in params.data.source_files) {
                                    boolean exists = false;
                                    for (existing in ctx._source.source_files) {
                                        if (existing.raw_file_id == sf.raw_file_id) {
                                            exists = true; break;
                                        }
                                    }
                                    if (!exists) { ctx._source.source_files.add(sf); }
                                }
                            }
                        }
                        // 2. Generic merge (skip source_files)
                        for (entry in params.data.entrySet()) {
                            def k = entry.getKey();
                            def v = entry.getValue();
                            if (v == null || k == 'source_files') continue;
                            if (!ctx._source.containsKey(k) || ctx._source[k] == null) {
                                ctx._source[k] = v;
                            } else if (ctx._source[k] instanceof List && v instanceof List) {
                                for (item in v) {
                                    if (!ctx._source[k].contains(item)) {
                                        ctx._source[k].add(item);
                                    }
                                }
                            }
                        }
                    """,
                    "lang": "painless",
                    "params": {"data": norm}
                },
                "upsert": norm
            }
        )
    except Exception as e:
        logger.error(f"[ERROR] Failed to store record in OpenSearch: {e}")
    finally:
        await client.close()
