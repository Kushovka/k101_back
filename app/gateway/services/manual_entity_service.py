"""
Manual Entity Service for Gateway API

Allows manual creation of entities in the 'entities' index with proper:
- Entity ID generation (same logic as EntityExtractor)
- Data normalization
- Merging with existing entities
- Source tracking
"""

import logging
import hashlib
import httpx
from datetime import datetime
from typing import Dict, Any, Optional
from opensearchpy import AsyncOpenSearch

logger = logging.getLogger(__name__)


class ManualEntityService:
    """Service for manually creating entities"""

    def __init__(self, opensearch_client: AsyncOpenSearch, parser_url: str):
        self.client = opensearch_client
        self.parser_url = parser_url
        self.entities_index = "entities"

    def _normalize_phone(self, phone: str) -> Optional[str]:
        """
        Normalize phone to E.164 format (+7XXXXXXXXXX)
        Same logic as ValueNormalizer in parser
        """
        if not phone:
            return None

        import re
        # Remove everything except digits and +
        digits = re.sub(r'[^\d+]', '', phone)

        # Remove + at start for processing
        if digits.startswith('+'):
            digits = digits[1:]

        # Replace 8 with 7 if 11 digits
        if digits.startswith('8') and len(digits) == 11:
            digits = '7' + digits[1:]

        # Russian number: starts with 7 and has 11 digits
        if digits.startswith('7') and len(digits) == 11:
            return '+' + digits

        # 10 digits - add +7
        if len(digits) == 10:
            return '+7' + digits

        # International number
        if len(digits) >= 10:
            return '+' + digits

        logger.warning(f"[MANUAL_ENTITY] Failed to normalize phone: {phone}")
        return None

    def _generate_entity_id(self, data: Dict[str, Any]) -> str:
        """
        Generate deterministic entity_id using SHA1
        Same priority as EntityExtractor:
        1. Phone (best identifier)
        2. Email (good identifier)
        3. Full name (may not be unique)
        """
        email = data.get("email")
        phone = data.get("phone")
        first_name = (data.get("first_name") or "").strip().lower()
        last_name = (data.get("last_name") or "").strip().lower()
        middle_name = (data.get("middle_name") or "").strip().lower()

        if phone:
            normalized_phone = self._normalize_phone(phone)
            if normalized_phone:
                entity_id = hashlib.sha1(f"phone:{normalized_phone}".encode()).hexdigest()
                logger.info(f"[MANUAL_ENTITY] Generated ID from phone: {entity_id[:12]}...")
                return entity_id
            raise ValueError(f"Cannot normalize phone: {phone}")

        elif email:
            normalized_email = email.strip().lower()
            entity_id = hashlib.sha1(f"email:{normalized_email}".encode()).hexdigest()
            logger.info(f"[MANUAL_ENTITY] Generated ID from email: {entity_id[:12]}...")
            return entity_id

        elif last_name and first_name:
            full_name = f"{last_name}_{first_name}_{middle_name}".replace(" ", "_")
            entity_id = hashlib.sha1(f"name:{full_name}".encode()).hexdigest()
            logger.warning(
                f"[MANUAL_ENTITY] Generated ID from name (may not be unique): {entity_id[:12]}..."
            )
            return entity_id

        else:
            raise ValueError("Cannot generate entity_id: no email, phone, or name")

    def _prepare_entity_data(
        self,
        data: Dict[str, Any],
        entity_id: str,
        source_description: str
    ) -> Dict[str, Any]:
        """
        Prepare entity data for upsert
        """
        current_time = datetime.utcnow()

        # Normalize phone if provided
        phone = data.get("phone")
        if phone:
            normalized_phone = self._normalize_phone(phone)
            if normalized_phone:
                data["phone"] = normalized_phone

        # Normalize email if provided
        email = data.get("email")
        if email:
            data["email"] = email.strip().lower()

        entity = {
            "entity_id": entity_id,
            "entity_type": "person",
            "first_name": data.get("first_name"),
            "last_name": data.get("last_name"),
            "middle_name": data.get("middle_name"),
            "email": data.get("email"),
            "phone": data.get("phone"),
            "age": data.get("age"),
            "gender": data.get("gender"),
            "additional_data": data.get("additional_data", {}),
            "source_files": [
                {
                    "raw_file_id": "manual",
                    "file_name": source_description,
                    "file_description": None,  # Manual entities don't have file_description
                    "display_name": source_description,
                    "upload_date": current_time,
                    "row_number": 0,
                }
            ],
            "first_seen": current_time,
            "last_updated": current_time,
            "total_sources": 1,
        }

        return entity

    def _merge_entity_data(
        self,
        existing: Dict[str, Any],
        new_data: Dict[str, Any],
        source_description: str
    ) -> Dict[str, Any]:
        """
        Merge new data with existing entity
        Same logic as EntityExtractor._merge_entity_data
        """
        current_time = datetime.utcnow()

        # Merge basic fields (prefer non-null values from new data)
        for field in ["first_name", "last_name", "middle_name", "email", "phone", "age", "gender"]:
            if new_data.get(field) and not existing.get(field):
                existing[field] = new_data[field]

        # Merge additional_data
        if new_data.get("additional_data"):
            existing_additional = existing.get("additional_data", {})
            existing_additional.update(new_data["additional_data"])
            existing["additional_data"] = existing_additional

        # Add new source
        new_source = {
            "raw_file_id": "manual",
            "file_name": source_description,
            "file_description": None,  # Manual entities don't have file_description
            "display_name": source_description,
            "upload_date": current_time,
            "row_number": 0,
        }
        existing.setdefault("source_files", []).append(new_source)

        # Update metadata
        existing["last_updated"] = current_time
        existing["total_sources"] = len(existing["source_files"])

        return existing

    async def create_entity(
        self,
        data: Dict[str, Any],
        source_description: str = "Добавлено вручную"
    ) -> Dict[str, Any]:
        """
        Create or update entity manually

        Args:
            data: Entity data (first_name, last_name, email, phone, etc.)
            source_description: Description of data source

        Returns:
            Dict with status, entity_id, action, entity, message
        """
        try:
            logger.info(f"[MANUAL_ENTITY] Creating entity: {data}")

            # Generate entity_id
            entity_id = self._generate_entity_id(data)

            # Check if entity already exists
            entity_exists = False
            existing_entity = None

            try:
                existing_response = await self.client.get(
                    index=self.entities_index,
                    id=entity_id,
                    _source=True
                )
                existing_entity = existing_response["_source"]
                entity_exists = True
                logger.info(f"[MANUAL_ENTITY] Entity exists, merging: {entity_id[:12]}...")
            except Exception as e:
                # Check if it's a "not found" error
                if "NotFoundError" in str(type(e)) or "404" in str(e):
                    entity_exists = False
                    logger.info(f"[MANUAL_ENTITY] Entity not found, will create new: {entity_id[:12]}...")
                else:
                    # Different error - re-raise
                    raise

            if entity_exists and existing_entity:
                # Merge data
                merged_entity = self._merge_entity_data(
                    existing_entity, data, source_description
                )

                # Update in OpenSearch
                await self.client.index(
                    index=self.entities_index,
                    id=entity_id,
                    body=merged_entity,
                    refresh=True  # Make immediately searchable
                )

                logger.info(f"[MANUAL_ENTITY] Entity merged successfully: {entity_id[:12]}...")

                return {
                    "status": "updated",
                    "entity_id": entity_id,
                    "action": "merged_with_existing",
                    "entity": merged_entity,
                    "message": f"Entity обновлена (объединена с существующей). Всего источников: {merged_entity['total_sources']}"
                }
            else:
                # Entity doesn't exist - create new
                entity = self._prepare_entity_data(data, entity_id, source_description)

                # Insert into OpenSearch
                await self.client.index(
                    index=self.entities_index,
                    id=entity_id,
                    body=entity,
                    refresh=True  # Make immediately searchable
                )

                logger.info(f"[MANUAL_ENTITY] Entity created successfully: {entity_id[:12]}...")

                return {
                    "status": "created",
                    "entity_id": entity_id,
                    "action": "new_entity",
                    "entity": entity,
                    "message": "Entity успешно создана"
                }

        except ValueError as e:
            logger.error(f"[MANUAL_ENTITY] Validation error: {e}")
            raise
        except Exception as e:
            logger.error(f"[MANUAL_ENTITY] Error creating entity: {e}", exc_info=True)
            raise

    async def track_manual_entity_source(
        self,
        entity_id: str,
        data: Dict[str, Any],
        source_description: str
    ) -> bool:
        """
        Track manual entity in PostgreSQL via Parser API

        Args:
            entity_id: Entity ID
            data: Entity data
            source_description: Source description

        Returns:
            True if successful, False otherwise
        """
        try:
            logger.info(f"[MANUAL_ENTITY] Tracking source for entity: {entity_id[:12]}...")

            # Call Parser API to track source
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.post(
                    f"{self.parser_url}/entities/manual/track",
                    json={
                        "entity_id": entity_id,
                        "entity_data": data,
                        "source_description": source_description
                    }
                )
                response.raise_for_status()

            logger.info(f"[MANUAL_ENTITY] Source tracked successfully: {entity_id[:12]}...")
            return True

        except httpx.HTTPStatusError as e:
            logger.error(f"[MANUAL_ENTITY] Parser HTTP error: {e}")
            return False
        except httpx.RequestError as e:
            logger.error(f"[MANUAL_ENTITY] Parser connection error: {e}")
            return False
        except Exception as e:
            logger.error(f"[MANUAL_ENTITY] Error tracking source: {e}", exc_info=True)
            return False
