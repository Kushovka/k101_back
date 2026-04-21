FROM python:3.12-slim

WORKDIR /app

# Установка зависимостей
RUN pip install --no-cache-dir fastapi uvicorn httpx

# Копируем прокси-скрипт
COPY . /app/

RUN useradd -m -u 1000 appuser && chown -R appuser:appuser /app
USER appuser

CMD ["uvicorn", "web_api_proxy:app", "--host", "0.0.0.0", "--port", "8100"]

