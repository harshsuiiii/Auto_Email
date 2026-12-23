"""Liveness and database check, used by the hosting platform. Needs no login."""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.alerts import worker_is_alive
from app.api.deps import DbDep, SettingsDep

logger = logging.getLogger(__name__)

router = APIRouter(tags=["health"])


@router.get("/health")
def health(db: DbDep) -> dict[str, str]:
    """200 when the API can reach its database."""
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        logger.error("health check failed: %s", type(exc).__name__)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable") from exc
    return {"status": "ok"}


@router.get("/health/worker")
def worker_health(db: DbDep, settings: SettingsDep) -> dict[str, str]:
    """503 when the background worker has gone quiet. Meant for an uptime monitor."""
    if not worker_is_alive(db, settings):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "worker is not running")
    return {"status": "ok"}
