FROM python:3.12-slim

WORKDIR /app

# Install dependencies
RUN pip install --no-cache-dir \
    celery==5.3.6 \
    redis==5.0.1 \
    prometheus-client==0.19.0

# Copy exporter script
COPY celery_exporter.py /app/

# Run as non-root user
RUN useradd -m -u 1000 exporter && \
    chown -R exporter:exporter /app
USER exporter

EXPOSE 9808

CMD ["python", "/app/celery_exporter.py"]
