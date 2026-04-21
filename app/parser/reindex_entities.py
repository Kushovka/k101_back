#!/usr/bin/env python3
"""
Скрипт для безопасной переиндексации entities из parsed_files
Запуск: docker-compose exec parser python /app/reindex_entities.py [--clear]
"""

import asyncio
import sys
import os
import logging
from datetime import datetime
from typing import List
from opensearchpy import AsyncOpenSearch
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")

OPENSEARCH_HOST = os.getenv("OPENSEARCH_HOST", "opensearch")
OPENSEARCH_PORT = int(os.getenv("OPENSEARCH_PORT", "9200"))
PARSED_FILES_INDEX = "parsed_files"
ENTITIES_INDEX = "entities"

# Импорт EntityExtractor и ValueTracker
sys.path.insert(0, "/app")
from entity_extractor import EntityExtractor
from value_tracker import ValueTracker, ValueNormalizer


async def get_all_raw_file_ids() -> List[str]:
    """Получить все уникальные raw_file_id из parsed_files"""
    from opensearch_client_factory import create_opensearch_client
    client = create_opensearch_client(timeout=60)

    try:
        response = await client.search(
            index=PARSED_FILES_INDEX,
            body={
                "size": 0,
                "aggs": {"unique_files": {"terms": {"field": "raw_file_id.keyword", "size": 10000}}}
            },
        )
        buckets = response["aggregations"]["unique_files"]["buckets"]
        file_ids = [bucket["key"] for bucket in buckets]
        logger.info(f"Found {len(file_ids)} unique raw_file_id in parsed_files")
        return file_ids
    finally:
        await client.close()


async def clear_entities_index():
    """Очистить entities index"""
    from opensearch_client_factory import create_opensearch_client
    client = create_opensearch_client(timeout=60)

    try:
        logger.info("=" * 70)
        logger.info("CLEARING entities index")
        logger.info("=" * 70)
        resp = await client.delete_by_query(
            index=ENTITIES_INDEX,
            body={"query": {"match_all": {}}},
            conflicts="proceed",
            refresh=True
        )
        logger.info(f"✅ Deleted {resp.get('deleted', 0)} old entities")
    finally:
        await client.close()


async def reindex_entities(clear_first=False):
    """Переиндексация entities из parsed_files"""
    if clear_first:
        await clear_entities_index()

    db_url = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@postgres:5432/k101_db")
    value_tracker = ValueTracker(db_url)

    file_ids = await get_all_raw_file_ids()
    if not file_ids:
        logger.warning("No files found in parsed_files index!")
        return

    extractor = EntityExtractor()
    total_entities = 0

    try:
        for i, raw_file_id in enumerate(file_ids, 1):
            logger.info(f"[{i}/{len(file_ids)}] Processing file {raw_file_id}")

            # Проверяем raw_file_id в базе
            if not value_tracker.raw_file_exists(raw_file_id):
                logger.warning(f"⚠️ raw_file_id={raw_file_id} missing in raw_files, skipping...")
                continue

            try:
                entities = await extractor.extract_from_parsed_files(
                    raw_file_id=raw_file_id,
                    filename=f"file_{i}",
                    batch_size=1000
                )
                if entities:
                    count = await extractor.upsert_entities(entities, batch_size=500)
                    total_entities += count
                    logger.info(f"✅ [{i}/{len(file_ids)}] Upserted {count} entities (total {total_entities})")
                else:
                    logger.info(f"⚠️ [{i}/{len(file_ids)}] No entities extracted")
            except Exception as e:
                logger.error(f"❌ Error processing file {raw_file_id}: {e}", exc_info=True)
                continue
    finally:
        await extractor.close()

    logger.info("=" * 70)
    logger.info(f"✅ REINDEXING COMPLETE! Total entities: {total_entities}")
    logger.info("=" * 70)


async def main():
    """Главная функция"""
    clear_first = "--clear" in sys.argv
    if clear_first:
        logger.warning("⚠️ Will clear all existing entities before reindexing! 5 sec to cancel...")
        await asyncio.sleep(5)
    await reindex_entities(clear_first=clear_first)


if __name__ == "__main__":
    print("\n" + "=" * 70)
    print("ENTITIES REINDEXING SCRIPT")
    print("=" * 70)
    print("\nUsage:")
    print("  docker-compose exec parser python /app/reindex_entities.py")
    print("  docker-compose exec parser python /app/reindex_entities.py --clear")
    print("=" * 70 + "\n")
    asyncio.run(main())
