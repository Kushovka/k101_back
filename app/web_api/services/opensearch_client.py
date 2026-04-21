"""
OpenSearch client for Web API.
Provides access to parsed_files and entities indices.
"""
import os
import logging
from typing import List, Dict, Any, Optional
from opensearchpy import AsyncOpenSearch

logger = logging.getLogger(__name__)

# OpenSearch configuration from environment
OPENSEARCH_HOST = os.getenv("OPENSEARCH_HOST", "opensearch")
OPENSEARCH_PORT = int(os.getenv("OPENSEARCH_PORT", 9200))


OPENSEARCH_USER = os.getenv("OPENSEARCH_USER", "")
OPENSEARCH_PASSWORD = os.getenv("OPENSEARCH_PASSWORD", "")
OPENSEARCH_USE_SSL = os.getenv("OPENSEARCH_USE_SSL", "false").lower() == "true"


def get_opensearch_client() -> AsyncOpenSearch:
    """
    Create OpenSearch client instance for Web API.

    Returns:
        AsyncOpenSearch client configured for K101 indices
    """
    params = {
        "hosts": [{"host": OPENSEARCH_HOST, "port": OPENSEARCH_PORT}],
        "use_ssl": OPENSEARCH_USE_SSL,
        "verify_certs": False,
        "ssl_show_warn": False,
        "timeout": 60,
        "max_retries": 3,
        "retry_on_timeout": True,
    }
    if OPENSEARCH_USER and OPENSEARCH_PASSWORD:
        params["http_auth"] = (OPENSEARCH_USER, OPENSEARCH_PASSWORD)
    return AsyncOpenSearch(**params)


async def get_file_records(
    file_id: str,
    limit: int = 10,
    offset: int = 0,
    index: str = "parsed_files"
) -> Dict[str, Any]:
    """
    Get records from a specific file from OpenSearch.

    Args:
        file_id: UUID of the file (raw_file_id)
        limit: Maximum number of records to return
        offset: Number of records to skip (for pagination)
        index: OpenSearch index name (default: parsed_files)

    Returns:
        Dict with:
            - total: Total number of records in file
            - records: List of records (limit)
            - offset: Offset used
            - limit: Limit used
    """
    client = get_opensearch_client()

    try:
        # Query for records with specific raw_file_id
        # Try multiple field variations to handle different mappings
        query = {
            "query": {
                "bool": {
                    "should": [
                        {"term": {"raw_file_id": str(file_id)}},
                        {"term": {"raw_file_id.keyword": str(file_id)}},
                        {"match": {"raw_file_id": str(file_id)}}
                    ],
                    "minimum_should_match": 1
                }
            },
            "size": limit,
            "from": offset
            # Removed sort by _id to avoid fielddata memory issues (CircuitBreakingException)
            # Natural order is sufficient for preview
        }

        logger.info(f"Querying OpenSearch: index={index}, file_id={file_id}, limit={limit}, offset={offset}")

        response = await client.search(
            index=index,
            body=query
        )

        total = response["hits"]["total"]["value"]
        records = [hit["_source"] for hit in response["hits"]["hits"]]

        logger.info(f"Retrieved {len(records)} records out of {total} total for file {file_id}")

        return {
            "total": total,
            "records": records,
            "offset": offset,
            "limit": limit
        }

    except Exception as e:
        logger.error(f"Error querying OpenSearch for file {file_id}: {e}", exc_info=True)
        raise
    finally:
        await client.close()


async def search_entities(
    query: str,
    limit: int = 10,
    offset: int = 0
) -> Dict[str, Any]:
    """
    Search entities in OpenSearch.

    Args:
        query: Search query string
        limit: Maximum number of results
        offset: Number of results to skip

    Returns:
        Dict with search results
    """
    client = get_opensearch_client()

    try:
        # Multi-field search query
        search_query = {
            "query": {
                "multi_match": {
                    "query": query,
                    "fields": [
                        "first_name^2",
                        "last_name^2",
                        "middle_name",
                        "emails",
                        "phones",
                        "addresses"
                    ],
                    "type": "best_fields",
                    "fuzziness": "AUTO"
                }
            },
            "size": limit,
            "from": offset
        }

        response = await client.search(
            index="entities",
            body=search_query
        )

        total = response["hits"]["total"]["value"]
        results = [hit["_source"] for hit in response["hits"]["hits"]]

        return {
            "total": total,
            "results": results,
            "offset": offset,
            "limit": limit
        }

    except Exception as e:
        logger.error(f"Error searching entities: {e}", exc_info=True)
        raise
    finally:
        await client.close()
