import uuid
from typing import Literal

from fastapi import APIRouter, HTTPException, status

from app.api import projects as project_api
from app.api.deps import DB, CurrentUser
from app.api.repositories import writable_project
from app.api.schemas import ContainerCommandOut, ContainerList, ProjectContainer
from app.models import ContainerCommand, Role
from app.services import containers

router = APIRouter(tags=["containers"])

UNAVAILABLE = HTTPException(
    status.HTTP_409_CONFLICT,
    "The build worker is not running, so container data is not available. "
    "Start it with scripts/worker (see docs/CICD.md).",
)


def command_out(command: ContainerCommand | None) -> ContainerCommandOut | None:
    if command is None:
        return None
    return ContainerCommandOut(
        id=command.id,
        action=command.action,
        status=command.status,
        error=command.error,
        queued_at=command.queued_at,
        finished_at=command.finished_at,
    )


@router.get("/containers", response_model=ContainerList)
def list_containers(user: CurrentUser):
    """Every container on this computer's Docker. Administrators only: it shows more than ATLAS owns."""
    if user.role != Role.ADMIN:
        raise project_api.FORBIDDEN
    try:
        snapshot = containers.read_snapshot()
    except containers.Unavailable:
        return ContainerList(available=False, age_seconds=None, containers=[])
    return ContainerList(
        available=True, age_seconds=snapshot["age_seconds"], containers=snapshot["containers"]
    )


@router.get("/projects/{project_id}/container", response_model=ProjectContainer)
def project_container(project_id: uuid.UUID, _: CurrentUser, db: DB):
    project_api.load(db, project_id)
    try:
        snapshot = containers.read_snapshot()
        found = containers.find_for_project(snapshot, project_id)
        available = True
    except containers.Unavailable:
        found, available = None, False
    return ProjectContainer(
        available=available,
        container=found,
        pending=command_out(containers.pending_command(db, project_id)),
        last=command_out(containers.last_command(db, project_id)),
    )


@router.post(
    "/projects/{project_id}/container/{action}",
    response_model=ContainerCommandOut,
    status_code=status.HTTP_202_ACCEPTED,
)
def control_container(
    project_id: uuid.UUID, action: Literal["start", "stop"], user: CurrentUser, db: DB
):
    """Starts or stops the container ATLAS deployed for this project, and nothing else."""
    project = writable_project(db, project_id, user)
    try:
        snapshot = containers.read_snapshot()
    except containers.Unavailable:
        raise UNAVAILABLE from None
    try:
        return command_out(containers.enqueue(db, project, action, user.id, snapshot))
    except containers.Busy:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Another action or a deployment is already in progress"
        ) from None
    except containers.NotAllowed as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
