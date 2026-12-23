"""FastAPI application factory."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import actions, alerts, audit, auth, emails, health, metrics
from app.api.routes import settings as settings_routes
from app.config import Settings, get_settings
from app.errors import NotFoundError
from app.executors.base import ExecutorError
from app.executors.service import ActionStateError
from app.pipeline.review import InvalidEditError
from app.policy.models import known_senders_for, rules_for
from app.schemas.actions import DestinationChangedError
from app.security.auth import CSRF_HEADER, check_auth_config

_SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the FastAPI app. OpenAPI docs are only exposed in dev.

    Refuses to start with unsafe login settings or an invalid policy file.
    """
    settings = settings or get_settings()
    logging.basicConfig(level=settings.log_level)
    check_auth_config(settings)
    rules_for(settings)
    known_senders_for(settings)

    app = FastAPI(
        title="MailPilot API",
        version="0.1.0",
        docs_url="/docs" if settings.is_dev else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.is_dev else None,
    )
    for module in (health, auth, alerts, actions, emails, audit, metrics, settings_routes):
        app.include_router(module.router)
    _add_error_handlers(app)

    @app.middleware("http")
    async def security_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        for name, value in _SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", CSRF_HEADER],
    )
    return app


def _add_error_handlers(app: FastAPI) -> None:
    def reply(code: int, detail: object) -> JSONResponse:
        return JSONResponse({"detail": detail}, status_code=code)

    @app.exception_handler(NotFoundError)
    def not_found(_: Request, exc: NotFoundError) -> JSONResponse:
        return reply(status.HTTP_404_NOT_FOUND, str(exc))

    @app.exception_handler(ActionStateError)
    def wrong_state(_: Request, exc: ActionStateError) -> JSONResponse:
        return reply(status.HTTP_409_CONFLICT, str(exc))

    @app.exception_handler(DestinationChangedError)
    def destination_changed(_: Request, exc: DestinationChangedError) -> JSONResponse:
        return reply(422, str(exc))

    @app.exception_handler(InvalidEditError)
    def invalid_edit(_: Request, exc: InvalidEditError) -> JSONResponse:
        return reply(422, exc.problems)

    @app.exception_handler(ExecutorError)
    def executor_failed(_: Request, exc: ExecutorError) -> JSONResponse:
        return reply(status.HTTP_502_BAD_GATEWAY, str(exc))


app = create_app()
