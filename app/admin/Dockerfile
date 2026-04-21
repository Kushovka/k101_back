FROM python:3.12-slim

WORKDIR /app

# Copy admin panel requirements and install (context is ./app, dockerfile is admin/Dockerfile)
COPY admin/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    -i https://pypi.tuna.tsinghua.edu.cn/simple/ \
    --trusted-host pypi.tuna.tsinghua.edu.cn --timeout 300

# Copy admin panel code
COPY admin/ .

# Copy web_api modules needed for user management
COPY web_api/services /web_api/services
COPY web_api/models.py /web_api/models.py
COPY web_api/schemas /web_api/schemas
COPY web_api/utils /web_api/utils
COPY web_api/__init__.py /web_api/__init__.py
COPY web_api/date_formatter.py /web_api/date_formatter.py

RUN useradd -m -u 1000 appuser && chown -R appuser:appuser /app /web_api
USER appuser

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]