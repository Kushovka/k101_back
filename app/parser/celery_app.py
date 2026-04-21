from celery import Celery
import os

CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", os.getenv("REDIS_URL", "redis://redis:6379/0"))
CELERY_RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", CELERY_BROKER_URL)

celery_app = Celery(
    "parser_worker",
    broker=CELERY_BROKER_URL,
    backend=CELERY_RESULT_BACKEND,
)

celery_app.autodiscover_tasks([
    "parser_service.worker.tasks"
])

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,

    # Task acknowledgment and retry settings
    task_acks_late=True,  # Acknowledge task AFTER it completes, not when picked up
    task_reject_on_worker_lost=True,  # Return task to queue if worker dies
    worker_prefetch_multiplier=1,  # Take only 1 task at a time (safer for long tasks)

    # Result backend settings
    result_expires=3600,  # Keep results for 1 hour (in seconds)

    # Worker settings for graceful shutdown
    worker_max_tasks_per_child=10,       # Restart worker after 10 tasks (prevent memory leaks)
    worker_max_memory_per_child=3000000, # Restart if RSS exceeds ~3 GB (in KB)
)
