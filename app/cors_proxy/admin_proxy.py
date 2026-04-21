"""
CORS Proxy for Admin API
Решает проблему CORS для фронтенда
"""
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
import httpx
import logging
import os

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(title="Admin API CORS Proxy")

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
TARGET_API = "http://admin:8000"

@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"])
async def proxy(path: str, request: Request):
    """Прокси для всех запросов к Admin API"""
    url = f"{TARGET_API}/{path}"

    # Получаем тело запроса
    body = await request.body()

    # Копируем headers, убирая host
    headers = dict(request.headers)
    headers.pop("host", None)

    logger.info(f"[PROXY] {request.method} {url}")

    try:
        # Пробрасываем запрос
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.request(
                method=request.method,
                url=url,
                headers=headers,
                content=body,
                params=request.query_params
            )

        # Возвращаем ответ фронту
        return Response(
            content=response.content,
            status_code=response.status_code,
            headers=dict(response.headers)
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
    uvicorn.run(app, host="0.0.0.0", port=8101)
