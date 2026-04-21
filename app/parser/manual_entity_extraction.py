#!/usr/bin/env python3
"""
Manual Entity Extraction Script

Скрипт для фонового создания entities из parsed_files БЕЗ перепарсинга.
Работает медленно и стабильно, не перегружая OpenSearch.

Использование:
    # Обработать все файлы
    python manual_entity_extraction.py

    # Обработать конкретный файл
    python manual_entity_extraction.py --file-id <raw_file_id>

    # Обработать только новые файлы (без entities)
    python manual_entity_extraction.py --only-new

    # Указать batch size и delay
    python manual_entity_extraction.py --batch-size 100 --delay 5

    # Запустить в фоне (Unix)
    nohup python manual_entity_extraction.py > entity_extraction.log 2>&1 &
"""

import asyncio
import argparse
import logging
import os
import sys
from datetime import datetime
from pathlib import Path

# Добавляем путь к модулям
sys.path.insert(0, str(Path(__file__).parent))

from entity_extractor import EntityExtractor
from source_tracking import SourceTracker
from db_client import PostgresClient

# Настройка логирования
logging.basicConfig(
    level=logging.INFO,
    format='[%(asctime)s] %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('manual_entity_extraction.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)


async def get_files_to_process(postgres: PostgresClient, file_id: str = None, only_new: bool = False):
    """
    Получить список файлов для обработки.

    Args:
        postgres: PostgreSQL клиент
        file_id: Конкретный file_id для обработки (опционально)
        only_new: Обрабатывать только файлы без entities

    Returns:
        List of (raw_file_id, filename, total_rows)
    """
    if file_id:
        # Обработать конкретный файл
        query = """
            SELECT id, file_name, total_rows
            FROM raw_files
            WHERE id = $1 AND processing_status = 'extracted'
        """
        result = await postgres.pool.fetch(query, file_id)
    elif only_new:
        # Только файлы без entities
        query = """
            SELECT id, file_name, total_rows
            FROM raw_files
            WHERE processing_status = 'extracted'
              AND (extracted_entities IS NULL OR extracted_entities = 0)
            ORDER BY upload_date ASC
        """
        result = await postgres.pool.fetch(query)
    else:
        # Все файлы со статусом extracted
        query = """
            SELECT id, file_name, total_rows
            FROM raw_files
            WHERE processing_status = 'extracted'
            ORDER BY upload_date ASC
        """
        result = await postgres.pool.fetch(query)

    files = [(str(row['id']), row['file_name'], row['total_rows']) for row in result]
    logger.info(f"Found {len(files)} files to process")
    return files


async def process_file(
    raw_file_id: str,
    filename: str,
    extractor: EntityExtractor,
    tracker: SourceTracker,
    postgres: PostgresClient,
    batch_size: int = 500,
    delay: float = 2.0
):
    """
    Обработать один файл: извлечь entities и обновить source tracking.

    Args:
        raw_file_id: UUID файла
        filename: Имя файла
        extractor: EntityExtractor instance
        tracker: SourceTracker instance
        postgres: PostgresClient instance
        batch_size: Размер батча для обработки
        delay: Задержка между батчами (секунды)
    """
    logger.info(f"[{filename}] Starting entity extraction for file {raw_file_id}")
    start_time = datetime.now()

    try:
        # Извлечь entities из parsed_files
        entities = await extractor.extract_from_parsed_files(
            raw_file_id=raw_file_id,
            filename=filename,
            batch_size=batch_size
        )

        if not entities:
            logger.warning(f"[{filename}] No entities extracted (0 valid records)")
            await postgres.pool.execute(
                "UPDATE raw_files SET extracted_entities = 0 WHERE id = $1",
                raw_file_id
            )
            return 0

        logger.info(f"[{filename}] Extracted {len(entities)} unique entities")

        # Добавляем задержку перед upsert для снижения нагрузки
        await asyncio.sleep(delay)

        # Upsert entities в индекс
        count = await extractor.upsert_entities(entities, batch_size=batch_size)
        logger.info(f"[{filename}] Upserted {count} entities to index")

        # Добавляем задержку перед tracking
        await asyncio.sleep(delay)

        # Обновить source tracking
        tracked = await tracker.track_entities(
            raw_file_id=raw_file_id,
            entities=entities,
            batch_size=batch_size
        )
        logger.info(f"[{filename}] Tracked {tracked} entity sources")

        # Обновить статус в PostgreSQL
        await postgres.pool.execute(
            "UPDATE raw_files SET extracted_entities = $1 WHERE id = $2",
            count, raw_file_id
        )

        elapsed = (datetime.now() - start_time).total_seconds()
        logger.info(f"[{filename}] ✅ Completed in {elapsed:.1f}s - {count} entities created")

        return count

    except Exception as e:
        logger.error(f"[{filename}] ❌ Error: {e}", exc_info=True)
        await postgres.pool.execute(
            "UPDATE raw_files SET processing_status = 'failed', error_message = $1 WHERE id = $2",
            str(e), raw_file_id
        )
        return 0


async def main():
    parser = argparse.ArgumentParser(description='Manual Entity Extraction from parsed_files')
    parser.add_argument('--file-id', type=str, help='Process specific file by raw_file_id')
    parser.add_argument('--only-new', action='store_true', help='Process only files without entities')
    parser.add_argument('--batch-size', type=int, default=500, help='Batch size for processing (default: 500)')
    parser.add_argument('--delay', type=float, default=2.0, help='Delay between batches in seconds (default: 2.0)')
    parser.add_argument('--limit', type=int, help='Limit number of files to process')
    args = parser.parse_args()

    logger.info("=" * 80)
    logger.info("MANUAL ENTITY EXTRACTION STARTED")
    logger.info(f"Batch size: {args.batch_size}, Delay: {args.delay}s")
    logger.info("=" * 80)

    # Инициализация клиентов
    db_url = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@postgres:5432/k101_db")
    postgres = PostgresClient(db_url)
    extractor = EntityExtractor()
    tracker = SourceTracker()

    try:
        # Получить список файлов для обработки
        files = await get_files_to_process(postgres, args.file_id, args.only_new)

        if not files:
            logger.warning("No files to process")
            return

        if args.limit:
            files = files[:args.limit]
            logger.info(f"Limited to {args.limit} files")

        # Обработать каждый файл
        total_entities = 0
        processed_count = 0
        failed_count = 0

        for idx, (raw_file_id, filename, total_rows) in enumerate(files, 1):
            logger.info(f"\n[{idx}/{len(files)}] Processing: {filename} ({total_rows} rows)")

            count = await process_file(
                raw_file_id=raw_file_id,
                filename=filename,
                extractor=extractor,
                tracker=tracker,
                postgres=postgres,
                batch_size=args.batch_size,
                delay=args.delay
            )

            if count > 0:
                total_entities += count
                processed_count += 1
            else:
                failed_count += 1

            # Прогресс
            progress = (idx / len(files)) * 100
            logger.info(f"Progress: {progress:.1f}% ({idx}/{len(files)} files)")

        logger.info("=" * 80)
        logger.info("EXTRACTION COMPLETED")
        logger.info(f"Files processed: {processed_count}")
        logger.info(f"Files failed: {failed_count}")
        logger.info(f"Total entities created: {total_entities}")
        logger.info("=" * 80)

    except Exception as e:
        logger.error(f"Fatal error: {e}", exc_info=True)
        sys.exit(1)
    finally:
        await extractor.close()
        await tracker.close()


if __name__ == "__main__":
    asyncio.run(main())
