"""
Миграция: извлечение паспортных данных из additional_data → поле passport

Что делает:
1. Добавляет mapping поля passport во все существующие индексы parsed_files_*
2. Добавляет mapping поля passports в индекс entities
3. Сканирует все документы через Scroll API
4. Для каждого документа ищет паспорт в additional_data (по известным именам полей)
5. Bulk-обновляет документы, у которых нашёлся паспорт
6. Обновляет индекс entities аналогично

Запуск:
    python migrate_passport_field.py
    python migrate_passport_field.py --dry-run   # только посмотреть, без изменений
    python migrate_passport_field.py --index parsed_files_personal-000001  # один индекс
"""

import asyncio
import argparse
import logging
import re
import sys
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).parent / "app" / "parser"))

from opensearch_client_factory import create_opensearch_client

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────
# Известные имена полей паспорта в additional_data
# ──────────────────────────────────────────────
PASSPORT_COMBINED_KEYS = [
    "паспорт", "Паспорт", "ПАСПОРТ",
    "passport", "Passport", "PASSPORT",
    "Серия и номер паспорта", "серия и номер паспорта",
    "Серия номер паспорта", "серия номер паспорта",
    "серия_и_номер", "серия_номер",
    "passport_data", "PassportData",
    "Паспортные данные", "паспортные данные",
]

# Ключи серии — перебираем все возможные пары с ключами номера
PASSPORT_SERIAL_KEYS = [
    "серия", "Серия", "serial", "Serial",
    "серия паспорта", "Серия паспорта",
    "passport_serial", "passport_series",
]
PASSPORT_NUMBER_KEYS = [
    "номер", "Номер", "number", "Number",
    "номер паспорта", "Номер паспорта",
    "passport_number", "passport_no",
]

SCROLL_BATCH = 1000
BULK_BATCH   = 500


def validate_passport(raw: str) -> Optional[str]:
    """Нормализует паспорт к формату '4510 123456'. Возвращает None если невалидно."""
    digits = re.sub(r"\D", "", str(raw).strip())
    if len(digits) == 10:
        return f"{digits[:4]} {digits[4:]}"
    m = re.match(r"^(\d{4})\s+(\d{6})$", str(raw).strip())
    if m:
        return f"{m.group(1)} {m.group(2)}"
    return None


def extract_passport_from_additional(additional: dict) -> Optional[str]:
    """
    Пытается найти паспорт в additional_data.
    Сначала ищет в объединённых полях, затем пробует склеить серию + номер.
    """
    if not additional or not isinstance(additional, dict):
        return None

    # 1. Объединённые поля
    for key in PASSPORT_COMBINED_KEYS:
        val = additional.get(key)
        if val:
            result = validate_passport(str(val))
            if result:
                return result

    # 2. Серия + номер отдельно
    serial_val = None
    number_val = None
    for sk in PASSPORT_SERIAL_KEYS:
        if additional.get(sk):
            serial_val = re.sub(r"\D", "", str(additional[sk]))
            if serial_val:
                break
    for nk in PASSPORT_NUMBER_KEYS:
        if additional.get(nk):
            number_val = re.sub(r"\D", "", str(additional[nk]))
            if number_val:
                break

    if serial_val and number_val:
        result = validate_passport(f"{serial_val} {number_val}")
        if result:
            return result

    return None


async def add_passport_mapping(client, index_pattern: str, field_name: str = "passport",
                                field_type: str = "keyword", ignore_above: int = 11):
    """Добавляет поле в маппинг индекса (безопасно — существующие данные не трогает)."""
    try:
        await client.indices.put_mapping(
            index=index_pattern,
            body={"properties": {field_name: {"type": field_type, "ignore_above": ignore_above}}},
        )
        logger.info(f"[MAPPING] ✅ Добавлено поле '{field_name}' в {index_pattern}")
    except Exception as e:
        logger.warning(f"[MAPPING] ⚠ {index_pattern} — {e}")


