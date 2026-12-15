import uuid
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status

from app.api import projects as project_api
from app.api.deps import DB, CurrentUser
from app.api.repositories import writable_project
from app.api.schemas import (
    BuildOut,
    DeploymentOut,
    PipelineOut,
    PipelineSettingsIn,
    PipelineSettingsOut,
    RegistryToken,
    StartBuild,
    StartDeployment,
)
from app.models import Build, Deployment, PipelineSettings, User
from app.services import pipeline
from app.services import projects as project_service

router = APIRouter(prefix="/projects/{project_id}/pipeline", tags=["pipeline"])

NOT_CONFIGURED = HTTPException(
    status.HTTP_409_CONFLICT, "Save the pipeline settings for this project first"
)


def settings_out(row: PipelineSettings) -> PipelineSettingsOut:
    return PipelineSettingsOut(
        image_repo=row.image_repo,
        dockerfile=row.dockerfile,
        context_dir=row.context_dir,
        test_command=row.test_command,
        auto_build_branch=row.auto_build_branch,
        container_port=row.container_port,
        host_port=row.host_port,
        registry_username=row.registry_username,
        pushes_to_registry=pipeline.pushes_to_registry(row.image_repo),
        has_registry_token=row.registry_token_encrypted is not None,
        credentials_ok=pipeline.registry_credentials_ok(row),
    )


def build_out(build: Build, show_log: bool) -> BuildOut:
    return BuildOut(
        id=build.id,
        ref=build.ref,
        commit_sha=build.commit_sha,
        trigger=build.trigger,
        status=build.status,
        stage=build.stage,
        tests_ran=build.tests_ran,
        pushed=build.pushed,
        image_tag=build.image_tag,
        image_digest=build.image_digest,
        error=build.error,
        queued_at=build.queued_at,
        started_at=build.started_at,
        finished_at=build.finished_at,
        log=build.log if show_log else None,
    )


def deployment_out(dep: Deployment, show_log: bool) -> DeploymentOut:
    return DeploymentOut(
        id=dep.id,
        build_id=dep.build_id,
        kind=dep.kind,
        status=dep.status,
        is_current=dep.status == "succeeded" and dep.superseded_at is None,
        image=dep.build.image_digest or dep.build.image_tag,
        commit_sha=dep.build.commit_sha,
        ref=dep.build.ref,
        error=dep.error,
        queued_at=dep.queued_at,
        started_at=dep.started_at,
        finished_at=dep.finished_at,
        log=dep.log if show_log else None,
    )


def can_see_logs(user: User, project) -> bool:
    return project_service.can_modify(user, project)


@router.get("", response_model=PipelineOut)
def get_pipeline(project_id: uuid.UUID, user: CurrentUser, db: DB):
    project = project_api.load(db, project_id)
    row = pipeline.get_pipeline_settings(db, project_id)
    current = pipeline.current_deployment(db, project_id)
    return PipelineOut(
        settings=settings_out(row) if row else None,
        worker_online=pipeline.worker_online(),
        current_deployment=deployment_out(current, False) if current else None,
    )


@router.put("/settings", response_model=PipelineSettingsOut)
def save_settings(project_id: uuid.UUID, body: PipelineSettingsIn, user: CurrentUser, db: DB):
    project = writable_project(db, project_id, user)
    try:
        row = pipeline.save_settings(db, project, pipeline.SettingsInput(**body.model_dump()))
    except ValueError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(error)) from None
    except pipeline.PortInUse:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Another project already uses that host port"
        ) from None
    return settings_out(row)


@router.put("/registry-token", response_model=PipelineSettingsOut)
def set_registry_token(project_id: uuid.UUID, body: RegistryToken, user: CurrentUser, db: DB):
    """Replace the ghcr.io token, or send null to remove it. Never returned by any endpoint."""
    writable_project(db, project_id, user)
    row = pipeline.get_pipeline_settings(db, project_id)
    if row is None:
        raise NOT_CONFIGURED
    try:
        pipeline.set_registry_token(db, row, body.token)
    except pipeline.NotAllowed as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(error)) from None
    return settings_out(row)


# ---- builds -----------------------------------------------------------------


