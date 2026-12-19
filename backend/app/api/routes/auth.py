"""Login, logout and the current session."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response, status

from app.api.deps import DbDep, SettingsDep, UserDep
from app.audit.logger import EventType, record_event
from app.db.enums import AuditActor
from app.schemas.api import LoginRequest, SessionOut
from app.security.auth import SESSION_COOKIE, create_session, login_blocked, verify_login

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login")
def login(
    body: LoginRequest, request: Request, response: Response, db: DbDep, settings: SettingsDep
) -> SessionOut:
    """Check the credentials and set the session cookie."""
    client_ip = request.client.host if request.client else "unknown"
    if login_blocked(db, client_ip, settings):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "too many failed attempts, try again later",
            headers={"Retry-After": str(settings.login_rate_limit_window_seconds)},
        )
    accepted = verify_login(body.username, body.password, settings)
    record_event(
        db,
        actor=AuditActor.USER,
        event_type=EventType.AUTH_LOGIN if accepted else EventType.AUTH_LOGIN_FAILED,
        details={"ip": client_ip},
    )
    db.commit()
    if not accepted:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "wrong username or password")
    token, session = create_session(settings.admin_username, settings)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.session_max_age_seconds,
        httponly=True,
        secure=not settings.is_dev,
        samesite="strict",
        path="/",
    )
    return SessionOut(username=session.username, csrf_token=session.csrf_token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(user: UserDep, response: Response, db: DbDep) -> None:
    """Clear the session cookie."""
    record_event(
        db,
        actor=AuditActor.USER,
        event_type=EventType.AUTH_LOGOUT,
        details={"username": user.username},
    )
    db.commit()
    response.delete_cookie(SESSION_COOKIE, path="/")


@router.get("/me")
def me(user: UserDep) -> SessionOut:
    """The signed-in user and their CSRF token."""
    return SessionOut(username=user.username, csrf_token=user.csrf_token)
