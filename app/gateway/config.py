"""
Configuration management using Pydantic Settings.
All environment variables are validated and typed.
"""
from pydantic_settings import BaseSettings
from pydantic import Field
from typing import List


class Settings(BaseSettings):
    """Application settings loaded from environment variables"""

    # Service URLs
    parser_url: str = Field(default="http://parser:8000", description="Parser service URL")

    # OpenSearch settings
    opensearch_host: str = Field(default="opensearch", description="OpenSearch host")
    opensearch_port: int = Field(default=9200, description="OpenSearch port")
    opensearch_user: str | None = Field(default=None, description="OpenSearch username (optional, for security plugin)")
    opensearch_password: str | None = Field(default=None, description="OpenSearch password (optional, for security plugin)")
    opensearch_index: str = Field(default="parsed_files*", description="OpenSearch index name (wildcard to cover all sub-indices)")
    opensearch_use_ssl: bool = Field(default=False, description="Use SSL for OpenSearch")
    opensearch_verify_certs: bool = Field(default=False, description="Verify SSL certificates")

    # File upload settings
    max_file_size_mb: int = Field(default=2048, description="Maximum file size in MB")
    upload_chunk_size_mb: int = Field(default=8, description="Chunk size for streaming uploads in MB")

    # Request timeouts
    parser_timeout_seconds: int = Field(default=600, description="Timeout for parser requests in seconds")

    # CORS settings for frontend
    cors_origins: List[str] = Field(
        default=["http://localhost:3000", "http://localhost:5173"],
        description="Allowed CORS origins for frontend"
    )

    # Logging
    log_level: str = Field(default="INFO", description="Logging level")

    class Config:
        env_file = ".env"
        case_sensitive = False


# Singleton instance
settings = Settings()
