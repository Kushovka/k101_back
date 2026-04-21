"""
Configuration for Web API service.
Loads settings from environment variables.
"""
import os
import logging
from typing import Any, List
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    """Web API settings loaded from environment variables"""

    # Application
    app_name: str = "K101 Web API"
    app_version: str = "1.0.0"
    debug: bool = os.getenv("DEBUG", "False").lower() == "true"
    log_level: str = os.getenv("LOG_LEVEL", "INFO")

    # API
    api_prefix: str = "/api/v1"

    @property
    def docs_url(self) -> str | None:
        return "/docs" if self.debug else None

    @property
    def redoc_url(self) -> str | None:
        return "/redoc" if self.debug else None

    # CORS
    cors_origins: List[str] = ["http://localhost:3000", "http://localhost:8080"]

    # Database
    db_url: str = os.getenv("DB_URL", "postgresql://user:password@localhost:5432/k101")
    db_url_async: str = os.getenv(
        "DB_URL_ASYNC",
        "postgresql+asyncpg://user:password@localhost:5432/k101"
    )

    # JWT
    jwt_secret_key: str = os.getenv("JWT_SECRET_KEY", "change-this-secret-key-in-production")
    jwt_algorithm: str = os.getenv("JWT_ALGORITHM", "HS256")
    access_token_expire_minutes: int = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "5"))
    refresh_token_expire_days: int = int(os.getenv("REFRESH_TOKEN_EXPIRE_DAYS", "30"))

    # Gateway service
    gateway_url: str = os.getenv("GATEWAY_URL", "http://gateway:8000")
    gateway_timeout: int = int(os.getenv("GATEWAY_TIMEOUT", "60"))

    # Parser service
    parser_url: str = os.getenv("PARSER_URL", "http://parser:8000")

    # Ollama (for dossier generation)
    ollama_url: str = os.getenv("OLLAMA_URL", "http://ollama:11434")
    ollama_model: str = os.getenv("LLM_MODEL", "gemma3:4b")
    ollama_max_tokens: int = int(os.getenv("OLLAMA_MAX_TOKENS", "15000"))
    ollama_num_ctx: int = int(os.getenv("OLLAMA_NUM_CTX", "32768"))
    ollama_timeout: int = int(os.getenv("OLLAMA_TIMEOUT", "180"))

    # Rate limiting
    rate_limit_enabled: bool = os.getenv("RATE_LIMIT_ENABLED", "True").lower() == "true"
    rate_limit_requests: int = int(os.getenv("RATE_LIMIT_REQUESTS", "300"))
    rate_limit_period: int = int(os.getenv("RATE_LIMIT_PERIOD", "60"))
    rate_limit_block_duration: int = int(os.getenv("RATE_LIMIT_BLOCK_DURATION", "300"))

    # Search costs (in RUB)
    search_cost_name: float = float(os.getenv("SEARCH_COST_NAME", "15.0"))
    search_cost_phone: float = float(os.getenv("SEARCH_COST_PHONE", "10.0"))
    search_cost_email: float = float(os.getenv("SEARCH_COST_EMAIL", "10.0"))
    search_cost_dossier: float = float(os.getenv("SEARCH_COST_DOSSIER", "15.0"))

    # New user settings
    new_user_free_requests: int = int(os.getenv("NEW_USER_FREE_REQUESTS", "5"))
    new_user_initial_balance: float = float(os.getenv("NEW_USER_INITIAL_BALANCE", "0.0"))

    # CryptoCloud Payment Gateway
    cryptocloud_api_key: str = os.getenv("CRYPTOCLOUD_API_KEY", "")
    cryptocloud_shop_id: str = os.getenv("CRYPTOCLOUD_SHOP_ID", "")
    cryptocloud_secret_key: str = os.getenv("CRYPTOCLOUD_SECRET_KEY", "")
    cryptocloud_api_url: str = os.getenv("CRYPTOCLOUD_API_URL", "https://api.cryptocloud.plus/v2")

    # BitHide Payment Gateway
    bithide_api_key: str = os.getenv("BITHIDE_API_KEY", "")
    bithide_api_url: str = os.getenv("BITHIDE_API_URL", "https://api.bithide.io")
    bithide_callback_secret: str = os.getenv("BITHIDE_CALLBACK_SECRET", "")

    # Plisio Payment Gateway
    plisio_api_key: str = os.getenv("PLISIO_API_KEY", "")
    plisio_api_url: str = os.getenv("PLISIO_API_URL", "https://api.plisio.net/api/v1")
    plisio_callback_url: str = os.getenv("PLISIO_CALLBACK_URL", " ")

    # Payment settings
    payment_min_deposit_rub: float = float(os.getenv("PAYMENT_MIN_DEPOSIT_RUB", "100.00"))
    payment_min_deposit_usd: float = float(os.getenv("PAYMENT_MIN_DEPOSIT_USD", "1.00"))
    payment_max_deposit_rub: float = float(os.getenv("PAYMENT_MAX_DEPOSIT_RUB", "100000.00"))
    payment_max_deposit_usd: float = float(os.getenv("PAYMENT_MAX_DEPOSIT_USD", "1000.00"))
    payment_invoice_ttl_minutes: int = int(os.getenv("PAYMENT_INVOICE_TTL_MINUTES", "60"))
    payment_default_currency: str = os.getenv("PAYMENT_DEFAULT_CURRENCY", "RUB")
    payment_rate_limit_per_user: int = int(os.getenv("PAYMENT_RATE_LIMIT_PER_USER", "5"))

    # SMTP settings (email verification)
    smtp_host: str = os.getenv("SMTP_HOST", "smtp.gmail.com")
    smtp_port: int = int(os.getenv("SMTP_PORT", "587"))
    smtp_username: str = os.getenv("SMTP_USERNAME", "")
    smtp_password: str = os.getenv("SMTP_PASSWORD", "")
    smtp_from_email: str = os.getenv("SMTP_FROM_EMAIL", "noreply@k101.com")
    smtp_from_name: str = os.getenv("SMTP_FROM_NAME", "K101 System")

    # Frontend URL (for email links)
    frontend_url: str = os.getenv("FRONTEND_URL", "http://localhost:3000")

    # Telegram integration
    internal_api_key: str = os.getenv("INTERNAL_API_KEY", "change-this-in-production-to-secure-random-key")
    telegram_bot_url: str = os.getenv("TELEGRAM_BOT_URL", "http://telegram_bot:8001")
    telegram_bot_username: str = os.getenv("TELEGRAM_BOT_USERNAME", "your_bot_username")

    # Redis
    redis_url: str = os.getenv("REDIS_URL", "redis://redis:6379/0")

    # Server file browser (load files from server filesystem)
    server_browse_enabled: bool = os.getenv("SERVER_BROWSE_ENABLED", "False").lower() == "true"
    server_browse_allowed_paths: Any = []

    @field_validator("server_browse_allowed_paths", mode="before")
    @classmethod
    def parse_allowed_paths(cls, v):
        if not v:
            return []
        if isinstance(v, list):
            return v
        if isinstance(v, str):
            try:
                import json
                return json.loads(v)
            except json.JSONDecodeError:
                return [p.strip() for p in v.split(",") if p.strip()]
        return v

    # Dossier file cache (generated PDF/DOCX/TXT, kept 30 days after last download)
    dossier_cache_dir: str = os.getenv("DOSSIER_CACHE_DIR", "/tmp/k101_dossier_cache")

    # Celery (for async tasks like file corrections)
    celery_broker_url: str = os.getenv("CELERY_BROKER_URL", os.getenv("REDIS_URL", "redis://redis:6379/0"))
    celery_result_backend: str = os.getenv("CELERY_RESULT_BACKEND", os.getenv("REDIS_URL", "redis://redis:6379/0"))

    class Config:
        env_file = ".env"
        case_sensitive = False
        extra = "ignore"


