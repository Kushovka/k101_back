"""
Admin Panel Configuration
"""
import os
from typing import List
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """Admin panel settings"""

    # Application
    app_name: str = "K101 Admin Panel"
    app_version: str = "2.0.0"
    debug: bool = os.getenv("DEBUG", "False").lower() == "true"

    # Gateway connection
    gateway_url: str = "http://gateway:8000"
    gateway_timeout: int = 120

    # Web API connection (for authentication)
    web_api_url: str = os.getenv("WEB_API_URL", "http://web_api:8003")

    # Telegram Bot Internal API connection
    telegram_bot_url: str = os.getenv("TELEGRAM_BOT_URL", "http://telegram_bot:8001")
    internal_api_key: str = os.getenv("INTERNAL_API_KEY", "change-this-in-production-to-secure-random-key")

    # JWT Settings (shared with Web API)
    jwt_secret_key: str = os.getenv("JWT_SECRET_KEY", "your-secret-key-here")
    jwt_algorithm: str = os.getenv("JWT_ALGORITHM", "HS256")
    access_token_expire_minutes: int = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "360"))

    # Database connection (for user management)
    db_url_async: str = os.getenv(
        "DB_URL_ASYNC",
        "postgresql+asyncpg://postgres:postgres@postgres:5432/k101_db"
    )

    # OpenSearch connection (for statistics)
    opensearch_host: str = os.getenv("OPENSEARCH_HOST", "opensearch")
    opensearch_port: int = int(os.getenv("OPENSEARCH_PORT", "9200"))
    opensearch_user: str | None = os.getenv("OPENSEARCH_USER", None)
    opensearch_password: str | None = os.getenv("OPENSEARCH_PASSWORD", None)
    opensearch_use_ssl: bool = os.getenv("OPENSEARCH_USE_SSL", "false").lower() == "true"

    @property
    def opensearch_url(self) -> str:
        """Construct OpenSearch URL from host and port"""
        scheme = "https" if self.opensearch_use_ssl else "http"
        return f"{scheme}://{self.opensearch_host}:{self.opensearch_port}"

    @property
    def opensearch_auth(self) -> tuple[str, str] | None:
        """Return Basic auth tuple if credentials are configured"""
        if self.opensearch_user and self.opensearch_password:
            return (self.opensearch_user, self.opensearch_password)
        return None

    # CORS
    cors_origins: List[str] = os.getenv(
        "CORS_ORIGINS", "http://localhost:3000,http://localhost:5173"
    ).split(",")

    # Logging
    log_level: str = "INFO"

    # Templates
    templates_dir: str = "templates"
    static_dir: str = "static"

    # File upload limits
    max_file_size: int = 50 * 1024 * 1024 * 1024  
    max_files_per_request: int = 10
    allowed_extensions: List[str] = [".csv", ".xlsx", ".xls", ".json", ".txt", ".pdf", ".html"]

    # Features
    enable_search_ui: bool = True
    enable_stats_ui: bool = True
    enable_file_history: bool = True

    # New user settings (for admin-created users)
    new_user_initial_balance: float = float(os.getenv("NEW_USER_INITIAL_BALANCE", "0.0"))
    new_user_free_requests: int = int(os.getenv("NEW_USER_FREE_REQUESTS", "5"))

    class Config:
        env_prefix = "ADMIN_"
        case_sensitive = False


settings = Settings()

# --- Production secrets validation ---
import logging as _logging
_logger = _logging.getLogger(__name__)

_WEAK_SECRETS = {
    "change-this-secret-key-in-production",
    "your-secret-key-here",
    "change-this-in-production-to-secure-random-key",
    "secret",
    "",
}

if settings.jwt_secret_key in _WEAK_SECRETS:
    msg = "JWT_SECRET_KEY is using a weak default value!"
    if not settings.debug:
        raise RuntimeError(msg)
    _logger.warning(f"SECURITY WARNING: {msg}")

if settings.internal_api_key in _WEAK_SECRETS:
    msg = "INTERNAL_API_KEY is using a weak default value!"
    if not settings.debug:
        raise RuntimeError(msg)
    _logger.warning(f"SECURITY WARNING: {msg}")
