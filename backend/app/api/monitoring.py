"""Monitoring status, alerts and logs (Phase 8). Read only; everything comes from the optional
Prometheus / Alertmanager / Loki / Grafana containers (docker compose profile ``monitoring``)."""

import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Annotated

import httpx
from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel

from app.api import projects as project_api
from app.api.deps import CurrentUser
from app.core.config import get_settings
from app.models import Role

router = APIRouter(tags=["monitoring"])

TIMEOUT = 2.0
SERVICE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,60}$")
LOG_WINDOW_SECONDS = 3600
MAX_LOG_LINES = 500
MAX_LINE_CHARS = 2000


class Component(BaseModel):
    name: str
    up: bool


class Alert(BaseModel):
    name: str
    severity: str | None
    state: str
    summary: str | None
    active_since: str | None


class MonitoringOut(BaseModel):
    components: list[Component]
    running: bool  # at least Prometheus answers
    grafana_port: int
    alerts: list[Alert]


class LogLine(BaseModel):
    time: str  # nanosecond epoch as sent by Loki
    line: str


class LogsOut(BaseModel):
    services: list[str]
    lines: list[LogLine]


def _get(url: str, params: dict | None = None) -> httpx.Response:
    return httpx.get(url, params=params, timeout=TIMEOUT)


def _up(url: str) -> bool:
    try:
        return _get(url).status_code == 200
    except httpx.HTTPError:
        return False


@router.get("/monitoring", response_model=MonitoringOut)
def get_monitoring(_: CurrentUser):
    s = get_settings()
    probes = {
        "Prometheus": f"{s.prometheus_url}/-/ready",
        "Alertmanager": f"{s.alertmanager_url}/-/ready",
        "Loki": f"{s.loki_url}/ready",
        "Grafana": f"{s.grafana_url}/api/health",
    }
    # In parallel: looking up a service that is not running takes a few seconds each.
    with ThreadPoolExecutor(len(probes)) as pool:
        components = [Component(name=n, up=up) for n, up in zip(probes, pool.map(_up, probes.values()), strict=True)]
    alerts: list[Alert] = []
    if components[0].up:
        try:
            for item in _get(f"{s.prometheus_url}/api/v1/alerts").json()["data"]["alerts"]:
                labels, notes = item.get("labels", {}), item.get("annotations", {})
                alerts.append(
                    Alert(
                        name=labels.get("alertname", "unknown"),
                        severity=labels.get("severity"),
                        state=item.get("state", "unknown"),
                        summary=notes.get("summary"),
                        active_since=item.get("activeAt"),
                    )
                )
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            pass
    alerts.sort(key=lambda a: (a.state != "firing", a.name))
    return MonitoringOut(components=components, running=components[0].up, grafana_port=s.grafana_port, alerts=alerts)


@router.get("/monitoring/logs", response_model=LogsOut)
def get_logs(
    user: CurrentUser,
    service: Annotated[str | None, Query(max_length=61)] = None,
    contains: Annotated[str | None, Query(max_length=100)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LOG_LINES)] = 200,
):
    """Recent log lines of ATLAS's own containers. Administrators only: logs can hold anything a
    service printed. The text filter runs here, so nothing user-typed ever reaches Loki's query language."""
    if user.role != Role.ADMIN:
        raise project_api.FORBIDDEN
    if service is not None and not SERVICE.match(service):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown service name.")
    base = get_settings().loki_url
    unavailable = HTTPException(
        status.HTTP_409_CONFLICT, "Loki is not running. Start monitoring with scripts/monitoring (see docs/MONITORING.md)."
    )
    try:
        values = _get(f"{base}/loki/api/v1/label/service/values").json().get("data", [])
        services = sorted(v for v in values if isinstance(v, str))
        selector = f'{{service="{service}"}}' if service else '{service=~".+"}'
        now = time.time_ns()
        response = _get(
            f"{base}/loki/api/v1/query_range",
            {
                "query": selector,
                "limit": MAX_LOG_LINES * 2 if contains else limit,
                "direction": "backward",
                "start": now - LOG_WINDOW_SECONDS * 1_000_000_000,
                "end": now,
            },
        )
        response.raise_for_status()
        streams = response.json()["data"]["result"]
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        raise unavailable from None
    needle = contains.lower() if contains else None
    lines = [
        LogLine(time=stamp, line=text.rstrip("\n")[:MAX_LINE_CHARS])
        for stream in streams
        for stamp, text in stream.get("values", [])
        if needle is None or needle in text.lower()
    ]
    lines.sort(key=lambda entry: int(entry.time), reverse=True)
    return LogsOut(services=services, lines=lines[:limit])
