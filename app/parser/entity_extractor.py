"""
Entity Extractor Service for Phase 2 Mini-ELT

This service extracts unique entities from 'parsed_files' index and upserts them
into 'entities' index with deduplication and source tracking.
"""

import asyncio
import hashlib
import logging
from datetime import datetime
from typing import List, Dict, Any, Optional
from opensearchpy import AsyncOpenSearch
import os
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

OPENSEARCH_HOST = os.getenv("OPENSEARCH_HOST", "localhost")
OPENSEARCH_PORT = int(os.getenv("OPENSEARCH_PORT", "19200"))
PARSED_FILES_INDEX = "parsed_files"
ENTITIES_INDEX = "entities"


class EntityExtractor:
    """Extract and deduplicate entities from parsed_files index"""

    def __init__(self):
        from opensearch_client_factory import create_opensearch_client
        self.client = create_opensearch_client(timeout=120, max_retries=3, retry_on_timeout=True)

    async def close(self):
        """Close OpenSearch client"""
        await self.client.close()

    def _generate_entity_id(self, record: Dict[str, Any]) -> str:
        """
        Generate deterministic entity_id using SHA1

        Priority:
        1. Phone (best identifier - most stable)
        2. Email (good identifier)
        3. Full name (warning: may not be unique)
        4. Any other identifiers (SNILS, IPN, etc.)
        5. Fallback: hash of all available fields

        Note: Works with single values from parsed_files (will be converted to arrays later)

        Returns: SHA1 hash as hex string
        """
        email = record.get("email")
        phone = record.get("phone")
        first_name = record.get("first_name", "").strip().lower() if record.get("first_name") else ""
        last_name = record.get("last_name", "").strip().lower() if record.get("last_name") else ""
        middle_name = record.get("middle_name", "").strip().lower() if record.get("middle_name") else ""
        snils = record.get("snils")
        ipn = record.get("ipn")

        if phone:
            # Phone is best identifier - MUST normalize to E.164 format
            from value_tracker import ValueNormalizer
            normalized_phone = ValueNormalizer.normalize_phone(phone)
            if normalized_phone:
                return hashlib.sha1(f"phone:{normalized_phone}".encode()).hexdigest()
            # If normalization failed, log warning but continue to other options
            logger.warning(f"[ENTITY] Failed to normalize phone: {phone}, trying other identifiers")

        if email:
            # Email is good identifier (normalize to lowercase)
            normalized_email = email.strip().lower()
            return hashlib.sha1(f"email:{normalized_email}".encode()).hexdigest()

        if snils:
            # SNILS is unique identifier
            return hashlib.sha1(f"snils:{snils}".encode()).hexdigest()

        if ipn:
            # IPN is unique identifier
            return hashlib.sha1(f"ipn:{ipn}".encode()).hexdigest()

        # ФИО ТОЛЬКО с дополнительным полем для уникальности (birthday или address)
        # ГОРОД НЕ ПОДХОДИТ - слишком слабая уникальность
        if last_name and first_name:
            birthday = record.get("birthday")
            address = record.get("address")

            # Требуем ТОЛЬКО birthday или address (city исключен!)
            if birthday:
                # ФИО + дата рождения - хорошая комбинация
                full_name = f"{last_name}_{first_name}_{middle_name}".replace(" ", "_")
                return hashlib.sha1(f"name+birthday:{full_name}|{birthday}".encode()).hexdigest()
            elif address:
                # ФИО + адрес
                full_name = f"{last_name}_{first_name}_{middle_name}".replace(" ", "_")
                normalized_address = address.strip().lower()
                return hashlib.sha1(f"name+address:{full_name}|{normalized_address}".encode()).hexdigest()
            else:
                # ТОЛЬКО ФИО (без birthday/address) - НЕ создаем entity
                logger.warning(
                    f"[ENTITY] Cannot create entity from name only (no birthday/address): {last_name} {first_name}"
                )
                # Пропускаем эту запись - нет достаточной уникальности
                raise ValueError(f"Cannot generate entity_id: name only without birthday/address ({last_name} {first_name})")

        # Fallback: generate ID from any available data
        # Собираем все непустые поля (кроме имен - их мы уже проверили выше)
        available_data = []
        name_fields = {"first_name", "last_name", "middle_name"}

        for key in ["email", "phone", "snils", "ipn", "birthday", "address", "city", "age", "gender"]:
            value = record.get(key)
            if value and str(value).strip():
                available_data.append(f"{key}:{str(value).strip().lower()}")

        # Если есть хоть какие-то данные кроме имен - используем fallback
        if available_data:
            # Сортируем для детерминированности
            available_data.sort()
            combined = "|".join(available_data)
            logger.warning(
                f"[ENTITY] Using fallback ID from available fields: {', '.join([d.split(':')[0] for d in available_data[:3]])}..."
            )
            return hashlib.sha1(f"fallback:{combined}".encode()).hexdigest()

        # Если есть только имена без других полей - пропускаем
        has_only_names = any(record.get(k) for k in name_fields)
        if has_only_names:
            logger.warning(
                f"[ENTITY] Skipping record with only name fields: {first_name} {last_name}"
            )
            raise ValueError("Cannot generate entity_id: only name fields present, no unique identifiers")

        # Абсолютный fallback - если вообще нет данных
        logger.error(f"[ENTITY] Cannot generate entity_id: record has no usable data: {record}")
        raise ValueError("Cannot generate entity_id: no usable identifying data in record")

    async def extract_from_parsed_files(
        self, raw_file_id: str, filename: str = "unknown", batch_size: int = 1000
    ) -> List[Dict[str, Any]]:
        """
        Extract entities from parsed_files for a specific raw_file

        Args:
            raw_file_id: UUID of the raw file
            filename: Original filename for metadata
            batch_size: Number of documents to process per batch

        Returns:
            List of entity dictionaries ready for upsert
        """
        logger.info(
            f"[ENTITY] Extracting entities from parsed_files for raw_file_id={raw_file_id}"
        )

        # Initialize ValueTracker
        from value_tracker import ValueTracker
        import os
        db_url = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@postgres:5432/k101_db")
        value_tracker = ValueTracker(db_url)

        entities_map = {}  # entity_id -> entity data
        scroll_id = None
        processed = 0
        current_time = datetime.utcnow()

        try:
            # Initial search with scroll - filter by raw_file_id
            # NOTE: raw_file_id is mapped as text with keyword subfield, use .keyword for exact match
            query = {
                "query": {"term": {"raw_file_id.keyword": raw_file_id}},
                "size": batch_size
            }

            response = await self.client.search(
                index=PARSED_FILES_INDEX, body=query, scroll="5m"
            )

            scroll_id = response.get("_scroll_id")
            hits = response["hits"]["hits"]

            while hits:
                for hit in hits:
                    record = hit["_source"]

                    try:
                        # Generate entity_id
                        entity_id = self._generate_entity_id(record)

                        # Track values from this record
                        value_tracker.track_record(
                            record=record,
                            raw_file_id=raw_file_id,
                            row_number=processed,
                            entity_type="person",
                            entity_id=entity_id
                        )

                        # Check if entity already in map
                        if entity_id not in entities_map:
                            # New entity - convert single values to arrays
                            entities_map[entity_id] = {
                                "entity_id": entity_id,
                                "entity_type": "person",
                                "first_name": record.get("first_name"),
                                "last_name": record.get("last_name"),
                                "middle_name": record.get("middle_name"),
                                "age": record.get("age"),
                                "gender": record.get("gender"),

                                # Convert single values to arrays
                                "emails": [record.get("email")] if record.get("email") else [],
                                "phones": [record.get("phone")] if record.get("phone") else [],
                                "snils": [record.get("snils")] if record.get("snils") else [],
                                "ipn": [record.get("ipn")] if record.get("ipn") else [],
                                "passports": [record.get("passport")] if record.get("passport") else [],
                                "birthdays": [record.get("birthday")] if record.get("birthday") else [],
                                "addresses": [record.get("address")] if record.get("address") else [],
                                "cities": [record.get("city")] if record.get("city") else [],

                                "additional_data": record.get("additional_data", {}),
                                "source_files": [
                                    {
                                        "raw_file_id": raw_file_id,
                                        "file_name": filename,
                                        "upload_date": current_time,
                                        "row_number": processed,
                                        "additional_data": record.get("additional_data", {}),  # 🔥 НОВОЕ: доп. данные из источника
                                    }
                                ],
                                "first_seen": current_time,
                                "last_updated": current_time,
                                "total_sources": 1,
                            }
                        else:
                            # Existing entity - merge data
                            existing = entities_map[entity_id]
                            merged = self._merge_entity_data(existing, record)
                            entities_map[entity_id] = merged

                        processed += 1

                    except ValueError as e:
                        logger.warning(
                            f"[ENTITY] Skipping record (no valid ID): {e}"
                        )
                        continue

                # Get next batch
                if scroll_id:
                    response = await self.client.scroll(
                        scroll_id=scroll_id, scroll="5m"
                    )
                    scroll_id = response.get("_scroll_id")
                    hits = response["hits"]["hits"]
                else:
                    break

            # Clear scroll
            if scroll_id:
                await self.client.clear_scroll(scroll_id=scroll_id)

            entities = list(entities_map.values())
            logger.info(
                f"[ENTITY] Extracted {len(entities)} unique entities from {processed} records"
            )
            return entities

        except Exception as e:
            logger.error(f"[ENTITY] Error extracting entities: {e}")
            raise

    def _merge_entity_data(
        self, existing: Dict[str, Any], new_record: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Merge data from new record into existing entity

        Strategy:
        - Fill null simple fields (if new data is not null)
        - Merge arrays (emails, phones, addresses, etc.) - add unique values only
        - Keep existing non-null data
        - Update last_updated timestamp

        Args:
            existing: Existing entity data
            new_record: New record from parsed_files

        Returns:
            Merged entity data
        """
        merged = existing.copy()

        # Fill null/empty simple fields
        for field in ["first_name", "last_name", "middle_name", "age", "gender"]:
            if not merged.get(field) and new_record.get(field):
                merged[field] = new_record[field]
                logger.debug(f"[ENTITY] Filled {field}: {new_record[field]}")

        # Merge array fields - add unique values only
        array_fields = {
            "emails": "email",
            "phones": "phone",
            "snils": "snils",
            "ipn": "ipn",
            "passports": "passport",
            "birthdays": "birthday",
            "addresses": "address",
            "cities": "city",
        }

        for array_field, single_field in array_fields.items():
            # Get new value from record
            new_value = new_record.get(single_field)
            if new_value:
                # Ensure array exists
                if array_field not in merged:
                    merged[array_field] = []

                # Add to array if not already present (deduplicate)
                if new_value not in merged[array_field]:
                    merged[array_field].append(new_value)
                    logger.debug(f"[ENTITY] Added {single_field} to {array_field}: {new_value}")

        # Merge additional_data
        existing_additional = merged.get("additional_data", {})
        new_additional = new_record.get("additional_data", {})

        for key, value in new_additional.items():
            if key not in existing_additional or not existing_additional[key]:
                existing_additional[key] = value

        merged["additional_data"] = existing_additional

        # Update timestamp - use consistent time
        current_time = datetime.utcnow().isoformat()
        merged["last_updated"] = current_time

        return merged

    async def upsert_entities(
        self, entities: List[Dict[str, Any]], batch_size: int = 500
    ) -> int:
        """
        Upsert entities to 'entities' index with deduplication

        Uses OpenSearch update API with upsert logic:
        - If entity exists: merge source_files, update data
        - If entity doesn't exist: create new document

        Args:
            entities: List of entity dictionaries
            batch_size: Batch size for bulk operations

        Returns:
            Number of entities upserted
        """
        if not entities:
            logger.info("[ENTITY] No entities to upsert")
            return 0

        logger.info(f"[ENTITY] Upserting {len(entities)} entities to '{ENTITIES_INDEX}'")

        upserted = 0

        try:
            # Process in batches
            for i in range(0, len(entities), batch_size):
                batch = entities[i : i + batch_size]
                bulk_body = []

                for entity in batch:
                    entity_id = entity["entity_id"]

                    # Update action with upsert
                    bulk_body.append(
                        {"update": {"_index": ENTITIES_INDEX, "_id": entity_id}}
                    )

                    # Painless script for smart upsert
                    # - Merge source_files (add new, avoid duplicates)
                    # - Fill null fields
                    # - Update last_updated
                    script = {
                        "script": {
                            "source": """
                                if (ctx._source == null) {
                                    ctx._source = params.entity;
                                } else {
                                    // Merge source_files
                                    if (ctx._source.source_files == null) {
                                        ctx._source.source_files = [];
                                    }
                                    for (source in params.entity.source_files) {
                                        boolean exists = false;
                                        for (existing in ctx._source.source_files) {
                                            if (existing.raw_file_id == source.raw_file_id && existing.row_number == source.row_number) {
                                                exists = true;
                                                break;
                                            }
                                        }
                                        if (!exists) {
                                            ctx._source.source_files.add(source);
                                        }
                                    }

                                    // Update total_sources
                                    ctx._source.total_sources = ctx._source.source_files.size();

                                    // Fill null simple fields
                                    if (ctx._source.first_name == null && params.entity.first_name != null) {
                                        ctx._source.first_name = params.entity.first_name;
                                    }
                                    if (ctx._source.last_name == null && params.entity.last_name != null) {
                                        ctx._source.last_name = params.entity.last_name;
                                    }
                                    if (ctx._source.middle_name == null && params.entity.middle_name != null) {
                                        ctx._source.middle_name = params.entity.middle_name;
                                    }
                                    if (ctx._source.age == null && params.entity.age != null) {
                                        ctx._source.age = params.entity.age;
                                    }
                                    if (ctx._source.gender == null && params.entity.gender != null) {
                                        ctx._source.gender = params.entity.gender;
                                    }

                                    // Merge array fields - add unique values only
                                    // emails
                                    if (ctx._source.emails == null) {
                                        ctx._source.emails = [];
                                    }
                                    if (params.entity.emails != null) {
                                        for (email in params.entity.emails) {
                                            if (!ctx._source.emails.contains(email)) {
                                                ctx._source.emails.add(email);
                                            }
                                        }
                                    }

                                    // phones
                                    if (ctx._source.phones == null) {
                                        ctx._source.phones = [];
                                    }
                                    if (params.entity.phones != null) {
                                        for (phone in params.entity.phones) {
                                            if (!ctx._source.phones.contains(phone)) {
                                                ctx._source.phones.add(phone);
                                            }
                                        }
                                    }

                                    // snils
                                    if (ctx._source.snils == null) {
                                        ctx._source.snils = [];
                                    }
                                    if (params.entity.snils != null) {
                                        for (s in params.entity.snils) {
                                            if (!ctx._source.snils.contains(s)) {
                                                ctx._source.snils.add(s);
                                            }
                                        }
                                    }

                                    // ipn
                                    if (ctx._source.ipn == null) {
                                        ctx._source.ipn = [];
                                    }
                                    if (params.entity.ipn != null) {
                                        for (i in params.entity.ipn) {
                                            if (!ctx._source.ipn.contains(i)) {
                                                ctx._source.ipn.add(i);
                                            }
                                        }
                                    }

                                    // birthdays
                                    if (ctx._source.birthdays == null) {
                                        ctx._source.birthdays = [];
                                    }
                                    if (params.entity.birthdays != null) {
                                        for (b in params.entity.birthdays) {
                                            if (!ctx._source.birthdays.contains(b)) {
                                                ctx._source.birthdays.add(b);
                                            }
                                        }
                                    }

                                    // addresses
                                    if (ctx._source.addresses == null) {
                                        ctx._source.addresses = [];
                                    }
                                    if (params.entity.addresses != null) {
                                        for (a in params.entity.addresses) {
                                            if (!ctx._source.addresses.contains(a)) {
                                                ctx._source.addresses.add(a);
                                            }
                                        }
                                    }

                                    // cities
                                    if (ctx._source.cities == null) {
                                        ctx._source.cities = [];
                                    }
                                    if (params.entity.cities != null) {
                                        for (c in params.entity.cities) {
                                            if (!ctx._source.cities.contains(c)) {
                                                ctx._source.cities.add(c);
                                            }
                                        }
                                    }

                                    // Merge additional_data
                                    if (ctx._source.additional_data == null) {
                                        ctx._source.additional_data = [:];
                                    }
                                    if (params.entity.additional_data != null) {
                                        for (entry in params.entity.additional_data.entrySet()) {
                                            if (ctx._source.additional_data[entry.getKey()] == null) {
                                                ctx._source.additional_data[entry.getKey()] = entry.getValue();
                                            }
                                        }
                                    }

                                    // Update last_updated
                                    ctx._source.last_updated = params.entity.last_updated;
                                }
                            """,
                            "lang": "painless",
                            "params": {"entity": entity},
                        },
                        "upsert": entity,
                    }

                    bulk_body.append(script)

                # Execute bulk request
                # ОПТИМИЗИРОВАНО: refresh=False вместо True (экономит ~300 сек на 50K entities)
                # Refresh будет выполнен автоматически через refresh_interval индекса
                if bulk_body:
                    response = await self.client.bulk(body=bulk_body, refresh=False)

                    if response.get("errors"):
                        # Log errors but continue
                        for item in response["items"]:
                            if "error" in item.get("update", {}):
                                error = item["update"]["error"]
                                logger.error(
                                    f"[ENTITY] Bulk upsert error: {error}"
                                )
                    else:
                        upserted += len(batch)
                        logger.info(
                            f"[ENTITY] Batch upserted: {len(batch)} entities (total: {upserted})"
                        )

            logger.info(f"[ENTITY] ✅ Upserted {upserted} entities successfully")
            return upserted

        except Exception as e:
            logger.error(f"[ENTITY] Error upserting entities: {e}")
            raise


async def test_entity_extractor():
    """Test EntityExtractor"""
    extractor = EntityExtractor()

    try:
        # Test extraction
        entities = await extractor.extract_from_parsed_files(
            raw_file_id="test-file-id", filename="test_file.csv", batch_size=100
        )
        logger.info(f"Extracted {len(entities)} unique entities")

        if entities:
            logger.info(f"Example entity: {entities[0]}")

            count = await extractor.upsert_entities(entities, batch_size=50)
            logger.info(f"Upserted {count} entities")

    finally:
        await extractor.close()


if __name__ == "__main__":
    # Run test
    asyncio.run(test_entity_extractor())
