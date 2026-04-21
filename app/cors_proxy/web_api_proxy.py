"""
CORS Proxy for Web API
Решает проблему CORS для фронтенда
"""
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
import httpx
import logging
import os

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(title="Web API CORS Proxy")

# CORS: загружаем разрешённые origins из переменной окружения
_cors_origins_raw = os.getenv("CORS_ORIGINS", "")
CORS_ORIGINS = [o.strip() for o in _cors_origins_raw.split(",") if o.strip()] if _cors_origins_raw else []

if not CORS_ORIGINS:
    logger.warning("CORS_ORIGINS not set! No origins will be allowed. Set CORS_ORIGINS env variable.")

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
    allow_headers=["*"],
)

# Целевой API
TARGET_API = "http://web_api:8003"

# 🔧 Переиспользуемый HTTP клиент (предотвращает утечку памяти)
http_client = None

@app.on_event("startup")
async def startup_event():
    """Создаем HTTP клиент при старте приложения"""
    global http_client
    http_client = httpx.AsyncClient(
        timeout=30.0,
        limits=httpx.Limits(max_keepalive_connections=5, max_connections=10)
    )
    logger.info("HTTP client initialized")

@app.on_event("shutdown")
async def shutdown_event():
    """Закрываем HTTP клиент при остановке"""
    global http_client
    if http_client:
        await http_client.aclose()
    logger.info("HTTP client closed")

@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"])
async def proxy(path: str, request: Request):
    """Прокси для всех запросов к Web API (с защитой от утечки памяти)"""
    url = f"{TARGET_API}/{path}"

    # Получаем тело запроса
    body = await request.body()

    # Копируем headers, убирая host
    headers = dict(request.headers)
    headers.pop("host", None)

    logger.info(f"[PROXY] {request.method} {url}")

    try:
        # 🔧 Используем переиспользуемый клиент
        response = await http_client.request(
            method=request.method,
            url=url,
            headers=headers,
            content=body,
            params=request.query_params
        )

        # 🔧 Streaming для больших ответов (предотвращает загрузку всего в RAM)
        # Фильтруем заголовки, которые могут конфликтовать со streaming
        response_headers = dict(response.headers)
        response_headers.pop("content-encoding", None)
        response_headers.pop("content-length", None)
        response_headers.pop("transfer-encoding", None)

        # Возвращаем ответ фронту через streaming
        return StreamingResponse(
            content=response.iter_bytes(chunk_size=8192),
            status_code=response.status_code,
            headers=response_headers,
            media_type=response.headers.get("content-type")
        )

    except httpx.RequestError as e:
        logger.error(f"[PROXY ERROR] {e}")
        return Response(
            content='{"error": "Service temporarily unavailable."}',
            status_code=502,
            media_type="application/json"
        )


@app.get("/health")
async def health():
    """Health check"""
    return {"status": "healthy", "proxy_target": TARGET_API}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8100)
