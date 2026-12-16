"""Celery application skeleton (PRD V1.1 sections 6.1, 13 Day 3).

Broker + result backend are Redis. The worker runs as its own
docker-compose service (`worker`), sharing only the network with
the API service. No task logic lives here; see tasks.py.
"""

from celery import Celery

from app.core.config import get_settings

settings = get_settings()

celery_app = Celery(
    "finagent",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["app.worker.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="Asia/Shanghai",
    enable_utc=True,
    task_time_limit=600,  # hard limit: a stuck task must not hang forever
    task_soft_time_limit=540,
    worker_prefetch_multiplier=1,
)
