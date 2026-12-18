import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, StringConstraints
from sqlalchemy import select

from app.api import projects as project_api
from app.api.deps import DB, CurrentUser
from app.api.repositories import writable_project
from app.models import Repository, ScanRun
from app.services import pipeline, scans

router = APIRouter(prefix="/projects/{project_id}/scans", tags=["security"])


class StartScan(BaseModel):
    kind: Literal["secrets", "dependencies", "image"]
    ref: Annotated[str, StringConstraints(max_length=250)] | None = None
    build_id: uuid.UUID | None = None


class ScanOut(BaseModel):
    id: uuid.UUID
    kind: str
    ref: str | None
    commit_sha: str | None
    status: str
    summary: str | None
    counts: dict[str, int] | None
    passed: bool | None
    error: str | None
    queued_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    findings: list[dict] | None = None
    log: str | None = None


class ScansOut(BaseModel):
    worker_online: bool
    has_repository: bool
    has_image: bool
    scans: list[ScanOut]


def scan_out(scan: ScanRun, detail: bool) -> ScanOut:
    return ScanOut(
        id=scan.id, kind=scan.kind, ref=scan.ref, commit_sha=scan.commit_sha, status=scan.status,
        summary=scan.summary, counts=scan.counts, passed=scans.passed(scan.kind, scan.counts), error=scan.error,
        queued_at=scan.queued_at, started_at=scan.started_at, finished_at=scan.finished_at,
        findings=(scan.findings or []) if detail else None, log=scan.log if detail else None,
    )


@router.get("", response_model=ScansOut)
def overview(project_id: uuid.UUID, _: CurrentUser, db: DB):
    project_api.load(db, project_id)
    return ScansOut(
        worker_online=pipeline.worker_online(),
        has_repository=db.scalar(select(Repository.id).where(Repository.project_id == project_id)) is not None,
        has_image=scans.latest_image_build(db, project_id) is not None,
        scans=[scan_out(s, False) for s in scans.list_scans(db, project_id)],
    )


@router.post("", response_model=ScanOut, status_code=status.HTTP_202_ACCEPTED)
def start(project_id: uuid.UUID, body: StartScan, user: CurrentUser, db: DB):
    project = writable_project(db, project_id, user)
    try:
        scan = scans.enqueue(db, project, body.kind, body.ref, body.build_id, user.id)
    except ValueError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(error)) from None
    except scans.NoRepository:
        raise HTTPException(status.HTTP_409_CONFLICT, "Connect a GitHub repository first.") from None
    except scans.NoImage:
        raise HTTPException(status.HTTP_409_CONFLICT, "There is no successful build with an image to scan.") from None
    except scans.Busy:
        raise HTTPException(status.HTTP_409_CONFLICT, "A scan of this type is already queued or running.") from None
    return scan_out(scan, False)


@router.get("/{scan_id}", response_model=ScanOut)
def detail(project_id: uuid.UUID, scan_id: uuid.UUID, _: CurrentUser, db: DB):
    project_api.load(db, project_id)
    scan = scans.get_scan(db, project_id, scan_id)
    if scan is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Scan not found")
    return scan_out(scan, True)
