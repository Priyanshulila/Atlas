import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import select

from app.api import projects as project_api
from app.api.deps import DB, CurrentUser
from app.models import AuditEvent, Role
from app.services import audit

router = APIRouter(prefix="/audit", tags=["audit"])


class AuditEventOut(BaseModel):
    seq: int
    at: datetime
    actor_email: str | None
    action: str
    project_id: uuid.UUID | None
    status: int | None
    ip: str | None
    detail: dict


class AuditPage(BaseModel):
    events: list[AuditEventOut]
    next_before: int | None  # pass as `before` to get the next, older page


class AuditVerification(BaseModel):
    ok: bool
    checked: int
    first_bad_seq: int | None
    head_hash: str  # note this somewhere outside ATLAS to anchor the log


def _admin(user) -> None:
    if user.role != Role.ADMIN:
        raise project_api.FORBIDDEN


@router.get("", response_model=AuditPage)
def list_events(
    user: CurrentUser,
    db: DB,
    before: Annotated[int | None, Query(ge=1)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    actor: Annotated[str | None, Query(max_length=254)] = None,
    contains: Annotated[str | None, Query(max_length=100)] = None,
    project_id: uuid.UUID | None = None,
):
    """Newest first. Administrators only."""
    _admin(user)
    query = select(AuditEvent).order_by(AuditEvent.seq.desc()).limit(limit + 1)
    if before:
        query = query.where(AuditEvent.seq < before)
    if actor:
        query = query.where(AuditEvent.actor_email == actor.strip().lower())
    if project_id:
        query = query.where(AuditEvent.project_id == project_id)
    if contains:
        # Escaped so that % and _ typed by the user are plain characters.
        pattern = "%" + contains.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        query = query.where(AuditEvent.action.ilike(pattern, escape="\\"))
    rows = list(db.scalars(query))
    more = len(rows) > limit
    rows = rows[:limit]
    return AuditPage(
        events=[
            AuditEventOut(
                seq=r.seq, at=r.at, actor_email=r.actor_email, action=r.action, project_id=r.project_id,
                status=r.status, ip=r.ip, detail=r.detail,
            )
            for r in rows
        ],
        next_before=rows[-1].seq if more else None,
    )


@router.get("/verify", response_model=AuditVerification)
def verify(user: CurrentUser, db: DB):
    _admin(user)
    checked, bad, head = audit.verify(db)
    return AuditVerification(ok=bad is None, checked=checked, first_bad_seq=bad, head_hash=head)
