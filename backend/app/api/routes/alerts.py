"""Problems that need the operator's attention."""

from __future__ import annotations

from fastapi import APIRouter

from app.alerts import current_alerts
from app.api.deps import DbDep, SettingsDep, UserDep
from app.schemas.api import AlertOut

router = APIRouter(prefix="/alerts", tags=["alerts"])


@router.get("")
def alerts(_: UserDep, db: DbDep, settings: SettingsDep) -> list[AlertOut]:
    """Everything that is wrong right now; empty when all is well."""
    return [
        AlertOut(kind=alert.kind, message=alert.message, since=alert.since)
        for alert in current_alerts(db, settings)
    ]
