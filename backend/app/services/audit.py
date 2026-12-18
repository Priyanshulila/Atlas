"""The audit log (Phase 9): who did what, in an append-only hash chain.

Every row stores the hash of the row before it and its own hash over its content, so removing or
changing a row is detectable (``verify``). The database also refuses UPDATE and DELETE on the
table. Request bodies are never recorded, only the route template, the ids in the path and the
outcome, so passwords and tokens cannot end up here.
"""

import hashlib
import json
import logging
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.security import InvalidToken, decode_access_token
from app.models import AuditEvent, User
from app.services import db as database

logger = logging.getLogger(__name__)

GENESIS = "0" * 64
LOCK_KEY = 8275001  # serialises writers so the chain has one order
MAX_DETAIL_CHARS = 2000
# Calls that are not recorded: reads, unauthenticated GitHub deliveries, and the two sign-in
# endpoints (recorded by name with the e-mail, see api/auth.py).
UNRECORDED_PREFIXES = ("/webhooks/", "/auth/login", "/auth/register")
MUTATING = {"POST", "PUT", "PATCH", "DELETE"}


def _stamp(at: datetime) -> str:
    return at.astimezone(UTC).isoformat(timespec="microseconds")


def compute_hash(prev_hash: str, *, at: datetime, actor_id, actor_email, action, project_id, status, ip, detail) -> str:
    body = json.dumps(
        [
            prev_hash,
            _stamp(at),
            str(actor_id) if actor_id else None,
            actor_email,
            action,
            str(project_id) if project_id else None,
            status,
            ip,
            detail or {},
        ],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return hashlib.sha256(body.encode()).hexdigest()


def _clean_detail(detail: Mapping[str, Any] | None) -> dict:
    """Only short plain values: nothing that could hold a secret or break the canonical form."""
    clean: dict = {}
    for key, value in (detail or {}).items():
        if isinstance(value, bool | int) or value is None:
            clean[str(key)[:40]] = value
        else:
            clean[str(key)[:40]] = str(value)[:200]
    if len(json.dumps(clean)) > MAX_DETAIL_CHARS:
        return {"truncated": True}
    return clean


def record(
    db: Session,
    *,
    action: str,
    actor_id: uuid.UUID | None = None,
    actor_email: str | None = None,
    project_id: uuid.UUID | None = None,
    status: int | None = None,
    ip: str | None = None,
    detail: Mapping[str, Any] | None = None,
) -> AuditEvent:
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": LOCK_KEY})
    prev = db.scalar(select(AuditEvent.hash).order_by(AuditEvent.seq.desc()).limit(1)) or GENESIS
    at = datetime.now(UTC)  # PostgreSQL keeps microseconds, which is what the hash covers
    clean = _clean_detail(detail)
    event = AuditEvent(
        at=at,
        actor_id=actor_id,
        actor_email=actor_email,
        action=action[:160],
        project_id=project_id,
        status=status,
        ip=ip[:45] if ip else None,
        detail=clean,
        prev_hash=prev,
        hash=compute_hash(
            prev, at=at, actor_id=actor_id, actor_email=actor_email, action=action[:160],
            project_id=project_id, status=status, ip=ip[:45] if ip else None, detail=clean,
        ),
    )
    db.add(event)
    db.commit()  # releases the advisory lock
    return event


def record_request(
    authorization: str | None,
    method: str,
    template: str,
    path_params: Mapping[str, Any],
    status: int,
    ip: str | None,
) -> None:
    """Called after a mutating API request. Never raises: a failed write is logged, not shown."""
    if method not in MUTATING or any(template.startswith(p) for p in UNRECORDED_PREFIXES):
        return
    try:
        with database._factory()() as db:
            actor_id, actor_email = None, None
            if authorization and authorization.lower().startswith("bearer "):
                try:
                    actor_id = decode_access_token(authorization[7:].strip())
                    user = db.get(User, actor_id)
                    actor_email = user.email if user else None
                except InvalidToken:
                    actor_id = None
            params = {k: str(v) for k, v in path_params.items()}
            project_id = None
            if "project_id" in params:
                try:
                    project_id = uuid.UUID(params["project_id"])
                except ValueError:
                    pass
            record(
                db,
                action=f"{method} {template}",
                actor_id=actor_id,
                actor_email=actor_email,
                project_id=project_id,
                status=status,
                ip=ip,
                detail={"params": json.dumps(params, sort_keys=True)} if params else None,
            )
    except Exception:  # noqa: BLE001
        logger.exception("could not write an audit event for %s %s", method, template)


def verify(db: Session) -> tuple[int, int | None, str]:
    """Walks the chain. Returns (rows checked, sequence number of the first bad row or None, head hash)."""
    prev, checked = GENESIS, 0
    for event in db.scalars(select(AuditEvent).order_by(AuditEvent.seq).execution_options(yield_per=1000)):
        expected = compute_hash(
            prev, at=event.at, actor_id=event.actor_id, actor_email=event.actor_email, action=event.action,
            project_id=event.project_id, status=event.status, ip=event.ip, detail=event.detail,
        )
        if event.prev_hash != prev or event.hash != expected:
            return checked, event.seq, prev
        prev, checked = event.hash, checked + 1
    return checked, None, prev
