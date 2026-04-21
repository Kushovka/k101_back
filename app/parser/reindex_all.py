#!/usr/bin/env python3
"""
Скрипт для переиндексации всех данных с нормализацией телефонов
Работает БЕЗ потери данных - читает из существующих индексов
"""

import asyncio
import sys
import os
import re
from typing import List, Dict, Any

# Добавляем путь к parser модулю
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'app', 'parser'))

from opensearchpy import AsyncOpenSearch
from opensearchpy.helpers import async_bulk
import logging

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

OPENSEARCH_HOST = os.getenv("OPENSEARCH_HOST", "localhost")
OPENSEARCH_PORT = int(os.getenv("OPENSEARCH_PORT", "19200"))
PARSED_FILES_INDEX = "parsed_files"
ENTITIES_INDEX = "entities"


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
    return phone


async def reindex_parsed_files():
    """
    Переиндексация parsed_files с нормализацией телефонов
    Читает все записи, применяет нормализацию и перезаписывает
    """
    from opensearch_client_factory import create_opensearch_client
    client = create_opensearch_client(timeout=300, max_retries=3, retry_on_timeout=True)

    try:
        logger.info("=" * 70)
        logger.info("STEP 1: Reindexing parsed_files with phone normalization")
        logger.info("=" * 70)

        # Получаем все документы с scroll
        query = {"query": {"match_all": {}}, "size": 1000}

        response = await client.search(
            index=PARSED_FILES_INDEX,
            body=query,
            scroll="10m"
        )

        scroll_id = response.get("_scroll_id")
        hits = response["hits"]["hits"]
        total = response["hits"]["total"]["value"]

        logger.info(f"Found {total} documents in parsed_files")

        processed = 0
        reindexed = 0
        actions = []

        while hits:
            for hit in hits:
                old_id = hit["_id"]
                record = hit["_source"]

                # Нормализуем телефон если есть
                if "phone" in record and record["phone"]:
                    old_phone = record["phone"]
                    normalized_phone = normalize_phone(old_phone)
                    if old_phone != normalized_phone:
                        record["phone"] = normalized_phone
                        logger.debug(f"Normalized phone: {old_phone} -> {normalized_phone}")

                # Нормализуем email если есть
                if "email" in record and record["email"]:
                    record["email"] = record["email"].strip().lower()

                # Генерируем новый ID с нормализованными данными
                from parser_service.utils.opensearch_utils import generate_doc_id
                try:
                    new_id = generate_doc_id(record)
                except ValueError:
                    logger.warning(f"Skipping record - cannot generate ID: {record}")
                    processed += 1
                    continue

                # Добавляем в bulk actions
                actions.append({
                    "_op_type": "index",  # Используем index вместо update
                    "_index": PARSED_FILES_INDEX,
                    "_id": new_id,
                    "_source": record
                })

                processed += 1

                # Отправляем батчами по 500
                if len(actions) >= 500:
                    success, failed = await async_bulk(
                        client,
                        actions,
                        raise_on_error=False,
                        stats_only=True
                    )
                    reindexed += success
                    if failed > 0:
                        logger.warning(f"Failed to index {failed} documents")

                    logger.info(f"Progress: {processed}/{total} processed, {reindexed} reindexed")
                    actions = []

            # Следующая страница
            if scroll_id:
                response = await client.scroll(scroll_id=scroll_id, scroll="10m")
                scroll_id = response.get("_scroll_id")
                hits = response["hits"]["hits"]
            else:
                break

        # Финальный батч
        if actions:
            success, failed = await async_bulk(
                client,
                actions,
                raise_on_error=False,
                stats_only=True
            )
            reindexed += success
            if failed > 0:
                logger.warning(f"Failed to index {failed} documents")

        # Очистка scroll
        if scroll_id:
            await client.clear_scroll(scroll_id=scroll_id)

        logger.info(f"✅ Reindexed {reindexed} documents in parsed_files")
        return processed

    finally:
        await client.close()


async def clear_entities_index():
    """Очистить entities index"""
    from opensearch_client_factory import create_opensearch_client
    client = create_opensearch_client(timeout=60)

    try:
        logger.info("=" * 70)
        logger.info("STEP 2: Clearing entities index")
        logger.info("=" * 70)

        response = await client.delete_by_query(
            index=ENTITIES_INDEX,
            body={"query": {"match_all": {}}},
            conflicts="proceed",
            refresh=True
        )

        deleted = response.get("deleted", 0)
        logger.info(f"✅ Deleted {deleted} old entities")

    finally:
        await client.close()


async def get_all_raw_file_ids():
    """Получить все уникальные raw_file_id из parsed_files"""
    from opensearch_client_factory import create_opensearch_client
    client = create_opensearch_client(timeout=60)

    try:
        response = await client.search(
            index=PARSED_FILES_INDEX,
            body={
                "size": 0,
                "aggs": {
                    "unique_files": {
                        "terms": {
                            "field": "raw_file_id.keyword",
                            "size": 10000
                        }
                    }
                }
            }
        )

        buckets = response["aggregations"]["unique_files"]["buckets"]
        file_ids = [bucket["key"] for bucket in buckets]

        logger.info(f"Found {len(file_ids)} unique raw_file_id")
        return file_ids

    finally:
        await client.close()


async def reindex_entities():
    """Переиндексация entities из обновленного parsed_files"""

    logger.info("=" * 70)
    logger.info("STEP 3: Re-extracting entities from normalized parsed_files")
    logger.info("=" * 70)

    # Получаем список файлов
    file_ids = await get_all_raw_file_ids()

    if not file_ids:
        logger.warning("No files found in parsed_files index!")
        return

    # Импортируем EntityExtractor
    from entity_extractor import EntityExtractor

    extractor = EntityExtractor()
    total_entities = 0

    try:
        for i, raw_file_id in enumerate(file_ids, 1):
            logger.info(f"[{i}/{len(file_ids)}] Processing file {raw_file_id}")

            # Извлекаем entities
            entities = await extractor.extract_from_parsed_files(
                raw_file_id=raw_file_id,
                filename=f"file_{i}",
                batch_size=1000
            )

            if entities:
                # Upsert в entities index
                count = await extractor.upsert_entities(entities, batch_size=500)
                total_entities += count
                logger.info(f"✅ [{i}/{len(file_ids)}] Upserted {count} entities (total: {total_entities})")
            else:
                logger.info(f"⚠️ [{i}/{len(file_ids)}] No entities extracted")

        logger.info(f"✅ Total entities created: {total_entities}")

    finally:
        await extractor.close()


async def main():
    """Главная функция"""
    logger.info("=" * 70)
    logger.info("REINDEXING ALL DATA WITH PHONE NORMALIZATION")
    logger.info("=" * 70)
    logger.info("")
    logger.info("This script will:")
    logger.info("1. Reindex parsed_files with normalized phones")
    logger.info("2. Clear entities index")
    logger.info("3. Re-extract entities from normalized data")
    logger.info("")

    try:
        # 1. Переиндексация parsed_files
        await reindex_parsed_files()

        # 2. Очистка entities
        await clear_entities_index()

        # 3. Извлечение entities
        await reindex_entities()

        logger.info("=" * 70)
        logger.info("✅ REINDEXING COMPLETE!")
        logger.info("=" * 70)

    except Exception as e:
        logger.error(f"❌ Error during reindexing: {e}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
