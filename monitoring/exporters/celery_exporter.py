#!/usr/bin/env python3
"""
Celery Prometheus Exporter for K101
Exposes Celery metrics for Prometheus scraping
"""

import os
import time
from celery import Celery
from prometheus_client import start_http_server, Gauge, Counter, Histogram
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Celery connection
REDIS_URL = os.getenv('REDIS_URL', 'redis://redis:6379/0')
celery_app = Celery('celery_exporter', broker=REDIS_URL, backend=REDIS_URL)

# Prometheus metrics
celery_workers = Gauge('celery_workers', 'Number of active Celery workers')
celery_queue_length = Gauge('celery_queue_length', 'Length of Celery queue', ['queue'])
celery_tasks_active = Gauge('celery_tasks_active', 'Number of active tasks', ['worker'])
celery_tasks_reserved = Gauge('celery_tasks_reserved', 'Number of reserved tasks', ['worker'])
celery_task_total = Counter('celery_task_total', 'Total number of tasks', ['task', 'status'])
celery_task_runtime = Histogram('celery_task_runtime_seconds', 'Task runtime in seconds', ['task'])

def collect_metrics():
    """Collect metrics from Celery"""
    try:
        # Get active workers
        inspect = celery_app.control.inspect()

        # Workers count
        stats = inspect.stats()
        if stats:
            worker_count = len(stats)
            celery_workers.set(worker_count)
            logger.debug(f"Active workers: {worker_count}")
        else:
            celery_workers.set(0)
            logger.warning("No active workers found")

        # Active tasks per worker
        active_tasks = inspect.active()
        if active_tasks:
            for worker, tasks in active_tasks.items():
                celery_tasks_active.labels(worker=worker).set(len(tasks))

        # Reserved tasks per worker
        reserved_tasks = inspect.reserved()
        if reserved_tasks:
            for worker, tasks in reserved_tasks.items():
                celery_tasks_reserved.labels(worker=worker).set(len(tasks))

        # Queue length (approximation from reserved + active)
        # Note: This is a simple approximation. For exact queue length,
        # you'd need to query Redis directly
        total_queue = 0
        if active_tasks:
            total_queue += sum(len(tasks) for tasks in active_tasks.values())
        if reserved_tasks:
            total_queue += sum(len(tasks) for tasks in reserved_tasks.values())

        celery_queue_length.labels(queue='celery').set(total_queue)
        logger.debug(f"Queue length: {total_queue}")

    except Exception as e:
        logger.error(f"Error collecting Celery metrics: {e}")

def main():
    """Main loop"""
    port = int(os.getenv('EXPORTER_PORT', 9808))
    scrape_interval = int(os.getenv('SCRAPE_INTERVAL', 15))

    logger.info(f"Starting Celery Prometheus Exporter on port {port}")
    logger.info(f"Scrape interval: {scrape_interval} seconds")
    logger.info(f"Redis URL: {REDIS_URL}")

    # Start Prometheus HTTP server
    start_http_server(port)
    logger.info(f"Metrics available at http://0.0.0.0:{port}/metrics")

    # Collect metrics periodically
    while True:
        try:
            collect_metrics()
        except Exception as e:
            logger.error(f"Error in metrics collection loop: {e}")

        time.sleep(scrape_interval)

if __name__ == '__main__':
    main()