async def migrate_parsed_files(client, index: str, dry_run: bool) -> dict:
    """
    Сканирует индекс parsed_files, для каждого документа без поля passport
    пытается извлечь паспорт из additional_data и bulk-обновляет.
    """
    stats = {"scanned": 0, "found": 0, "updated": 0, "errors": 0}

    # Ищем документы БЕЗ поля passport (или с null) у которых есть additional_data
    query = {
        "query": {
            "bool": {
                "must_not": {"exists": {"field": "passport"}},
                "filter": {"exists": {"field": "additional_data"}},
            }
        },
        "_source": ["additional_data"],
        "size": SCROLL_BATCH,
    }

    try:
        resp = await client.search(index=index, body=query, scroll="5m")
    except Exception as e:
        logger.error(f"[{index}] Ошибка запроса: {e}")
        return stats

    scroll_id = resp.get("_scroll_id")
    hits = resp["hits"]["hits"]
    bulk_ops = []

    while hits:
        for hit in hits:
            stats["scanned"] += 1
            additional = hit["_source"].get("additional_data") or {}
            passport = extract_passport_from_additional(additional)
            if passport:
                stats["found"] += 1
                bulk_ops.append({"update": {"_index": hit["_index"], "_id": hit["_id"]}})
                bulk_ops.append({"doc": {"passport": passport}})

        # Flush bulk
        if len(bulk_ops) >= BULK_BATCH * 2:
            if not dry_run:
                r = await client.bulk(body=bulk_ops)
                errors = [i for i in r.get("items", []) if i.get("update", {}).get("error")]
                stats["updated"] += len(bulk_ops) // 2 - len(errors)
                stats["errors"] += len(errors)
                if errors:
                    logger.warning(f"[{index}] {len(errors)} bulk errors")
            else:
                stats["updated"] += len(bulk_ops) // 2
            bulk_ops.clear()
            logger.info(f"[{index}] scanned={stats['scanned']} found={stats['found']}")

        resp = await client.scroll(scroll_id=scroll_id, scroll="5m")
        scroll_id = resp.get("_scroll_id")
        hits = resp["hits"]["hits"]

    # Остаток
    if bulk_ops:
        if not dry_run:
            r = await client.bulk(body=bulk_ops)
            errors = [i for i in r.get("items", []) if i.get("update", {}).get("error")]
            stats["updated"] += len(bulk_ops) // 2 - len(errors)
            stats["errors"] += len(errors)
        else:
            stats["updated"] += len(bulk_ops) // 2
        bulk_ops.clear()

    if scroll_id:
        try:
            await client.clear_scroll(scroll_id=scroll_id)
        except Exception:
            pass

    return stats


async def migrate_entities(client, dry_run: bool) -> dict:
    """
    Обновляет индекс entities: строит массив passports из additional_data
    для сущностей у которых он ещё не заполнен.
    """
    stats = {"scanned": 0, "found": 0, "updated": 0, "errors": 0}
    index = "entities"

    query = {
        "query": {
            "bool": {
                "must_not": {"exists": {"field": "passports"}},
                "filter": {"exists": {"field": "additional_data"}},
            }
        },
        "_source": ["additional_data"],
        "size": SCROLL_BATCH,
    }

    try:
        resp = await client.search(index=index, body=query, scroll="5m")
    except Exception as e:
        logger.error(f"[entities] Ошибка запроса: {e}")
        return stats

    scroll_id = resp.get("_scroll_id")
    hits = resp["hits"]["hits"]
    bulk_ops = []

    while hits:
        for hit in hits:
            stats["scanned"] += 1
            additional = hit["_source"].get("additional_data") or {}
            passport = extract_passport_from_additional(additional)
            if passport:
                stats["found"] += 1
                bulk_ops.append({"update": {"_index": "entities", "_id": hit["_id"]}})
                bulk_ops.append({"doc": {"passports": [passport]}})

        if len(bulk_ops) >= BULK_BATCH * 2:
            if not dry_run:
                r = await client.bulk(body=bulk_ops)
                errors = [i for i in r.get("items", []) if i.get("update", {}).get("error")]
                stats["updated"] += len(bulk_ops) // 2 - len(errors)
                stats["errors"] += len(errors)
            else:
                stats["updated"] += len(bulk_ops) // 2
            bulk_ops.clear()
            logger.info(f"[entities] scanned={stats['scanned']} found={stats['found']}")

        resp = await client.scroll(scroll_id=scroll_id, scroll="5m")
        scroll_id = resp.get("_scroll_id")
        hits = resp["hits"]["hits"]

    if bulk_ops:
        if not dry_run:
            r = await client.bulk(body=bulk_ops)
            errors = [i for i in r.get("items", []) if i.get("update", {}).get("error")]
            stats["updated"] += len(bulk_ops) // 2 - len(errors)
            stats["errors"] += len(errors)
        else:
            stats["updated"] += len(bulk_ops) // 2

    if scroll_id:
        try:
            await client.clear_scroll(scroll_id=scroll_id)
        except Exception:
            pass

    return stats


