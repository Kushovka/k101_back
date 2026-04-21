"""
Source Tracking Service for Phase 2 Mini-ELT

This service tracks the relationship between entities and their source files
in PostgreSQL 'source_tracking' table.
"""

import asyncio
import logging
from typing import List, Dict, Any, Optional
from uuid import UUID
import asyncpg
import os
import json
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

DB_URL = os.getenv("DB_URL")


class SourceTracker:
    """Track entity sources in PostgreSQL"""

    def __init__(self):
        self.pool: Optional[asyncpg.Pool] = None

    async def connect(self):
        """Create connection pool"""
        if not self.pool:
            self.pool = await asyncpg.create_pool(DB_URL, min_size=1, max_size=5)
            logger.info("[SOURCE] Connected to PostgreSQL")

    async def close(self):
        """Close connection pool"""
        if self.pool:
            await self.pool.close()
            logger.info("[SOURCE] Closed PostgreSQL connection")

    async def track_entities(
        self,
        raw_file_id: str,
        entities: List[Dict[str, Any]],
        batch_size: int = 1000,
    ) -> int:
        """
        Track entities in PostgreSQL source_tracking table

        Args:
            raw_file_id: UUID of the raw file
            entities: List of entity dictionaries
            batch_size: Batch size for inserts

        Returns:
            Number of tracking records inserted
        """
        if not entities:
            logger.info("[SOURCE] No entities to track")
            return 0

        await self.connect()

        logger.info(
            f"[SOURCE] Tracking {len(entities)} entities for raw_file_id={raw_file_id}"
        )

        inserted = 0

        try:
            # Process in batches
            for i in range(0, len(entities), batch_size):
                batch = entities[i : i + batch_size]

                # Prepare batch insert data
                records = []
                for entity in batch:
                    entity_id = entity["entity_id"]
                    entity_type = entity.get("entity_type", "person")

                    # Extract fields that were found in this entity
                    extracted_fields = {}
                    for field in [
                        "first_name",
                        "last_name",
                        "middle_name",
                        "email",
                        "phone",
                        "age",
                        "gender",
                    ]:
                        if entity.get(field):
                            extracted_fields[field] = entity[field]

                    # Get row number from source_files (if available)
                    row_number = None
                    if entity.get("source_files"):
                        for source in entity["source_files"]:
                            if source["raw_file_id"] == raw_file_id:
                                row_number = source.get("row_number")
                                break

                    # Convert raw_file_id to UUID if it's a string
                    file_uuid = UUID(raw_file_id) if isinstance(raw_file_id, str) else raw_file_id

                    records.append(
                        (
                            entity_id,
                            entity_type,
                            file_uuid,
                            row_number,
                            json.dumps(extracted_fields),  # Serialize dict to JSON string
                        )
                    )


                # Batch insert with ON CONFLICT DO NOTHING (avoid duplicates)
                async with self.pool.acquire() as conn:
                    await conn.executemany(
                        """
                        INSERT INTO source_tracking
                            (entity_id, entity_type, raw_file_id, row_number, extracted_fields)
                        VALUES ($1, $2, $3, $4, $5)
                        ON CONFLICT (entity_id, raw_file_id) DO NOTHING
                        """,
                        records,
                    )

                inserted += len(batch)
                logger.info(
                    f"[SOURCE] Batch tracked: {len(batch)} entities (total: {inserted})"
                )

            logger.info(f"[SOURCE] ✅ Tracked {inserted} entities successfully")
            return inserted

        except Exception as e:
            logger.error(f"[SOURCE] Error tracking entities: {e}")
            raise

    async def get_entity_sources(
        self, entity_id: str
    ) -> List[Dict[str, Any]]:
        """
        Get all source files for a specific entity

        Args:
            entity_id: Entity ID (SHA1 hash)

        Returns:
            List of source dictionaries with file metadata
        """
        await self.connect()

        try:
            async with self.pool.acquire() as conn:
                rows = await conn.fetch(
                    """
                    SELECT
                        st.entity_id,
                        st.entity_type,
                        st.raw_file_id,
                        st.row_number,
                        st.extracted_fields,
                        st.extracted_at,
                        rf.file_name,
                        rf.file_size,
                        rf.file_type,
                        rf.upload_date,
                        rf.s3_bucket,
                        rf.s3_key,
                        rf.uploaded_by_user_id
                    FROM source_tracking st
                    JOIN raw_files rf ON st.raw_file_id = rf.id
                    WHERE st.entity_id = $1
                    ORDER BY rf.upload_date DESC
                    """,
                    entity_id,
                )

                sources = []
                for row in rows:
                    sources.append(
                        {
                            "entity_id": row["entity_id"],
                            "entity_type": row["entity_type"],
                            "raw_file_id": str(row["raw_file_id"]),
                            "row_number": row["row_number"],
                            "extracted_fields": row["extracted_fields"],
                            "tracked_at": row["extracted_at"].isoformat(),
                            "file_name": row["file_name"],
                            "file_size": row["file_size"],
                            "file_type": row["file_type"],
                            "upload_date": row["upload_date"].isoformat(),
                            "s3_bucket": row["s3_bucket"],
                            "s3_key": row["s3_key"],
                            "uploaded_by_user_id": (
                                str(row["uploaded_by_user_id"])
                                if row["uploaded_by_user_id"]
                                else None
                            ),
                        }
                    )

                logger.info(
                    f"[SOURCE] Found {len(sources)} sources for entity_id={entity_id}"
                )
                return sources

        except Exception as e:
            logger.error(f"[SOURCE] Error getting entity sources: {e}")
            raise

    async def get_file_entities(
        self, raw_file_id: str, limit: int = 100, offset: int = 0
    ) -> List[Dict[str, Any]]:
        """
        Get all entities extracted from a specific file

        Args:
            raw_file_id: Raw file UUID
            limit: Max number of entities to return
            offset: Offset for pagination

        Returns:
            List of entity tracking records
        """
        await self.connect()

        try:
            async with self.pool.acquire() as conn:
                # Convert raw_file_id to UUID if it's a string
                file_uuid = UUID(raw_file_id) if isinstance(raw_file_id, str) else raw_file_id

                rows = await conn.fetch(
                    """
                    SELECT
                        entity_id,
                        entity_type,
                        raw_file_id,
                        row_number,
                        extracted_fields,
                        extracted_at
                    FROM source_tracking
                    WHERE raw_file_id = $1
                    ORDER BY row_number
                    LIMIT $2 OFFSET $3
                    """,
                    file_uuid,
                    limit,
                    offset,
                )

                entities = []
                for row in rows:
                    entities.append(
                        {
                            "entity_id": row["entity_id"],
                            "entity_type": row["entity_type"],
                            "raw_file_id": str(row["raw_file_id"]),
                            "row_number": row["row_number"],
                            "extracted_fields": row["extracted_fields"],
                            "tracked_at": row["extracted_at"].isoformat(),
                        }
                    )

                logger.info(
                    f"[SOURCE] Found {len(entities)} entities for raw_file_id={raw_file_id}"
                )
                return entities

        except Exception as e:
            logger.error(f"[SOURCE] Error getting file entities: {e}")
            raise

    async def get_tracking_stats(self) -> Dict[str, Any]:
        """
        Get statistics about source tracking

        Returns:
            Dictionary with stats
        """
        await self.connect()

        try:
            async with self.pool.acquire() as conn:
                # Total tracking records
                total_records = await conn.fetchval(
                    "SELECT COUNT(*) FROM source_tracking"
                )

                # Unique entities
                unique_entities = await conn.fetchval(
                    "SELECT COUNT(DISTINCT entity_id) FROM source_tracking"
                )

                # Unique files
                unique_files = await conn.fetchval(
                    "SELECT COUNT(DISTINCT raw_file_id) FROM source_tracking"
                )

                # Average sources per entity
                avg_sources = await conn.fetchval(
                    """
                    SELECT AVG(source_count)::float
                    FROM (
                        SELECT entity_id, COUNT(*) as source_count
                        FROM source_tracking
                        GROUP BY entity_id
                    ) subquery
                    """
                )

                # Entity type distribution
                type_dist = await conn.fetch(
                    """
                    SELECT entity_type, COUNT(*) as count
                    FROM source_tracking
                    GROUP BY entity_type
                    ORDER BY count DESC
                    """
                )

                stats = {
                    "total_tracking_records": total_records,
                    "unique_entities": unique_entities,
                    "unique_files": unique_files,
                    "avg_sources_per_entity": round(avg_sources or 0, 2),
                    "entity_type_distribution": {
                        row["entity_type"]: row["count"] for row in type_dist
                    },
                }

                logger.info(f"[SOURCE] Stats: {stats}")
                return stats

        except Exception as e:
            logger.error(f"[SOURCE] Error getting stats: {e}")
            raise

    async def get_merged_entities(
        self, limit: int = 100, offset: int = 0
    ) -> Dict[str, Any]:
        """
        Get entities that were merged from multiple sources (for reporting)
        Returns entities with 2+ source files

        Args:
            limit: Max number of merged entities to return
            offset: Offset for pagination

        Returns:
            Dictionary with merged entities and their sources
        """
        await self.connect()

        try:
            async with self.pool.acquire() as conn:
                # Get entities with multiple sources
                rows = await conn.fetch(
                    """
                    WITH merged_entities AS (
                        SELECT
                            entity_id,
                            entity_type,
                            COUNT(DISTINCT raw_file_id) as source_count,
                            MIN(extracted_at) as first_seen,
                            MAX(extracted_at) as last_merged
                        FROM source_tracking
                        GROUP BY entity_id, entity_type
                        HAVING COUNT(DISTINCT raw_file_id) >= 2
                        ORDER BY last_merged DESC
                        LIMIT $1 OFFSET $2
                    )
                    SELECT
                        me.entity_id,
                        me.entity_type,
                        me.source_count,
                        me.first_seen,
                        me.last_merged,
                        json_agg(
                            json_build_object(
                                'raw_file_id', st.raw_file_id::text,
                                'file_name', rf.file_name,
                                'row_number', st.row_number,
                                'extracted_fields', st.extracted_fields,
                                'tracked_at', st.extracted_at
                            ) ORDER BY st.extracted_at
                        ) as sources
                    FROM merged_entities me
                    JOIN source_tracking st ON me.entity_id = st.entity_id
                    JOIN raw_files rf ON st.raw_file_id = rf.id
                    GROUP BY me.entity_id, me.entity_type, me.source_count, me.first_seen, me.last_merged
                    """,
                    limit,
                    offset,
                )

                # Get total count of merged entities
                total_merged = await conn.fetchval(
                    """
                    SELECT COUNT(DISTINCT entity_id)
                    FROM source_tracking
                    GROUP BY entity_id
                    HAVING COUNT(DISTINCT raw_file_id) >= 2
                    """
                )

                merged_entities = []
                for row in rows:
                    merged_entities.append(
                        {
                            "entity_id": row["entity_id"],
                            "entity_type": row["entity_type"],
                            "source_count": row["source_count"],
                            "first_seen": row["first_seen"].isoformat(),
                            "last_merged": row["last_merged"].isoformat(),
                            "sources": row["sources"],
                        }
                    )

                logger.info(
                    f"[SOURCE] Found {len(merged_entities)} merged entities (total: {total_merged or 0})"
                )

                return {
                    "total": total_merged or 0,
                    "count": len(merged_entities),
                    "limit": limit,
                    "offset": offset,
                    "merged_entities": merged_entities,
                }

        except Exception as e:
            logger.error(f"[SOURCE] Error getting merged entities: {e}")
            raise


