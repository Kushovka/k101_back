"""
Dependency injection factories for FastAPI.
Creates reusable instances of clients and services.
"""
from opensearchpy import AsyncOpenSearch
from functools import lru_cache
from config import settings
import logging

logger = logging.getLogger(__name__)


@lru_cache()
def get_opensearch_client() -> AsyncOpenSearch:
    """
    Factory function for OpenSearch client.
    Cached to return the same instance (singleton pattern).
    """
    # Only use auth if user and password are provided (security plugin enabled)
    client_params = {
        "hosts": [{"host": settings.opensearch_host, "port": settings.opensearch_port}],
        "use_ssl": settings.opensearch_use_ssl,
        "verify_certs": settings.opensearch_verify_certs,
        "timeout": 180,  # HTTP client timeout (aiohttp) - КРИТИЧНО! По умолчанию 10 сек
        "request_timeout": 180,  # OpenSearch server-side timeout для выполнения запроса
    }

    if settings.opensearch_user and settings.opensearch_password:
        client_params["http_auth"] = (settings.opensearch_user, settings.opensearch_password)
        logger.info(f"OpenSearch client with auth: {settings.opensearch_host}:{settings.opensearch_port}")
    else:
        logger.info(f"OpenSearch client without auth: {settings.opensearch_host}:{settings.opensearch_port}")

    client = AsyncOpenSearch(**client_params)
    return client


async def check_opensearch_health() -> bool:
    """Check if OpenSearch is accessible"""
    try:
        client = get_opensearch_client()
        health = await client.cluster.health()
        return health.get("status") in ["green", "yellow"]
    except Exception as e:
        logger.error(f"OpenSearch health check failed: {e}")
        return False
