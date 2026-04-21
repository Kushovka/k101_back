"""
K101 Web API - FastAPI application
Main entry point for the web API service.
"""
import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from typing import cast, Callable, Awaitable, Any

from config import settings
from api.v1 import (
    auth_router, users_router, search_router, plans_router, files_router,
    file_groups_router, field_mappings_router, parsing_queue_router, chunked_upload_router,
    internal_router, cascade_search_router, payments_router, telegram_router,
    corrections_router, complaints_router, appeals_router, news_router, server_files_router, datasets_router,
    snapshots_router, person_router, vehicle_search_router, allowed_target_fields_router
)
from middleware import (
    RateLimitMiddleware,
    http_exception_handler,
    validation_exception_handler,
    general_exception_handler
)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Lifespan context manager for startup and shutdown events.
    """
    # Startup
    logger.info("=" * 60)
    logger.info("Starting K101 Web API")
    logger.info(f"Version: {settings.app_version}")
    logger.info(f"Environment: {'DEBUG' if settings.debug else 'PRODUCTION'}")
    logger.info(f"Gateway URL: {settings.gateway_url}")
    logger.info(f"Ollama URL: {settings.ollama_url}")
    logger.info(f"Database: {settings.db_url_async}")
    logger.info(f"CORS Origins: {settings.cors_origins}")
    logger.info(f"Rate Limiting: {'Enabled' if settings.rate_limit_enabled else 'Disabled'}")
    logger.info("=" * 60)

    yield

    # Shutdown
    logger.info("Shutting down K101 Web API")
    logger.info("=" * 60)


# Create FastAPI application
app = FastAPI(
    title=settings.app_name,
    description="""
    K101 Web API - ETL система для поиска и анализа персональных данных.

    ## Возможности

    * 🔐 **Аутентификация**: JWT-based авторизация с access и refresh токенами
    * 👤 **Профиль пользователя**: Управление профилем, баланс, статистика
    * 🔍 **Поиск**: Поиск по имени, телефону, email, person ID
    * 📋 **Досье**: AI-генерация детального досье с помощью LLM
    * 💰 **Платежная система**: Баланс, бесплатные запросы, отслеживание расходов
    * 📊 **История**: Полная история запросов с фильтрацией

    ## Стоимость

    * Поиск по имени: 15 RUB
    * Поиск по телефону: 10 RUB
    * Поиск по email: 10 RUB
    * Генерация досье: 15 RUB
    * Поиск по ID: Бесплатно

    ## Аутентификация

    Используйте `/api/v1/auth/login` для получения токенов, затем передавайте access token
    в заголовке `Authorization: Bearer <token>` для всех защищенных эндпоинтов.
    """,
    version=settings.app_version,
    docs_url=settings.docs_url,
    redoc_url=settings.redoc_url,
    lifespan=lifespan
)

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"],
    allow_headers=["*"],
    expose_headers=["X-RateLimit-Limit", "X-RateLimit-Remaining", "X-RateLimit-Reset"]
)

# Add rate limiting middleware
if settings.rate_limit_enabled:
    app.add_middleware(
        RateLimitMiddleware,
        requests=settings.rate_limit_requests,
        period=settings.rate_limit_period,
        block_duration=settings.rate_limit_block_duration
    )
    logger.info(f"Rate limiting enabled: {settings.rate_limit_requests} requests per {settings.rate_limit_period}s")


ExceptionHandlerType = Callable[[Request, Any], Awaitable[JSONResponse]]


app.add_exception_handler(
    StarletteHTTPException,
    cast(ExceptionHandlerType, http_exception_handler)
)
app.add_exception_handler(
    RequestValidationError,
    cast(ExceptionHandlerType, validation_exception_handler)
)
app.add_exception_handler(
    Exception, # Важно: `Exception` здесь должен быть последним, чтобы ловить все остальные необработанные ошибки.
    cast(ExceptionHandlerType, general_exception_handler)
)
# Include routers
app.include_router(auth_router, prefix=settings.api_prefix)
app.include_router(users_router, prefix=settings.api_prefix)
app.include_router(search_router, prefix=settings.api_prefix)
app.include_router(cascade_search_router, prefix=settings.api_prefix)  # Cascade Search
app.include_router(plans_router, prefix=settings.api_prefix)
app.include_router(payments_router, prefix=settings.api_prefix)  # CryptoCloud payments
app.include_router(files_router, prefix=settings.api_prefix)
app.include_router(file_groups_router, prefix=settings.api_prefix)
app.include_router(field_mappings_router, prefix=settings.api_prefix)
app.include_router(parsing_queue_router, prefix=settings.api_prefix)
app.include_router(chunked_upload_router, prefix=settings.api_prefix)
app.include_router(internal_router)  # Telegram V2 internal API (no prefix - accessed directly at /internal/telegram)
app.include_router(telegram_router, prefix=settings.api_prefix)  # Telegram link token endpoints
app.include_router(corrections_router, prefix=settings.api_prefix)  # Document corrections API
app.include_router(complaints_router, prefix=settings.api_prefix)  # Data complaints API
app.include_router(appeals_router, prefix=settings.api_prefix)    # User appeals (support tickets)
app.include_router(news_router, prefix=settings.api_prefix)       # News and announcements
app.include_router(server_files_router, prefix=settings.api_prefix)  # Server filesystem upload
app.include_router(datasets_router, prefix=settings.api_prefix)  # Multi-file datasets with linking
app.include_router(snapshots_router, prefix=f"{settings.api_prefix}/users")  # /users/snapshots
app.include_router(person_router, prefix=settings.api_prefix)  # Person export: /person/{id}/export
app.include_router(vehicle_search_router, prefix=settings.api_prefix)  # Vehicle Search: /vehicle/by-vin, /vehicle/by-plate
app.include_router(allowed_target_fields_router, prefix=settings.api_prefix)  # Configurable field dropdown list


# Root endpoint
@app.get("/", tags=["Health"])
async def root():
    """
    Root endpoint with service information.
    """
    return {
        "service": settings.app_name,
        "version": settings.app_version,
        "status": "running",
        "docs": settings.docs_url,
        "api_prefix": settings.api_prefix
    }


# Health check endpoint
@app.get("/health", tags=["Health"])
async def health_check():
    """
    Health check endpoint.
    Returns service status and version.
    """
    return {
        "status": "healthy",
        "service": settings.app_name,
        "version": settings.app_version,
        "environment": "debug" if settings.debug else "production"
    }


# Readiness check endpoint
@app.get("/ready", tags=["Health"])
async def readiness_check():
    """
    Readiness check endpoint.
    Checks if all dependencies are available.
    """
    import httpx
    from sqlalchemy import text
    from dependencies import get_db_session

    checks = {
        "database": "unknown",
        "gateway": "unknown",
        "ollama": "unknown"
    }
    all_healthy = True

    # Check database connectivity
    try:
        async for db in get_db_session():
            await db.execute(text("SELECT 1"))
            checks["database"] = "healthy"
            break
    except Exception as e:
        logger.error(f"Database health check failed: {e}")
        checks["database"] = "unhealthy"
        all_healthy = False

    # Check Gateway connectivity
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{settings.gateway_url}/health")
            if resp.status_code == 200:
                checks["gateway"] = "healthy"
            else:
                checks["gateway"] = "unhealthy"
                all_healthy = False
    except Exception as e:
        logger.error(f"Gateway health check failed: {e}")
        checks["gateway"] = "unhealthy"
        all_healthy = False

    # Check Ollama connectivity
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{settings.ollama_url}/api/tags")
            if resp.status_code == 200:
                checks["ollama"] = "healthy"
            else:
                checks["ollama"] = "unhealthy"
                all_healthy = False
    except Exception as e:
        logger.error(f"Ollama health check failed: {e}")
        checks["ollama"] = "unhealthy"
        all_healthy = False

    status_code = 200 if all_healthy else 503

    return JSONResponse(
        status_code=status_code,
        content={
            "status": "ready" if all_healthy else "not_ready",
            "service": settings.app_name,
            "checks": checks
        }
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8003,
        reload=settings.debug,
        log_level=settings.log_level.lower()
    )