@router.post("/builds", response_model=BuildOut, status_code=status.HTTP_202_ACCEPTED)
def start_build(project_id: uuid.UUID, body: StartBuild, user: CurrentUser, db: DB):
    project = writable_project(db, project_id, user)
    try:
        build = pipeline.enqueue_build(db, project, body.ref, "manual", user.id)
    except pipeline.NotConfigured:
        raise NOT_CONFIGURED from None
    except pipeline.NoRepository:
        raise HTTPException(status.HTTP_409_CONFLICT, "Connect a repository first") from None
    except pipeline.Busy:
        raise HTTPException(status.HTTP_409_CONFLICT, "A build is already queued or running") from None
    except ValueError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(error)) from None
    return build_out(build, True)


@router.get("/builds", response_model=list[BuildOut])
def list_builds(
    project_id: uuid.UUID, _: CurrentUser, db: DB, limit: Annotated[int, Query(ge=1, le=100)] = 20
):
    project_api.load(db, project_id)
    # The list never carries logs; open one build to read its log.
    return [build_out(b, False) for b in pipeline.list_builds(db, project_id, limit)]


def _build(db: DB, project_id: uuid.UUID, build_id: uuid.UUID) -> Build:
    build = pipeline.get_build(db, project_id, build_id)
    if build is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Build not found")
    return build


@router.get("/builds/{build_id}", response_model=BuildOut)
def get_build(project_id: uuid.UUID, build_id: uuid.UUID, user: CurrentUser, db: DB):
    project = project_api.load(db, project_id)
    return build_out(_build(db, project_id, build_id), can_see_logs(user, project))


@router.post("/builds/{build_id}/cancel", response_model=BuildOut)
def cancel_build(project_id: uuid.UUID, build_id: uuid.UUID, user: CurrentUser, db: DB):
    writable_project(db, project_id, user)
    try:
        return build_out(pipeline.cancel_build(db, _build(db, project_id, build_id)), True)
    except pipeline.NotAllowed as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None


# ---- deployments --------------------------------------------------------------


def _deployment(db: DB, project_id: uuid.UUID, deployment_id: uuid.UUID) -> Deployment:
    deployment = pipeline.get_deployment(db, project_id, deployment_id)
    if deployment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Deployment not found")
    return deployment


@router.get("/deployments", response_model=list[DeploymentOut])
def list_deployments(
    project_id: uuid.UUID, _: CurrentUser, db: DB, limit: Annotated[int, Query(ge=1, le=100)] = 20
):
    project_api.load(db, project_id)
    return [deployment_out(d, False) for d in pipeline.list_deployments(db, project_id, limit)]


@router.get("/deployments/{deployment_id}", response_model=DeploymentOut)
def get_deployment(project_id: uuid.UUID, deployment_id: uuid.UUID, user: CurrentUser, db: DB):
    project = project_api.load(db, project_id)
    return deployment_out(_deployment(db, project_id, deployment_id), can_see_logs(user, project))


def _queue_failure(error: Exception) -> HTTPException:
    if isinstance(error, pipeline.NotConfigured):
        return NOT_CONFIGURED
    if isinstance(error, pipeline.Busy):
        return HTTPException(status.HTTP_409_CONFLICT, "A deployment is already queued or running")
    return HTTPException(status.HTTP_409_CONFLICT, str(error))


@router.post("/deployments", response_model=DeploymentOut, status_code=status.HTTP_202_ACCEPTED)
def deploy(project_id: uuid.UUID, body: StartDeployment, user: CurrentUser, db: DB):
    project = writable_project(db, project_id, user)
    build = _build(db, project_id, body.build_id)
    try:
        return deployment_out(pipeline.enqueue_deploy(db, project, build, user.id), True)
    except (pipeline.NotConfigured, pipeline.Busy, pipeline.NotAllowed) as error:
        raise _queue_failure(error) from None


@router.post(
    "/deployments/{deployment_id}/rollback",
    response_model=DeploymentOut,
    status_code=status.HTTP_202_ACCEPTED,
)
def rollback(project_id: uuid.UUID, deployment_id: uuid.UUID, user: CurrentUser, db: DB):
    """Deploys again the version that an earlier successful deployment ran."""
    project = writable_project(db, project_id, user)
    target = _deployment(db, project_id, deployment_id)
    try:
        return deployment_out(pipeline.enqueue_rollback(db, project, target, user.id), True)
    except (pipeline.NotConfigured, pipeline.Busy, pipeline.NotAllowed) as error:
        raise _queue_failure(error) from None
