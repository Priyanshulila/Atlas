from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel

from app.services.health import Check, get_checks, run_checks

router = APIRouter(prefix="/health", tags=["health"])


class Liveness(BaseModel):
    status: Literal["ok"]


class ServiceHealth(BaseModel):
    status: Literal["up", "down"]
    latency_ms: float


class Readiness(BaseModel):
    status: Literal["ok", "degraded"]
    services: dict[str, ServiceHealth]


@router.get("/live", response_model=Liveness)
def live() -> Liveness:
    """The API process is running."""
    return Liveness(status="ok")


@router.get("/ready", response_model=Readiness, responses={503: {"model": Readiness}})
def ready(
    response: Response,
    checks: Annotated[dict[str, Check], Depends(get_checks)],
) -> Readiness:
    """PostgreSQL, Redis and MinIO are all reachable."""
    services = run_checks(checks)
    healthy = all(result["status"] == "up" for result in services.values())
    if not healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return Readiness(status="ok" if healthy else "degraded", services=services)
