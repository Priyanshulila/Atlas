import hmac
import time

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.api import audit as audit_api
from app.api import (
    auth, cloud, containers, health, iac, monitoring, pipeline, projects, repositories, scans, users, webhooks,
)
from app.core.config import get_settings
from app.core.logging import configure_logging
from starlette.concurrency import run_in_threadpool

from app.services import audit, metrics
from app.services.db import get_db

_bearer = HTTPBearer(auto_error=False)


def create_app() -> FastAPI:
    configure_logging(get_settings().log_level)
    app = FastAPI(title="ATLAS API", version="1.0.0")

    @app.middleware("http")
    async def measure(request: Request, call_next):
        started = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        finally:
            route = request.scope.get("route")
            metrics.http.observe(
                request.method, getattr(route, "path", "unmatched"), status_code, time.perf_counter() - started
            )

    @app.middleware("http")
    async def record_changes(request: Request, call_next):
        response = await call_next(request)
        path = request.url.path
        if request.method in audit.MUTATING and path.startswith("/api/v1/"):
            route = request.scope.get("route")
            await run_in_threadpool(
                audit.record_request,
                request.headers.get("authorization"),
                request.method,
                getattr(route, "path", path.removeprefix("/api/v1")),
                request.scope.get("path_params") or {},
                response.status_code,
                request.client.host if request.client else None,
            )
        return response

    for module in (health, auth, users, projects, repositories, pipeline, containers, iac, cloud, monitoring, audit_api, scans, webhooks):
        app.include_router(module.router, prefix="/api/v1")

    @app.get("/metrics", include_in_schema=False)
    def prometheus_metrics(
        credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
        db: Session = Depends(get_db),
    ):
        token = get_settings().metrics_token.get_secret_value()
        if not token:  # off unless a token is configured
            raise HTTPException(404)
        if credentials is None or not hmac.compare_digest(credentials.credentials, token):
            raise HTTPException(401, "Not authenticated", headers={"WWW-Authenticate": "Bearer"})
        return Response(metrics.collect(db), media_type="text/plain; version=0.0.4; charset=utf-8")

    return app


app = create_app()