@lru_cache()
def get_settings() -> Settings:
    """
    Get cached settings instance.
    Uses lru_cache to avoid reloading settings on every call.
    """
    return Settings()


# Configure logging
def setup_logging(level: str = "INFO"):
    """Setup logging configuration"""
    logging.basicConfig(
        level=getattr(logging, level.upper()),
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        handlers=[
            logging.StreamHandler()
        ]
    )


# Initialize settings
settings = get_settings()


setup_logging(settings.log_level)

logger = logging.getLogger(__name__)

# --- Production secrets validation ---
_WEAK_SECRETS = {
    "change-this-secret-key-in-production",
    "your-secret-key-here",
    "change-this-in-production-to-secure-random-key",
    "secret",
    "",
}

def _validate_production_secrets():
    """Validate that critical secrets are not default/weak values."""
    is_production = not settings.debug
    warnings = []

    if settings.jwt_secret_key in _WEAK_SECRETS:
        msg = "JWT_SECRET_KEY is using a weak default value! Generate a secure key: python -c \"import secrets; print(secrets.token_urlsafe(64))\""
        if is_production:
            raise RuntimeError(msg)
        warnings.append(msg)

    if settings.internal_api_key in _WEAK_SECRETS:
        msg = "INTERNAL_API_KEY is using a weak default value! Set a secure random key."
        if is_production:
            raise RuntimeError(msg)
        warnings.append(msg)

    for w in warnings:
        logger.warning(f"SECURITY WARNING: {w}")

_validate_production_secrets()

logger.info("Settings loaded successfully")
logger.info(f"Environment: {'DEBUG' if settings.debug else 'PRODUCTION'}")
logger.info(f"Database host: {os.getenv('DB_HOST', 'postgres')}")
logger.info(f"Gateway URL: {settings.gateway_url}")
logger.info(f"CORS Origins: {settings.cors_origins}")
