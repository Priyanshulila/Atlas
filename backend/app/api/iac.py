import uuid
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select

from app.api import projects as project_api
from app.api.deps import DB, CurrentUser
from app.api.repositories import writable_project
from app.api.schemas import (
    IacOut,
    IacRunOut,
    IacTargetIn,
    IacTargetOut,
    StartApply,
    StartPlan,
)
from app.models import IacRun, IacTarget, Repository, User
from app.services import iac, pipeline
from app.services import projects as project_service

router = APIRouter(prefix="/projects/{project_id}/iac", tags=["infrastructure"])


def run_out(db: DB, run: IacRun, show_private: bool, show_log: bool) -> IacRunOut:
    return IacRunOut(
        id=run.id,
        target_id=run.target_id,
        action=run.action,
        destroy=run.destroy,
        ref=run.ref,
        commit_sha=run.commit_sha,
        plan_run_id=run.plan_run_id,
        status=run.status,
        has_changes=run.has_changes,
        summary=run.summary,
        plan_digest=run.plan_digest if show_private else None,
        approvable=iac.approvable(db, run),
        error=run.error,
        queued_at=run.queued_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
        log=run.log if show_log else None,
    )


def target_out(db: DB, target: IacTarget) -> IacTargetOut:
    return IacTargetOut(
        id=target.id,
        name=target.name,
        tool=target.tool,
        directory=target.directory,
        playbook=target.playbook,
        inventory=target.inventory,
        environment=target.environment,
        has_state=iac.has_state(db, target.id),
        busy=iac.active_run(db, target.id) is not None,
    )


def _can(user: User, project) -> bool:
    return project_service.can_modify(user, project)


def _target(db: DB, project_id: uuid.UUID, target_id: uuid.UUID) -> IacTarget:
    target = iac.get_target(db, project_id, target_id)
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Target not found")
    return target


@router.get("", response_model=IacOut)
def overview(project_id: uuid.UUID, user: CurrentUser, db: DB):
    project = project_api.load(db, project_id)
    private = _can(user, project)
    runs = iac.list_runs(db, project_id, 20)
    return IacOut(
        worker_online=pipeline.worker_online(),
        has_repository=db.scalar(select(Repository.id).where(Repository.project_id == project_id)) is not None,
        targets=[target_out(db, t) for t in iac.list_targets(db, project_id)],
        # Lists never carry logs; open one run to read its log.
        runs=[run_out(db, r, private, False) for r in runs],
    )


# ---- targets -------------------------------------------------------------------------


@router.post("/targets", response_model=IacTargetOut, status_code=status.HTTP_201_CREATED)
def create_target(project_id: uuid.UUID, body: IacTargetIn, user: CurrentUser, db: DB):
    project = writable_project(db, project_id, user)
    try:
        return target_out(db, iac.create_target(db, project, iac.TargetInput(**body.model_dump())))
    except ValueError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(error)) from None
    except iac.NotAllowed as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None


@router.put("/targets/{target_id}", response_model=IacTargetOut)
def update_target(project_id: uuid.UUID, target_id: uuid.UUID, body: IacTargetIn, user: CurrentUser, db: DB):
    writable_project(db, project_id, user)
    target = _target(db, project_id, target_id)
    try:
        return target_out(db, iac.update_target(db, target, iac.TargetInput(**body.model_dump())))
    except ValueError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(error)) from None
    except iac.NotAllowed as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None


@router.delete("/targets/{target_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_target(
    project_id: uuid.UUID,
    target_id: uuid.UUID,
    user: CurrentUser,
    db: DB,
    discard_state: Annotated[bool, Query()] = False,
):
    writable_project(db, project_id, user)
    target = _target(db, project_id, target_id)
    try:
        iac.delete_target(db, target, discard_state)
    except iac.NotAllowed as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None


# ---- runs ----------------------------------------------------------------------------


@router.post("/targets/{target_id}/plan", response_model=IacRunOut, status_code=status.HTTP_202_ACCEPTED)
def start_plan(project_id: uuid.UUID, target_id: uuid.UUID, body: StartPlan, user: CurrentUser, db: DB):
    """Plan only: nothing is changed. The result must be reviewed and approved before an apply."""
    project = writable_project(db, project_id, user)
    target = _target(db, project_id, target_id)
    try:
        run = iac.enqueue_plan(db, project, target, body.ref, body.destroy, user.id)
    except iac.NoRepository:
        raise HTTPException(status.HTTP_409_CONFLICT, "Connect a repository first") from None
    except iac.Busy:
        raise HTTPException(status.HTTP_409_CONFLICT, "This target already has a run in progress") from None
    except iac.NotAllowed as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
    except ValueError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(error)) from None
    return run_out(db, run, True, True)


@router.post("/targets/{target_id}/apply", response_model=IacRunOut, status_code=status.HTTP_202_ACCEPTED)
def start_apply(project_id: uuid.UUID, target_id: uuid.UUID, body: StartApply, user: CurrentUser, db: DB):
    """Apply a reviewed plan. The caller must send back the plan's digest: that is the approval."""
    project = writable_project(db, project_id, user)
    target = _target(db, project_id, target_id)
    try:
        run = iac.enqueue_apply(db, project, target, body.plan_id, body.plan_digest, body.confirm_name, user.id)
    except iac.Busy:
        raise HTTPException(status.HTTP_409_CONFLICT, "This target already has a run in progress") from None
    except iac.NotAllowed as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
    return run_out(db, run, True, True)


@router.get("/runs/{run_id}", response_model=IacRunOut)
def get_run(project_id: uuid.UUID, run_id: uuid.UUID, user: CurrentUser, db: DB):
    project = project_api.load(db, project_id)
    run = iac.get_run(db, project_id, run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Run not found")
    allowed = _can(user, project)
    return run_out(db, run, allowed, allowed)
