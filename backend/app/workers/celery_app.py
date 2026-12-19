"""Celery application and beat schedule."""

from __future__ import annotations

from celery import Celery
from celery.schedules import crontab

from app.config import get_settings

settings = get_settings()

celery_app = Celery("mailpilot", broker=settings.redis_url, include=["app.workers.tasks"])
celery_app.conf.update(
    task_ignore_result=True,
    # A task lost with its worker is delivered again; every task is safe to repeat.
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    timezone="UTC",
    beat_schedule={
        "poll-inbox": {
            "task": "mailpilot.poll_inbox",
            "schedule": settings.poll_interval_seconds,
            # Drop polls that waited longer than one interval instead of piling them up.
            "options": {"expires": settings.poll_interval_seconds},
        },
        "sweep": {
            "task": "mailpilot.sweep",
            "schedule": 60,
            "options": {"expires": 60},
        },
        "purge-old-bodies": {
            "task": "mailpilot.purge_old_bodies",
            "schedule": crontab(hour=3, minute=0),
        },
    },
)