async def test_source_tracker():
    """Test SourceTracker"""
    tracker = SourceTracker()

    try:
        # Test tracking
        test_entities = [
            {
                "entity_id": "test_entity_1",
                "entity_type": "person",
                "first_name": "Иван",
                "last_name": "Иванов",
                "email": "ivan@mail.ru",
                "source_files": [
                    {
                        "raw_file_id": "550e8400-e29b-41d4-a716-446655440000",
                        "row_number": 1,
                    }
                ],
            },
            {
                "entity_id": "test_entity_2",
                "entity_type": "person",
                "first_name": "Петр",
                "last_name": "Петров",
                "phone": "+79001234567",
                "source_files": [
                    {
                        "raw_file_id": "550e8400-e29b-41d4-a716-446655440000",
                        "row_number": 2,
                    }
                ],
            },
        ]

        count = await tracker.track_entities(
            raw_file_id="550e8400-e29b-41d4-a716-446655440000",
            entities=test_entities,
        )
        logger.info(f"Tracked {count} entities")

        sources = await tracker.get_entity_sources("test_entity_1")
        logger.info(f"Found {len(sources)} sources for test_entity_1")

        entities = await tracker.get_file_entities(
            "550e8400-e29b-41d4-a716-446655440000"
        )
        logger.info(f"Found {len(entities)} entities in file")

        stats = await tracker.get_tracking_stats()
        logger.info(f"Stats: {stats}")

    finally:
        await tracker.close()


if __name__ == "__main__":
    # Run test
    asyncio.run(test_source_tracker())
