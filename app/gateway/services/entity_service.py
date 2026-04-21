"""
Entity Service for Gateway API - Phase 2 Mini-ELT

Provides search and retrieval of deduplicated entities from 'entities' index.
"""

import logging
import random
from typing import List, Dict, Any, Optional
from opensearchpy import AsyncOpenSearch
from date_formatter import format_dates_in_response

logger = logging.getLogger(__name__)


class EntityService:
    """Service for entity operations"""

    def __init__(self, opensearch_client: AsyncOpenSearch):
        self.client = opensearch_client
        self.entities_index = "entities"
        self.parsed_files_index = "parsed_files*"

    async def search_entities(
        self,
        query: str,
        entity_type: str = "person",
        limit: int = 20,
        offset: int = 0,
    ) -> Dict[str, Any]:
        """
        Search for entities in the deduplicated entities index

        Args:
            query: Search query (name, email, phone, etc.)
            entity_type: Type of entity (default: person)
            limit: Max results to return
            offset: Offset for pagination

        Returns:
            Dict with results and metadata
        """
        try:
            logger.info(
                f"[ENTITY_SEARCH] query={query}, type={entity_type}, limit={limit}, offset={offset}"
            )

            # Build search query - точное совпадение для ФИО (все слова), email, phone
            search_body = {
                "from": offset,
                "size": limit,
                "query": {
                    "bool": {
                        "must": [
                            {"term": {"entity_type": entity_type}},
                            {
                                "multi_match": {
                                    "query": query,
                                    "fields": [
                                        "first_name^3",      # Поиск по ФИО (поддержка 2-3 слов)
                                        "last_name^3",
                                        "middle_name^2",
                                        "emails^5",          # Точное совпадение email
                                        "phones^5",          # Точное совпадение phone
                                    ],
                                    "type": "cross_fields",  # Слова ищутся по всем полям
                                    "operator": "and"        # ВСЕ слова должны присутствовать
                                }
                            },
                        ]
                    }
                },
                "sort": [{"_score": "desc"}, {"last_updated": "desc"}],
            }

            # Execute search
            response = await self.client.search(
                index=self.entities_index, body=search_body
            )

            # Parse results
            hits = response["hits"]["hits"]
            total = response["hits"]["total"]["value"]

            results = []
            for hit in hits:
                entity = hit["_source"]
                entity["entity_id"] = hit["_id"]  # Include ID
                entity["_score"] = hit["_score"]  # Include relevance score
                # Format dates before adding to results
                entity = format_dates_in_response(entity)
                results.append(entity)

            logger.info(
                f"[ENTITY_SEARCH] Found {len(results)} results (total: {total})"
            )

            return {
                "results": results,
                "total": total,
                "limit": limit,
                "offset": offset,
                "has_more": (offset + len(results)) < total,
            }

        except Exception as e:
            logger.error(f"[ENTITY_SEARCH] Error: {e}", exc_info=True)
            raise

    async def get_entity(self, entity_id: str) -> Optional[Dict[str, Any]]:
        """
        Get entity by ID

        Args:
            entity_id: Entity ID (SHA1 hash)

        Returns:
            Entity dict or None if not found
        """
        try:
            logger.info(f"[GET_ENTITY] entity_id={entity_id}")

            response = await self.client.get(
                index=self.entities_index, id=entity_id, _source=True
            )

            entity = response["_source"]
            entity["entity_id"] = entity_id

            # Get first email or phone for logging
            emails = entity.get('emails', [])
            phones = entity.get('phones', [])
            identifier = (emails[0] if emails else None) or (phones[0] if phones else 'unknown')
            logger.info(f"[GET_ENTITY] Found entity: {identifier}")

            # Format dates before returning
            return format_dates_in_response(entity)

        except Exception as e:
            # Handle NotFoundError (404) gracefully
            if "NotFoundError" in str(type(e)) or "Not Found" in str(e) or "404" in str(e):
                logger.warning(f"[GET_ENTITY] Entity not found: {entity_id}")
                return None
            logger.error(f"[GET_ENTITY] Error: {e}", exc_info=True)
            raise

    async def get_entity_stats(self) -> Dict[str, Any]:
        """
        Get statistics about entities index

        Returns:
            Dict with stats
        """
        try:
            logger.info("[ENTITY_STATS] Getting entity statistics")

            # Total entities
            count_response = await self.client.count(index=self.entities_index)
            total_entities = count_response["count"]

            # Average sources per entity
            agg_response = await self.client.search(
                index=self.entities_index,
                body={
                    "size": 0,
                    "aggs": {
                        "avg_sources": {"avg": {"field": "total_sources"}},
                        "max_sources": {"max": {"field": "total_sources"}},
                        "entity_types": {
                            "terms": {"field": "entity_type", "size": 10}
                        },
                    },
                },
            )

            stats = {
                "total_entities": total_entities,
                "avg_sources_per_entity": round(
                    agg_response["aggregations"]["avg_sources"]["value"] or 0, 2
                ),
                "max_sources_per_entity": int(
                    agg_response["aggregations"]["max_sources"]["value"] or 0
                ),
                "entity_types": {
                    bucket["key"]: bucket["doc_count"]
                    for bucket in agg_response["aggregations"]["entity_types"][
                        "buckets"
                    ]
                },
            }

            logger.info(f"[ENTITY_STATS] Stats: {stats}")
            return stats

        except Exception as e:
            logger.error(f"[ENTITY_STATS] Error: {e}", exc_info=True)
            raise

    async def search_by_field(
        self,
        field: str,
        value: str,
        entity_type: str = "person",
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        """
        Search entities by specific field (email, phone, etc.)

        Args:
            field: Field name (email, phone, first_name, etc.)
            value: Field value
            entity_type: Entity type filter
            limit: Max results

        Returns:
            List of matching entities
        """
        try:
            logger.info(
                f"[SEARCH_BY_FIELD] field={field}, value={value}, type={entity_type}"
            )

            search_body = {
                "size": limit,
                "query": {
                    "bool": {
                        "must": [
                            {"term": {"entity_type": entity_type}},
                            {"term": {field: value}},
                        ]
                    }
                },
                "sort": [{"last_updated": "desc"}],
            }

            response = await self.client.search(
                index=self.entities_index, body=search_body
            )

            results = []
            for hit in response["hits"]["hits"]:
                entity = hit["_source"]
                entity["entity_id"] = hit["_id"]
                # Format dates before adding to results
                entity = format_dates_in_response(entity)
                results.append(entity)

            logger.info(f"[SEARCH_BY_FIELD] Found {len(results)} results")
            return results

        except Exception as e:
            logger.error(f"[SEARCH_BY_FIELD] Error: {e}", exc_info=True)
            raise

    async def get_random_entities(
        self,
        count: int = 10,
        entity_type: str = "person",
        index: str = "entities"
    ) -> List[Dict[str, Any]]:
        """
        Get random entities for testing

        Args:
            count: Number of random entities to return
            entity_type: Entity type filter
            index: Index to query (entities or parsed_files)

        Returns:
            List of random entities
        """
        try:
            logger.info(f"[RANDOM_ENTITIES] Getting {count} random from {index}")

            # Use random_score for randomization
            search_body = {
                "size": count,
                "query": {
                    "function_score": {
                        "query": {"term": {"entity_type": entity_type}},
                        "random_score": {
                            "seed": random.randint(1, 1000000),
                            "field": "_seq_no"
                        }
                    }
                }
            }

            response = await self.client.search(
                index=index, body=search_body
            )

            results = []
            for hit in response["hits"]["hits"]:
                entity = hit["_source"]
                entity["entity_id"] = hit["_id"]
                # Format dates before adding to results
                entity = format_dates_in_response(entity)
                results.append(entity)

            logger.info(f"[RANDOM_ENTITIES] Returned {len(results)} random entities")
            return results

        except Exception as e:
            logger.error(f"[RANDOM_ENTITIES] Error: {e}", exc_info=True)
            raise

    async def get_sample_data(
        self,
        with_email: bool = True,
        with_phone: bool = True,
        with_full_name: bool = True,
        limit: int = 10,
        index: str = "entities"
    ) -> List[Dict[str, Any]]:
        """
        Get sample data with specific criteria for testing

        Args:
            with_email: Only entities with email
            with_phone: Only entities with phone
            with_full_name: Only entities with first_name, last_name, middle_name
            limit: Max results
            index: Index to query

        Returns:
            List of entities matching criteria
        """
        try:
            logger.info(f"[SAMPLE_DATA] Getting {limit} samples from {index}")

            must_clauses = []

            if with_email:
                must_clauses.append({"exists": {"field": "email"}})
            if with_phone:
                must_clauses.append({"exists": {"field": "phone"}})
            if with_full_name:
                must_clauses.append({"exists": {"field": "first_name"}})
                must_clauses.append({"exists": {"field": "last_name"}})
                must_clauses.append({"exists": {"field": "middle_name"}})

            search_body = {
                "size": limit,
                "query": {
                    "function_score": {
                        "query": {
                            "bool": {"must": must_clauses}
                        },
                        "random_score": {
                            "seed": random.randint(1, 1000000),
                            "field": "_seq_no"
                        }
                    }
                }
            }

            response = await self.client.search(
                index=index, body=search_body
            )

            results = []
            for hit in response["hits"]["hits"]:
                entity = hit["_source"]
                entity["entity_id"] = hit["_id"]
                # Format dates before adding to results
                entity = format_dates_in_response(entity)
                results.append(entity)

            logger.info(f"[SAMPLE_DATA] Returned {len(results)} sample entities")
            return results

        except Exception as e:
            logger.error(f"[SAMPLE_DATA] Error: {e}", exc_info=True)
            raise