async def run(target_index: Optional[str], dry_run: bool):
    client = create_opensearch_client(timeout=120)

    try:
        # ── 1. Обновляем маппинги ──────────────────────────────────────
        logger.info("=" * 60)
        logger.info("Шаг 1: Обновление маппингов")
        logger.info("=" * 60)

        if not dry_run:
            # Новые индексы (template-based)
            await add_passport_mapping(client, "parsed_files_*", "passport")
            # Legacy индекс
            await add_passport_mapping(client, "parsed_files_legacy", "passport")
            # Entities
            await add_passport_mapping(client, "entities", "passports", "keyword", 11)
        else:
            logger.info("[DRY-RUN] Маппинги не обновляются")

        # ── 2. Получаем список индексов ────────────────────────────────
        logger.info("=" * 60)
        logger.info("Шаг 2: Сканирование индексов")
        logger.info("=" * 60)

        if target_index:
            indices = [target_index]
        else:
            # Все индексы parsed_files
            all_indices = await client.indices.get(index="parsed_files_*")
            indices = sorted(all_indices.keys())
            # Добавляем legacy если существует
            try:
                await client.indices.get(index="parsed_files_legacy")
                indices.append("parsed_files_legacy")
            except Exception:
                pass

        logger.info(f"Найдено индексов: {len(indices)}")
        for idx in indices:
            logger.info(f"  - {idx}")

        # ── 3. Миграция parsed_files ───────────────────────────────────
        total = {"scanned": 0, "found": 0, "updated": 0, "errors": 0}
        for idx in indices:
            logger.info(f"\n[{idx}] Начало миграции...")
            stats = await migrate_parsed_files(client, idx, dry_run)
            for k in total:
                total[k] += stats[k]
            suffix = " [DRY-RUN]" if dry_run else ""
            logger.info(
                f"[{idx}]{suffix} scanned={stats['scanned']} "
                f"found={stats['found']} updated={stats['updated']} errors={stats['errors']}"
            )

        logger.info("\n" + "=" * 60)
        logger.info(f"parsed_files ИТОГО: scanned={total['scanned']} "
                    f"found={total['found']} updated={total['updated']} errors={total['errors']}")

        # ── 4. Миграция entities ───────────────────────────────────────
        logger.info("=" * 60)
        logger.info("Шаг 3: Миграция entities")
        logger.info("=" * 60)
        if not target_index:  # entities не трогаем если указан конкретный индекс
            estats = await migrate_entities(client, dry_run)
            suffix = " [DRY-RUN]" if dry_run else ""
            logger.info(
                f"[entities]{suffix} scanned={estats['scanned']} "
                f"found={estats['found']} updated={estats['updated']} errors={estats['errors']}"
            )

        logger.info("=" * 60)
        logger.info("✅ Миграция завершена")
        logger.info("=" * 60)

    finally:
        await client.close()


def main():
    parser = argparse.ArgumentParser(description="Migrate passport field in OpenSearch")
    parser.add_argument("--dry-run", action="store_true",
                        help="Только подсчитать без записи изменений")
    parser.add_argument("--index", default=None,
                        help="Мигрировать только указанный индекс")
    args = parser.parse_args()

    if args.dry_run:
        logger.info("⚠️  DRY-RUN режим: данные НЕ изменяются")

    asyncio.run(run(args.index, args.dry_run))


if __name__ == "__main__":
    main()
