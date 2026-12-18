"""Prometheus metrics (Phase 8), written by hand in the text exposition format.

No client library: the format is small, and this keeps the API image free of one more dependency.
Request counters live in this process only; everything else is read when Prometheus scrapes.
"""

import threading
from collections import defaultdict
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Build, ContainerCommand, Deployment, IacRun, Project, User
from app.services import clients, containers, kube, pipeline
from app.services.health import get_checks, run_checks

BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)
MAX_CONTAINERS = 200
JOB_MODELS = {"builds": Build, "deployments": Deployment, "iac_runs": IacRun, "container_commands": ContainerCommand}
STATUSES = ("queued", "running", "succeeded", "failed")


def esc(value: object) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def labels(**values: object) -> str:
    return "{" + ",".join(f'{k}="{esc(v)}"' for k, v in values.items()) + "}" if values else ""


class HttpMetrics:
    """Request counts and latency per route template. The route is the template, never the real
    URL, so ids and tokens in paths cannot create new series."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._requests: dict[tuple[str, str, str], int] = defaultdict(int)
        self._buckets: dict[str, list[int]] = defaultdict(lambda: [0] * len(BUCKETS))
        self._sum: dict[str, float] = defaultdict(float)
        self._count: dict[str, int] = defaultdict(int)

    def observe(self, method: str, route: str, status: int, seconds: float) -> None:
        with self._lock:
            self._requests[(method, route, f"{status // 100}xx")] += 1
            self._sum[route] += seconds
            self._count[route] += 1
            for index, bound in enumerate(BUCKETS):
                if seconds <= bound:
                    self._buckets[route][index] += 1

    def render(self) -> list[str]:
        out = ["# HELP atlas_http_requests_total HTTP requests by route template and status class.",
               "# TYPE atlas_http_requests_total counter"]
        with self._lock:
            for (method, route, klass), n in sorted(self._requests.items()):
                out.append(f"atlas_http_requests_total{labels(method=method, route=route, status_class=klass)} {n}")
            out += ["# HELP atlas_http_request_duration_seconds Request latency by route template.",
                    "# TYPE atlas_http_request_duration_seconds histogram"]
            for route in sorted(self._count):
                for bound, n in zip(BUCKETS, self._buckets[route], strict=True):
                    out.append(f"atlas_http_request_duration_seconds_bucket{labels(route=route, le=bound)} {n}")
                out.append(f"atlas_http_request_duration_seconds_bucket{labels(route=route, le='+Inf')} {self._count[route]}")
                out.append(f"atlas_http_request_duration_seconds_sum{labels(route=route)} {self._sum[route]:.6f}")
                out.append(f"atlas_http_request_duration_seconds_count{labels(route=route)} {self._count[route]}")
        return out


http = HttpMetrics()


def _gauge(out: list[str], name: str, help_text: str) -> None:
    out += [f"# HELP {name} {help_text}", f"# TYPE {name} gauge"]


def collect(db: Session) -> str:
    """The whole /metrics document."""
    out = http.render()

    _gauge(out, "atlas_dependency_up", "1 if PostgreSQL, Redis or MinIO answered the readiness check.")
    try:
        results = run_checks(get_checks())
    except Exception:  # noqa: BLE001
        results = {}
    for name, result in sorted(results.items()):
        out.append(f"atlas_dependency_up{labels(name=name)} {1 if result['status'] == 'up' else 0}")

    # A dependency that failed its check is not queried again: its client could retry for a long
    # time and the scrape would time out, which would hide the very failure being reported.
    postgres_ok = results.get("postgres", {}).get("status") == "up"
    redis_ok = results.get("redis", {}).get("status") == "up"

    queued = 0
    _gauge(out, "atlas_jobs", "Jobs by kind and status, from the database.")
    try:
        if not postgres_ok:
            raise RuntimeError("postgres is down")
        for kind, model in JOB_MODELS.items():
            counts = dict(db.execute(select(model.status, func.count()).group_by(model.status)).all())
            for status in STATUSES:
                out.append(f"atlas_jobs{labels(kind=kind, status=status)} {counts.get(status, 0)}")
            queued += counts.get("queued", 0)
        _gauge(out, "atlas_users", "Registered users.")
        out.append(f"atlas_users {db.scalar(select(func.count()).select_from(User)) or 0}")
        _gauge(out, "atlas_projects", "Projects.")
        out.append(f"atlas_projects {db.scalar(select(func.count()).select_from(Project)) or 0}")
    except Exception:  # noqa: BLE001 - the database being down is itself reported above
        db.rollback()
    _gauge(out, "atlas_queue_depth", "Jobs waiting for the worker.")
    out.append(f"atlas_queue_depth {queued}")

    worker_up = 0
    try:
        worker_up = 1 if redis_ok and clients.get_redis().exists(pipeline.HEARTBEAT_KEY) else 0
    except Exception:  # noqa: BLE001
        pass
    _gauge(out, "atlas_worker_up", "1 if the build worker's heartbeat is fresh.")
    out.append(f"atlas_worker_up {worker_up}")

    _gauge(out, "atlas_container_running", "1 if the container is running (from the worker's snapshot).")
    cpu, memory = [], []
    try:
        if not redis_ok:
            raise RuntimeError("redis is down")
        snapshot: dict[str, Any] = containers.read_snapshot()
        for item in snapshot["containers"][:MAX_CONTAINERS]:
            name = item["name"]
            out.append(f"atlas_container_running{labels(name=name)} {1 if item['state'] == 'running' else 0}")
            if item.get("cpu_percent") is not None:
                cpu.append(f"atlas_container_cpu_percent{labels(name=name)} {item['cpu_percent']}")
            if item.get("memory_bytes") is not None:
                memory.append(f"atlas_container_memory_bytes{labels(name=name)} {item['memory_bytes']}")
    except Exception:  # noqa: BLE001 - no worker, or Redis down: /metrics must still answer
        pass
    _gauge(out, "atlas_container_cpu_percent", "Container CPU use in percent of one core.")
    out += cpu
    _gauge(out, "atlas_container_memory_bytes", "Container memory use in bytes.")
    out += memory

    _gauge(out, "atlas_cluster_up", "1 if the local Kubernetes cluster is running (from the worker's snapshot).")
    out.append(f"atlas_cluster_up {1 if redis_ok and kube.read() else 0}")
    return "\n".join(out) + "\n"
