"""
Shared OpenSearch client factory for Parser services.

Reads OPENSEARCH_USER / OPENSEARCH_PASSWORD from environment
and provides http_auth when OpenSearch security plugin is enabled.
When OPENSEARCH_USE_SSL=true, connects via HTTPS (required when security plugin is on).
"""
import os
import logging
from opensearchpy import AsyncOpenSearch

logger = logging.getLogger(__name__)

OPENSEARCH_HOST = os.getenv("OPENSEARCH_HOST", "opensearch")
OPENSEARCH_PORT = int(os.getenv("OPENSEARCH_PORT", 9200))
OPENSEARCH_USER = os.getenv("OPENSEARCH_USER", "")
OPENSEARCH_PASSWORD = os.getenv("OPENSEARCH_PASSWORD", "")
OPENSEARCH_USE_SSL = os.getenv("OPENSEARCH_USE_SSL", "false").lower() == "true"


def create_opensearch_client(
    timeout: int = 60,
    max_retries: int = 3,
    retry_on_timeout: bool = True,
    http_compress: bool = False,
) -> AsyncOpenSearch:
    """
    Create a new AsyncOpenSearch client with optional authentication and SSL.

    Args:
        timeout: Request timeout in seconds
        max_retries: Number of retries on failure
        retry_on_timeout: Whether to retry on timeout
        http_compress: Enable HTTP compression
    """
    params = {
        "hosts": [{"host": OPENSEARCH_HOST, "port": OPENSEARCH_PORT}],
        "use_ssl": OPENSEARCH_USE_SSL,
        "verify_certs": False,
        "ssl_show_warn": False,
        "timeout": timeout,
        "max_retries": max_retries,
        "retry_on_timeout": retry_on_timeout,
    }

    if http_compress:
        params["http_compress"] = True

    if OPENSEARCH_USER and OPENSEARCH_PASSWORD:
        params["http_auth"] = (OPENSEARCH_USER, OPENSEARCH_PASSWORD)

    return AsyncOpenSearch(**params)
