"""
Field mapping service for managing field aliases (алиасы реквизитов).
"""
import logging
from typing import Optional, Dict, Any, List, Tuple
from uuid import UUID
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


class FieldMappingService:
    """Service for managing field mappings (aliases for field names)"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def create_mapping(
        self,
        original_field_name: str,
        display_name: str,
        raw_file_id: Optional[UUID] = None,
        field_type: Optional[str] = None,
        description: Optional[str] = None,
        is_global: bool = False,
        created_by_user_id: Optional[int] = None
    ) -> Optional[Dict[str, Any]]:
        """
        Create a new field mapping.

        Args:
            original_field_name: Original field name from file
            display_name: Human-readable display name
            raw_file_id: File ID (None for global mapping)
            field_type: Field type (string, number, date, phone, email, etc.)
            description: Optional description
            is_global: Is this a global mapping
            created_by_user_id: User who created this mapping

        Returns:
            Created mapping dict or None if failed
        """
        query = """
            INSERT INTO field_mappings (
                raw_file_id, original_field_name, display_name,
                field_type, description, is_global, created_by_user_id
            )
            VALUES (:raw_file_id, :original_field_name, :display_name,
                    :field_type, :description, :is_global, :created_by_user_id)
            RETURNING *
        """

        try:
            result = await self.db.execute(
                text(query),
                {
                    "raw_file_id": str(raw_file_id) if raw_file_id else None,
                    "original_field_name": original_field_name,
                    "display_name": display_name,
                    "field_type": field_type,
                    "description": description,
                    "is_global": is_global,
                    "created_by_user_id": created_by_user_id
                }
            )

            await self.db.commit()

            row = result.fetchone()
            if row:
                mapping = dict(row._mapping)
                logger.info(f"Created field mapping: {original_field_name} -> {display_name}")
                return mapping

            return None

        except Exception as e:
            await self.db.rollback()
            logger.error(f"Error creating field mapping: {e}")
            raise

    async def get_mappings_list(
        self,
        raw_file_id: Optional[UUID] = None,
        is_global: Optional[bool] = None,
        include_file_info: bool = True
    ) -> List[Dict[str, Any]]:
        """
        Get list of field mappings with optional filters.

        Args:
            raw_file_id: Filter by file ID
            is_global: Filter by global flag
            include_file_info: Include file information (uses JOIN)

        Returns:
            List of field mappings
        """
        # Build WHERE conditions
        where_conditions = []
        params = {}

        if raw_file_id is not None:
            where_conditions.append("fm.raw_file_id = :raw_file_id")
            params["raw_file_id"] = str(raw_file_id)

        if is_global is not None:
            where_conditions.append("fm.is_global = :is_global")
            params["is_global"] = is_global

        where_clause = "WHERE " + " AND ".join(where_conditions) if where_conditions else ""

        # Choose query based on include_file_info
        if include_file_info:
            query = f"""
                SELECT * FROM field_mappings_with_files fm
                {where_clause}
                ORDER BY is_global DESC, file_name, original_field_name
            """
        else:
            query = f"""
                SELECT * FROM field_mappings fm
                {where_clause}
                ORDER BY is_global DESC, original_field_name
            """

        result = await self.db.execute(text(query), params)
        mappings = [dict(row._mapping) for row in result.fetchall()]

        logger.info(f"Retrieved {len(mappings)} field mappings")
        return mappings

    async def get_mapping_by_id(self, mapping_id: int) -> Optional[Dict[str, Any]]:
        """
        Get field mapping by ID.

        Args:
            mapping_id: Mapping ID

        Returns:
            Mapping dict or None if not found
        """
        query = """
            SELECT * FROM field_mappings_with_files
            WHERE id = :mapping_id
        """

        result = await self.db.execute(text(query), {"mapping_id": mapping_id})
        row = result.fetchone()

        if not row:
            logger.warning(f"Field mapping not found: {mapping_id}")
            return None

        return dict(row._mapping)

    async def get_mapping_for_field(
        self,
        original_field_name: str,
        raw_file_id: Optional[UUID] = None
    ) -> Optional[Dict[str, Any]]:
        """
        Get mapping for a specific field.

        Priority: file-specific mapping > global mapping

        Args:
            original_field_name: Original field name
            raw_file_id: File ID (if looking for file-specific mapping)

        Returns:
            Mapping dict or None
        """
        # First try file-specific mapping if file_id provided
        if raw_file_id:
            query = """
                SELECT * FROM field_mappings
                WHERE original_field_name = :field_name
                AND raw_file_id = :file_id
                LIMIT 1
            """

            result = await self.db.execute(
                text(query),
                {
                    "field_name": original_field_name,
                    "file_id": str(raw_file_id)
                }
            )

            row = result.fetchone()
            if row:
                return dict(row._mapping)

        # Fallback to global mapping
        query = """
            SELECT * FROM field_mappings
            WHERE original_field_name = :field_name
            AND is_global = TRUE
            AND raw_file_id IS NULL
            LIMIT 1
        """

        result = await self.db.execute(
            text(query),
            {"field_name": original_field_name}
        )

        row = result.fetchone()
        if row:
            return dict(row._mapping)

        return None

    async def update_mapping(
        self,
        mapping_id: int,
        display_name: Optional[str] = None,
        field_type: Optional[str] = None,
        description: Optional[str] = None
    ) -> bool:
        """
        Update field mapping.

        Args:
            mapping_id: Mapping ID
            display_name: New display name
            field_type: New field type
            description: New description

        Returns:
            True if updated, False if not found
        """
        # Build SET clause dynamically
        set_parts = []
        params = {"mapping_id": mapping_id}

        if display_name is not None:
            set_parts.append("display_name = :display_name")
            params["display_name"] = display_name

        if field_type is not None:
            set_parts.append("field_type = :field_type")
            params["field_type"] = field_type

        if description is not None:
            set_parts.append("description = :description")
            params["description"] = description

        if not set_parts:
            return True  # Nothing to update

        set_clause = ", ".join(set_parts)

        query = f"""
            UPDATE field_mappings
            SET {set_clause}, updated_at = NOW()
            WHERE id = :mapping_id
        """

        result = await self.db.execute(text(query), params)
        await self.db.commit()

        if result.rowcount == 0:
            logger.warning(f"Field mapping not found for update: {mapping_id}")
            return False

        logger.info(f"Updated field mapping: {mapping_id}")
        return True

    async def delete_mapping(self, mapping_id: int) -> bool:
        """
        Delete field mapping.

        Args:
            mapping_id: Mapping ID

        Returns:
            True if deleted, False if not found
        """
        query = """
            DELETE FROM field_mappings
            WHERE id = :mapping_id
        """

        result = await self.db.execute(text(query), {"mapping_id": mapping_id})
        await self.db.commit()

        if result.rowcount == 0:
            logger.warning(f"Field mapping not found for deletion: {mapping_id}")
            return False

        logger.info(f"Deleted field mapping: {mapping_id}")
        return True

    async def bulk_create_mappings(
        self,
        mappings: List[Dict[str, Any]],
        created_by_user_id: Optional[int] = None
    ) -> Tuple[int, int, List[Dict[str, Any]]]:
        """
        Create multiple field mappings at once.

        Args:
            mappings: List of mapping dicts
            created_by_user_id: User who created these mappings

        Returns:
            Tuple of (created_count, skipped_count, created_mappings)
        """
        created_count = 0
        skipped_count = 0
        created_mappings = []

        for mapping_data in mappings:
            try:
                mapping = await self.create_mapping(
                    original_field_name=mapping_data["original_field_name"],
                    display_name=mapping_data["display_name"],
                    raw_file_id=mapping_data.get("raw_file_id"),
                    field_type=mapping_data.get("field_type"),
                    description=mapping_data.get("description"),
                    is_global=mapping_data.get("is_global", False),
                    created_by_user_id=created_by_user_id
                )

                if mapping:
                    created_count += 1
                    created_mappings.append(mapping)
                else:
                    skipped_count += 1

            except Exception as e:
                logger.warning(f"Skipped mapping {mapping_data.get('original_field_name')}: {e}")
                skipped_count += 1
                continue

        logger.info(f"Bulk create: {created_count} created, {skipped_count} skipped")
        return created_count, skipped_count, created_mappings

    async def bulk_upsert_settings(
        self,
        raw_file_id: UUID,
        settings: List[Dict[str, Any]],
        created_by_user_id: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        """
        Bulk upsert field settings для файла.

        Каждый элемент settings:
            original_field_name  — ключ поля
            display_name         — алиас
            is_additional        — из additional_data?
            target_field         — куда продвигаем (None = только переименование)
            reindex_status       — начальный статус ('pending' или 'not_needed')

        Returns:
            List of upserted mapping dicts
        """
        if not settings:
            return []

        results = []
        for s in settings:
            query = """
                INSERT INTO field_mappings (
                    raw_file_id, original_field_name, display_name,
                    is_additional, target_field, reindex_status,
                    is_global, created_by_user_id
                )
                VALUES (
                    :raw_file_id, :original_field_name, :display_name,
                    :is_additional, :target_field, :reindex_status,
                    FALSE, :created_by_user_id
                )
                ON CONFLICT (raw_file_id, original_field_name)
                DO UPDATE SET
                    display_name    = EXCLUDED.display_name,
                    is_additional   = EXCLUDED.is_additional,
                    target_field    = EXCLUDED.target_field,
                    reindex_status  = EXCLUDED.reindex_status,
                    updated_at      = NOW()
                RETURNING *
            """
            try:
                result = await self.db.execute(
                    text(query),
                    {
                        "raw_file_id": str(raw_file_id),
                        "original_field_name": s["original_field_name"],
                        "display_name": s.get("display_name", s["original_field_name"]),
                        "is_additional": s.get("is_additional", False),
                        "target_field": s.get("target_field"),
                        "reindex_status": s.get("reindex_status", "pending"),
                        "created_by_user_id": created_by_user_id,
                    }
                )
                row = result.fetchone()
                if row:
                    results.append(dict(row._mapping))
            except Exception as e:
                logger.error(f"Error upserting field setting {s.get('original_field_name')}: {e}")
                raise

        await self.db.commit()
        logger.info(f"Bulk upserted {len(results)} field settings for file {raw_file_id}")
        return results

    async def delete_stale_mappings_for_file(
        self,
        raw_file_id: UUID,
        keep_fields: List[str]
    ) -> int:
        """
        Удаляет file-specific маппинги для файла, которых нет в keep_fields.
        Если keep_fields пуст — удаляет все file-specific маппинги файла.

        Returns:
            Количество удалённых записей
        """
        if not keep_fields:
            result = await self.db.execute(
                text("DELETE FROM field_mappings WHERE raw_file_id = :file_id"),
                {"file_id": str(raw_file_id)}
            )
        else:
            from sqlalchemy import bindparam
            stmt = text("""
                DELETE FROM field_mappings
                WHERE raw_file_id = :file_id
                AND original_field_name NOT IN :names
            """).bindparams(bindparam("names", expanding=True))
            result = await self.db.execute(
                stmt,
                {"file_id": str(raw_file_id), "names": keep_fields}
            )
        await self.db.commit()
        deleted = result.rowcount
        logger.info(f"Deleted {deleted} stale field mappings for file {raw_file_id}")
        return deleted

    async def bulk_delete_mappings_for_file(
        self,
        raw_file_id: UUID,
        field_names: List[str]
    ) -> int:
        """
        Удаляет file-specific маппинги для списка полей файла.

        Returns:
            Количество удалённых записей
        """
        if not field_names:
            return 0

        from sqlalchemy import bindparam
        stmt = text("""
            DELETE FROM field_mappings
            WHERE raw_file_id = :file_id
            AND original_field_name IN :names
        """).bindparams(bindparam("names", expanding=True))
        result = await self.db.execute(
            stmt,
            {"file_id": str(raw_file_id), "names": field_names}
        )
        await self.db.commit()
        deleted = result.rowcount
        logger.info(f"Bulk deleted {deleted} field mappings for file {raw_file_id}")
        return deleted

    async def delete_mapping_for_file_field(
        self,
        raw_file_id: UUID,
        original_field_name: str
    ) -> bool:
        """
        Удаляет file-specific маппинг для конкретного поля файла.

        Returns:
            True если удалено, False если не найдено
        """
        result = await self.db.execute(
            text("""
                DELETE FROM field_mappings
                WHERE raw_file_id = :file_id AND original_field_name = :field_name
            """),
            {"file_id": str(raw_file_id), "field_name": original_field_name}
        )
        await self.db.commit()
        deleted = result.rowcount > 0
        if deleted:
            logger.info(f"Deleted field mapping '{original_field_name}' for file {raw_file_id}")
        else:
            logger.warning(f"Field mapping '{original_field_name}' not found for file {raw_file_id}")
        return deleted

    async def get_additional_data_keys(self, raw_file_id: UUID, sample_size: int = 5) -> List[str]:
        """
        Получить список ключей из additional_data путём выборки документов из OpenSearch.
        Используется при GET /field-settings для показа available полей.
        """
        from services.opensearch_client import get_file_records
        try:
            result = await get_file_records(file_id=str(raw_file_id), limit=sample_size, offset=0)
            keys: set = set()
            for record in result.get("records", []):
                ad = record.get("additional_data") or {}
                keys.update(ad.keys())
            return sorted(keys)
        except Exception as e:
            logger.error(f"Error fetching additional_data keys for file {raw_file_id}: {e}")
            return []

    # Поля OS-документов, которые не являются пользовательскими данными
    _OS_SYSTEM_FIELDS: frozenset = frozenset({
        "raw_file_id", "dataset_id", "linking_id", "linking_ids",
        "merge_source_files", "merge_confidence", "additional_data",
    })

    async def get_actual_file_fields(
        self, raw_file_id: UUID, sample_size: int = 10
    ) -> List[Dict[str, Any]]:
        """
        Получить реальные поля файла из выборки OS-документов.

        Возвращает список {name, is_additional} — все поля которые
        фактически присутствуют в документах файла (непустые значения).
        Системные поля (raw_file_id, dataset_id и т.д.) исключаются.
        """
        from services.opensearch_client import get_file_records
        try:
            result = await get_file_records(file_id=str(raw_file_id), limit=sample_size, offset=0)
            standard: set = set()
            additional: set = set()

            for record in result.get("records", []):
                for key, value in record.items():
                    if key in self._OS_SYSTEM_FIELDS:
                        continue
                    if value is None or value == "" or value == [] or value == {}:
                        continue
                    standard.add(key)

                ad = record.get("additional_data") or {}
                if isinstance(ad, dict):
                    additional.update(ad.keys())

            fields = []
            for name in sorted(standard):
                fields.append({"name": name, "is_additional": False})
            for name in sorted(additional):
                fields.append({"name": name, "is_additional": True})

            return fields
        except Exception as e:
            logger.error(f"Error fetching actual file fields for {raw_file_id}: {e}")
            return []

    async def get_allowed_target_fields(self) -> List[Dict[str, Any]]:
        """
        Получить настраиваемый список допустимых значений для target_field.
        Используется как источник для дропдауна на фронте.
        """
        result = await self.db.execute(
            text(
                "SELECT id, name, label, sort_order "
                "FROM allowed_target_fields "
                "WHERE is_active = TRUE "
                "ORDER BY sort_order, label"
            )
        )
        return [dict(row._mapping) for row in result.fetchall()]

    async def get_mappings_for_file(self, raw_file_id: UUID) -> List[Dict[str, Any]]:
        """
        Get all mappings for a specific file (file-specific + global).

        Priority: file-specific mappings override global mappings with same original_field_name.

        Args:
            raw_file_id: File ID

        Returns:
            List of mappings (file-specific + global, deduplicated by original_field_name)
        """
        query = """
            WITH file_mappings AS (
                -- File-specific mappings
                SELECT *
                FROM field_mappings
                WHERE raw_file_id = :file_id
            ),
            global_mappings AS (
                -- Global mappings
                SELECT *
                FROM field_mappings
                WHERE is_global = TRUE AND raw_file_id IS NULL
            ),
            all_mappings AS (
                -- Combine: file-specific first, then global
                SELECT *, 1 as priority FROM file_mappings
                UNION ALL
                SELECT *, 2 as priority FROM global_mappings
            )
            -- Deduplicate: keep only first occurrence (file-specific has priority)
            SELECT DISTINCT ON (original_field_name)
                id, raw_file_id, original_field_name, display_name,
                field_type, description, is_global, created_by_user_id,
                created_at, updated_at,
                target_field, is_additional, reindex_status, reindex_task_id
            FROM all_mappings
            ORDER BY original_field_name, priority
        """

        result = await self.db.execute(text(query), {"file_id": str(raw_file_id)})
        mappings = [dict(row._mapping) for row in result.fetchall()]

        logger.info(f"Retrieved {len(mappings)} mappings for file {raw_file_id}")
        return mappings
