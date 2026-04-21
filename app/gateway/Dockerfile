FROM python:3.12-slim

WORKDIR /app

# Copy gateway requirements and install
COPY gateway/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    -i https://pypi.tuna.tsinghua.edu.cn/simple/ \
    --trusted-host pypi.tuna.tsinghua.edu.cn --timeout 300

# Copy gateway files
COPY gateway/ ./gateway/

# Copy shared modules from parser (value_tracker)
COPY parser/__init__.py ./parser/
COPY parser/value_tracker.py ./parser/

# Set PYTHONPATH to include /app
ENV PYTHONPATH=/app

WORKDIR /app/gateway

RUN useradd -m -u 1000 appuser && chown -R appuser:appuser /app
USER appuser

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]