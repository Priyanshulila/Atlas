"""Container inventory and start/stop commands.

The API container has no Docker access. The worker, which already holds the Docker socket for
builds, publishes a snapshot of the host's containers to Redis every few seconds and carries out
queued start/stop commands for containers that ATLAS deployed. This module holds the pieces that
need no Docker: parsing the snapshot, reading it, and queueing commands.
"""

import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import ContainerCommand, Deployment, Project
from app.services import clients, pipeline

SNAPSHOT_KEY = "atlas:containers"
SNAPSHOT_TTL_SECONDS = 30
STALE_AFTER_SECONDS = 20

# Tab-separated so names and statuses with spaces or commas stay in one piece. Only fields that
# are safe to show: no environment, no command line (both can contain secrets).
PS_FORMAT = (
    "{{.ID}}\t{{.Names}}\t{{.Image}}\t{{.State}}\t{{.Status}}\t{{.Ports}}\t{{.CreatedAt}}"
    '\t{{.Label "atlas.managed"}}\t{{.Label "atlas.project"}}\t{{.Label "com.docker.compose.project"}}'
    '\t{{.Label "atlas.cloud"}}'
)
STATS_FORMAT = "{{.ID}}\t{{.CPUPerc}}\t{{.MemUsage}}"

_UNITS = {
    "b": 1,
    "kb": 1000, "mb": 1000**2, "gb": 1000**3, "tb": 1000**4,
    "kib": 1024, "mib": 1024**2, "gib": 1024**3, "tib": 1024**4,
}
_SIZE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([A-Za-z]+)\s*$")


class Unavailable(Exception):
    """There is no recent snapshot: the worker is not running or Docker does not answer."""


class Busy(Exception):
    pass


class NotAllowed(Exception):
    """Valid request, wrong state. The message is safe to show."""


# ---- parsing (used by the worker) ----------------------------------------------


def parse_size(value: str) -> int | None:
    match = _SIZE.match(value)
    if not match or match.group(2).lower() not in _UNITS:
        return None
    return int(float(match.group(1)) * _UNITS[match.group(2).lower()])


def parse_percent(value: str) -> float | None:
    try:
        return float(value.strip().removesuffix("%"))
    except ValueError:
        return None


def _project_id(value: str) -> str | None:
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return None


def parse_ps(output: str) -> list[dict[str, Any]]:
    rows = []
    for line in output.splitlines():
        parts = line.split("\t")
        if len(parts) != 11:
            continue
        ident, name, image, state, status, ports, created, managed, project, compose, cloud = parts
        rows.append(
            {
                "id": ident,
                "name": name.split(",")[0],
                "image": image,
                "state": state,
                "status": status,
                "ports": ports,
                "created": created,
                "managed": managed == "true",
                "project_id": _project_id(project) if managed == "true" else None,
                "compose_project": compose or None,
                "cloud": cloud if cloud in ("aws", "gcp", "azure", "k8s") else None,
                "cpu_percent": None,
                "memory_bytes": None,
                "memory_limit_bytes": None,
            }
        )
    return rows


def parse_stats(output: str) -> dict[str, tuple[float | None, int | None, int | None]]:
    stats = {}
    for line in output.splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        ident, cpu, memory = parts
        used, _, limit = memory.partition("/")
        stats[ident] = (parse_percent(cpu), parse_size(used), parse_size(limit))
    return stats


def build_snapshot(ps_output: str, stats_output: str, now: datetime | None = None) -> dict[str, Any]:
    containers = parse_ps(ps_output)
    stats = parse_stats(stats_output)
    for container in containers:
        if container["state"] == "running" and container["id"] in stats:
            cpu, used, limit = stats[container["id"]]
            container["cpu_percent"], container["memory_bytes"], container["memory_limit_bytes"] = cpu, used, limit
    containers.sort(key=lambda c: (not c["managed"], c["name"]))
    return {"taken_at": (now or datetime.now(UTC)).isoformat(), "containers": containers}


def publish(snapshot: dict[str, Any]) -> None:
    clients.get_redis().set(SNAPSHOT_KEY, json.dumps(snapshot), ex=SNAPSHOT_TTL_SECONDS)


# ---- reading (used by the API) --------------------------------------------------


def read_snapshot() -> dict[str, Any]:
    """Returns the snapshot plus its age in seconds. Raises Unavailable if missing or stale."""
    try:
        raw = clients.get_redis().get(SNAPSHOT_KEY)
    except Exception as error:  # noqa: BLE001
        raise Unavailable from error
    if raw is None:
        raise Unavailable
    snapshot = json.loads(raw)
    age = (datetime.now(UTC) - datetime.fromisoformat(snapshot["taken_at"])).total_seconds()
    if age > STALE_AFTER_SECONDS:
        raise Unavailable
    snapshot["age_seconds"] = max(0, round(age))
    return snapshot


def find_for_project(snapshot: dict[str, Any], project_id: uuid.UUID) -> dict[str, Any] | None:
    """Only a container that carries ATLAS's labels *and* the expected name counts."""
    name = pipeline.container_name(project_id)
    for container in snapshot["containers"]:
        if container["managed"] and container["project_id"] == str(project_id) and container["name"] == name:
            return container
    return None


# ---- commands ---------------------------------------------------------------------


def enqueue(
    db: Session, project: Project, action: str, user_id: uuid.UUID, snapshot: dict[str, Any]
) -> ContainerCommand:
    if action not in ("start", "stop"):
        raise NotAllowed("Unknown action.")
    if db.scalar(
        select(Deployment.id).where(
            Deployment.project_id == project.id, Deployment.status.in_(("queued", "running"))
        )
    ):
        raise Busy
    container = find_for_project(snapshot, project.id)
    if container is None:
        raise NotAllowed("There is no container for this project. Deploy a build first.")
    running = container["state"] == "running"
    if action == "start" and running:
        raise NotAllowed("The container is already running.")
    if action == "stop" and not running:
        raise NotAllowed("The container is not running.")
    command = ContainerCommand(project_id=project.id, action=action, requested_by=user_id)
    db.add(command)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise Busy from error
    return command


def pending_command(db: Session, project_id: uuid.UUID) -> ContainerCommand | None:
    return db.scalar(
        select(ContainerCommand)
        .where(
            ContainerCommand.project_id == project_id,
            ContainerCommand.status.in_(("queued", "running")),
        )
        .limit(1)
    )


def last_command(db: Session, project_id: uuid.UUID) -> ContainerCommand | None:
    return db.scalar(
        select(ContainerCommand)
        .where(ContainerCommand.project_id == project_id)
        .order_by(ContainerCommand.queued_at.desc())
        .limit(1)
    )
