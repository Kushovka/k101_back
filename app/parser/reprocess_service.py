"""
Reprocessing Service for Phase 3 Mini-ELT

This service handles reprocessing of files already stored in MinIO.
Allows applying new parsing logic, fixing data errors, or updating entities.
"""

import asyncio
import logging
from typing import List, Dict, Any, Optional
from datetime import datetime
from pathlib import Path
import tempfile

from s3_storage import S3Storage
from db_client import PostgresClient
from parser_service.universal_parser.universal_parser import UniversalParser
from parser_service.utils.opensearch_utils import bulk_store_to_opensearch
from entity_extractor import EntityExtractor
from source_tracking import SourceTracker

logger = logging.getLogger(__name__)


class ReprocessingService:
    """Service for reprocessing files from MinIO"""

    def __init__(self):
        self.s3 = S3Storage()
        self.postgres = PostgresClient()
        self.parser = UniversalParser()
        self.entity_extractor = EntityExtractor()
        self.source_tracker = SourceTracker()

    async def reprocess_file(
        self,
        raw_file_id: str,
        reparse: bool = True,
        re_extract_entities: bool = True,
        dry_run: bool = False
    ) -> Dict[str, Any]:
        """
        Reprocess a single file from MinIO

        Args:
            raw_file_id: UUID of the file in raw_files table
            reparse: Re-parse the file to parsed_files (update existing records)
            re_extract_entities: Re-extract entities to entities index
            dry_run: Test mode - don't actually update data

        Returns:
            Dict with reprocessing results
        """
        logger.info(f"[REPROCESS] Starting reprocess for file: {raw_file_id}")
        logger.info(f"[REPROCESS] Options: reparse={reparse}, re_extract={re_extract_entities}, dry_run={dry_run}")

        try:
            # 1. Get file metadata from PostgreSQL
            file_info = await self.postgres.get_raw_file(raw_file_id)
            if not file_info:
                raise ValueError(f"File {raw_file_id} not found in raw_files table")

            logger.info(f"[REPROCESS] File: {file_info['file_name']}")
            logger.info(f"[REPROCESS] S3 location: s3://{file_info['s3_bucket']}/{file_info['s3_key']}")

            # 2. Download file from MinIO
            logger.info(f"[REPROCESS] Downloading from MinIO...")
            with tempfile.NamedTemporaryFile(delete=False, suffix=Path(file_info['file_name']).suffix) as tmp_file:
                temp_path = tmp_file.name

            await self.s3.download_file(
                bucket=file_info['s3_bucket'],
                key=file_info['s3_key'],
                local_path=temp_path
            )
            logger.info(f"[REPROCESS] Downloaded to: {temp_path}")

            results = {
                "raw_file_id": raw_file_id,
                "file_name": file_info['file_name'],
                "reparsed_records": 0,
                "extracted_entities": 0,
                "tracked_sources": 0,
                "dry_run": dry_run
            }

            # 3. Re-parse file to parsed_files (if requested)
            if reparse:
                logger.info(f"[REPROCESS] Re-parsing file...")

                records_count = 0
                batch = []
                batch_size = 2000

                async for record in self.parser.parse_file(Path(temp_path)):
                    # Add raw_file_id to record
                    record['raw_file_id'] = raw_file_id
                    batch.append(record)
                    records_count += 1

                    if len(batch) >= batch_size:
                        if not dry_run:
                            await bulk_store_to_opensearch(batch, batch_size=batch_size, raw_file_id=raw_file_id)
                        logger.info(f"[REPROCESS] Reparsed batch: {len(batch)} records (total: {records_count})")
                        batch = []

                # Final batch
                if batch and not dry_run:
                    await bulk_store_to_opensearch(batch, batch_size=batch_size, raw_file_id=raw_file_id)

                results['reparsed_records'] = records_count
                logger.info(f"[REPROCESS] ✅ Reparsed {records_count} records")

            # 4. Re-extract entities (if requested)
            if re_extract_entities:
                logger.info(f"[REPROCESS] Re-extracting entities...")

                entities = await self.entity_extractor.extract_from_parsed_files(
                    raw_file_id=raw_file_id,
                    batch_size=1000
                )

                if entities:
                    if not dry_run:
                        # Upsert to entities index
                        count = await self.entity_extractor.upsert_entities(entities, batch_size=500)
                        results['extracted_entities'] = count

                        # Track sources
                        tracked = await self.source_tracker.track_entities(
                            raw_file_id=raw_file_id,
                            entities=entities,
                            batch_size=1000
                        )
                        results['tracked_sources'] = tracked
                    else:
                        results['extracted_entities'] = len(entities)
                        results['tracked_sources'] = len(entities)

                    logger.info(f"[REPROCESS] ✅ Extracted {len(entities)} entities")

            # 5. Update file status (if not dry_run)
            if not dry_run:
                await self.postgres.update_raw_file_reprocessed(raw_file_id)

            # Cleanup
            Path(temp_path).unlink(missing_ok=True)

            logger.info(f"[REPROCESS] ========== REPROCESSING COMPLETE ==========")
            return results

        except Exception as e:
            logger.error(f"[REPROCESS] ❌ Error reprocessing file: {e}", exc_info=True)
            raise

    async def reprocess_batch(
        self,
        raw_file_ids: List[str],
        reparse: bool = True,
        re_extract_entities: bool = True,
        dry_run: bool = False,
        max_concurrent: int = 3
    ) -> List[Dict[str, Any]]:
        """
        Reprocess multiple files in parallel

        Args:
            raw_file_ids: List of file UUIDs
            reparse: Re-parse files
            re_extract_entities: Re-extract entities
            dry_run: Test mode
            max_concurrent: Max concurrent reprocessing tasks

        Returns:
            List of results for each file
        """
        logger.info(f"[REPROCESS_BATCH] Starting batch reprocess: {len(raw_file_ids)} files")
        logger.info(f"[REPROCESS_BATCH] Max concurrent: {max_concurrent}")

        results = []
        semaphore = asyncio.Semaphore(max_concurrent)

        async def reprocess_with_semaphore(file_id: str):
            async with semaphore:
                try:
                    result = await self.reprocess_file(
                        raw_file_id=file_id,
                        reparse=reparse,
                        re_extract_entities=re_extract_entities,
                        dry_run=dry_run
                    )
                    result['status'] = 'success'
                    return result
                except Exception as e:
                    logger.error(f"[REPROCESS_BATCH] Failed to reprocess {file_id}: {e}")
                    return {
                        'raw_file_id': file_id,
                        'status': 'failed',
                        'error': str(e)
                    }

        # Process all files in parallel (with semaphore limit)
        tasks = [reprocess_with_semaphore(file_id) for file_id in raw_file_ids]
        results = await asyncio.gather(*tasks)

        # Summary
        success_count = sum(1 for r in results if r.get('status') == 'success')
        failed_count = len(results) - success_count

        logger.info(f"[REPROCESS_BATCH] ========== BATCH COMPLETE ==========")
        logger.info(f"[REPROCESS_BATCH] Total: {len(results)}")
        logger.info(f"[REPROCESS_BATCH] Success: {success_count}")
        logger.info(f"[REPROCESS_BATCH] Failed: {failed_count}")

        return results

    async def get_reprocessable_files(
        self,
        status_filter: Optional[str] = None,
        date_from: Optional[datetime] = None,
        date_to: Optional[datetime] = None,
        limit: int = 100,
        offset: int = 0
    ) -> List[Dict[str, Any]]:
        """
        Get list of files available for reprocessing

        Args:
            status_filter: Filter by status (e.g., 'extracted', 'failed')
            date_from: Filter by upload date (from)
            date_to: Filter by upload date (to)
            limit: Max results
            offset: Offset for pagination

        Returns:
            List of file metadata
        """
        files = await self.postgres.get_raw_files(
            status=status_filter,
            date_from=date_from,
            date_to=date_to,
            limit=limit,
            offset=offset
        )

        logger.info(f"[REPROCESS] Found {len(files)} files for reprocessing")
        return files

    async def close(self):
        """Close connections"""
        await self.s3.close()
        await self.entity_extractor.close()
        await self.source_tracker.close()


async def test_reprocessing_service():
    """Test reprocessing service"""
    service = ReprocessingService()

    try:
        # Test: Get reprocessable files
        files = await service.get_reprocessable_files(status_filter='extracted', limit=5)
        print(f"✅ Found {len(files)} files available for reprocessing")

        if files:
            # Test: Dry-run reprocess first file
            first_file = files[0]
            print(f"\nTesting dry-run reprocess for: {first_file['file_name']}")

            result = await service.reprocess_file(
                raw_file_id=str(first_file['id']),
                reparse=True,
                re_extract_entities=True,
                dry_run=True
            )

            print(f"✅ Dry-run result:")
            print(f"   Reparsed: {result['reparsed_records']} records")
            print(f"   Entities: {result['extracted_entities']}")

    finally:
        await service.close()


if __name__ == "__main__":
    asyncio.run(test_reprocessing_service())
