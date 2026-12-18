"""Infrastructure as code: targets, plans, approvals and applies (records only).

The worker (iac_runner.py) does the work. The rule enforced here is the one that matters: an
apply can only be queued from a successful plan that is still the newest run of its target, that
shows changes, that is not too old, and whose digest the person approving has sent back. Applying
a destroy plan also needs the target's name typed in.
"""

import hashlib
import hmac
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import crypto
from app.core.config import get_settings
from app.models import IacRun, IacState, IacTarget, Project, Repository
from app.services import cloud, kube
from app.services.pipeline import validate_ref, validate_relative_path

_NAME = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$")
_PLAYBOOK = re.compile(r"^[A-Za-z0-9._/-]+\.ya?ml$")
MAX_PLAN_BYTES = 8 * 1024 * 1024
MAX_STATE_BYTES = 8 * 1024 * 1024


class NoRepository(Exception):
    pass


class Busy(Exception):
    """This target already has a queued or running plan/apply."""


class NotAllowed(Exception):
    """Valid request, wrong state. The message is safe to show."""


@dataclass
class TargetInput:
    name: str
    tool: str
    directory: str = "."
    playbook: str | None = None
    inventory: str | None = None
    environment: str = cloud.NONE


# ---- validation -------------------------------------------------------------------


def clean_target(data: TargetInput) -> TargetInput:
    name = data.name.strip().lower()
    if not _NAME.match(name):
        raise ValueError("Name: 1 to 40 characters, lowercase letters, digits and hyphens.")
    if data.tool not in ("terraform", "ansible", "kubernetes"):
        raise ValueError("Tool must be terraform, ansible or kubernetes.")
    directory = validate_relative_path(data.directory or ".", "Directory")
    playbook = (data.playbook or "").strip() or None
    inventory = (data.inventory or "").strip() or None
    if data.tool in ("terraform", "kubernetes"):
        if playbook or inventory:
            raise ValueError("Playbook and inventory are only for Ansible targets.")
    else:
        if not playbook:
            raise ValueError("An Ansible target needs a playbook, such as site.yml.")
        playbook = validate_relative_path(playbook, "Playbook")
        if not _PLAYBOOK.match(playbook):
            raise ValueError("The playbook must be a .yml or .yaml file.")
        if inventory:
            inventory = validate_relative_path(inventory, "Inventory")
    environment = (data.environment or cloud.NONE).strip()
    if environment not in cloud.environment_keys():
        raise ValueError("Unknown environment.")
    if data.tool == "kubernetes":
        if environment != kube.ENVIRONMENT:
            raise ValueError("A Kubernetes target runs on the local K3s cluster: choose that environment.")
    elif environment != cloud.NONE and cloud.get(environment).tool != data.tool:  # type: ignore[union-attr]
        raise ValueError("That environment cannot be used with this tool.")
    return TargetInput(name, data.tool, directory, playbook, inventory, environment)


def ansible_digest(commit_sha: str, directory: str, playbook: str | None, inventory: str | None) -> str:
    """Ansible and Kubernetes have no plan file, so the approval covers the commit and what will be run."""
    text = f"{commit_sha}\n{directory}\n{playbook}\n{inventory}"
    return hashlib.sha256(text.encode()).hexdigest()


# ---- targets ------------------------------------------------------------------------


def list_targets(db: Session, project_id: uuid.UUID) -> list[IacTarget]:
    return list(
        db.scalars(select(IacTarget).where(IacTarget.project_id == project_id).order_by(IacTarget.name))
    )


def get_target(db: Session, project_id: uuid.UUID, target_id: uuid.UUID) -> IacTarget | None:
    target = db.get(IacTarget, target_id)
    return target if target and target.project_id == project_id else None


def create_target(db: Session, project: Project, data: TargetInput) -> IacTarget:
    data = clean_target(data)
    target = IacTarget(
        project_id=project.id,
        name=data.name,
        tool=data.tool,
        directory=data.directory,
        playbook=data.playbook,
        inventory=data.inventory,
        environment=data.environment,
    )
    db.add(target)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise NotAllowed("A target with that name already exists.") from error
    return target


def update_target(db: Session, target: IacTarget, data: TargetInput) -> IacTarget:
    """Name, tool and environment are fixed: approvals are typed against the name, and state belongs
    to one tool and one (in-memory) emulator."""
    data = clean_target(data)
    if (data.name, data.tool, data.environment) != (target.name, target.tool, target.environment):
        raise NotAllowed(
            "A target's name, tool and environment cannot be changed. Create a new target instead."
        )
    if active_run(db, target.id):
        raise NotAllowed("Wait for the running plan or apply to finish.")
    target.directory, target.playbook, target.inventory = data.directory, data.playbook, data.inventory
    db.commit()
    return target


def has_state(db: Session, target_id: uuid.UUID) -> bool:
    return db.get(IacState, target_id) is not None


def delete_target(db: Session, target: IacTarget, discard_state: bool) -> None:
    if active_run(db, target.id):
        raise NotAllowed("Wait for the running plan or apply to finish.")
    if has_state(db, target.id) and not discard_state:
        raise NotAllowed(
            "This target has Terraform state, which may describe resources that still exist. "
            "Destroy them first, or confirm that the state may be discarded."
        )
    db.delete(target)
    db.commit()


# ---- runs ---------------------------------------------------------------------------


def active_run(db: Session, target_id: uuid.UUID) -> IacRun | None:
    return db.scalar(
        select(IacRun)
        .where(IacRun.target_id == target_id, IacRun.status.in_(("queued", "running")))
        .limit(1)
    )


def latest_run(db: Session, target_id: uuid.UUID) -> IacRun | None:
    return db.scalar(
        select(IacRun).where(IacRun.target_id == target_id).order_by(IacRun.queued_at.desc()).limit(1)
    )


def list_runs(db: Session, project_id: uuid.UUID, limit: int) -> list[IacRun]:
    return list(
        db.scalars(
            select(IacRun).where(IacRun.project_id == project_id).order_by(IacRun.queued_at.desc()).limit(limit)
        )
    )


def get_run(db: Session, project_id: uuid.UUID, run_id: uuid.UUID) -> IacRun | None:
    run = db.get(IacRun, run_id)
    return run if run and run.project_id == project_id else None


def approvable(db: Session, run: IacRun) -> bool:
    """Can this plan be applied right now?"""
    if run.action != "plan" or run.status != "succeeded" or not run.has_changes or not run.plan_digest:
        return False
    if run.finished_at is None:
        return False
    if datetime.now(UTC) - run.finished_at > timedelta(hours=get_settings().iac_plan_max_age_hours):
        return False
    newest = latest_run(db, run.target_id)
    return newest is not None and newest.id == run.id


def _add(db: Session, run: IacRun) -> IacRun:
    db.add(run)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise Busy from error
    return run


def enqueue_plan(
    db: Session,
    project: Project,
    target: IacTarget,
    ref: str | None,
    destroy: bool,
    user_id: uuid.UUID,
) -> IacRun:
    repo = db.scalar(select(Repository).where(Repository.project_id == project.id))
    if repo is None:
        raise NoRepository
    if destroy and target.tool not in ("terraform", "kubernetes"):
        raise NotAllowed("Only Terraform and Kubernetes targets can be destroyed.")
    return _add(
        db,
        IacRun(
            project_id=project.id,
            target_id=target.id,
            action="plan",
            destroy=destroy,
            ref=validate_ref(ref) if ref else repo.default_branch,
            requested_by=user_id,
        ),
    )


def enqueue_apply(
    db: Session,
    project: Project,
    target: IacTarget,
    plan_id: uuid.UUID,
    digest: str,
    confirm_name: str | None,
    user_id: uuid.UUID,
) -> IacRun:
    plan = get_run(db, project.id, plan_id)
    if plan is None or plan.target_id != target.id or plan.action != "plan":
        raise NotAllowed("That plan does not belong to this target.")
    if plan.status != "succeeded":
        raise NotAllowed("Only a plan that succeeded can be applied.")
    if not plan.has_changes:
        raise NotAllowed("This plan has no changes, so there is nothing to apply.")
    if not approvable(db, plan):
        raise NotAllowed(
            "This plan is out of date: a newer run exists or it is too old. Run a new plan and review it."
        )
    if not hmac.compare_digest(digest.strip().lower(), plan.plan_digest or ""):
        raise NotAllowed("The approval does not match this plan. Reload the page and review it again.")
    if plan.destroy and (confirm_name or "").strip() != target.name:
        raise NotAllowed(f"This plan destroys infrastructure. Type the target name ({target.name}) to confirm.")
    return _add(
        db,
        IacRun(
            project_id=project.id,
            target_id=target.id,
            action="apply",
            destroy=plan.destroy,
            ref=plan.commit_sha or plan.ref,
            commit_sha=plan.commit_sha,
            plan_run_id=plan.id,
            requested_by=user_id,
        ),
    )


# ---- state (Terraform) --------------------------------------------------------------


def load_state(db: Session, target_id: uuid.UUID) -> str | None:
    row = db.get(IacState, target_id)
    return crypto.decrypt(row.data_encrypted) if row else None


def save_state(db: Session, target_id: uuid.UUID, content: str) -> None:
    row = db.get(IacState, target_id)
    token = crypto.encrypt(content)
    if row is None:
        db.add(IacState(target_id=target_id, data_encrypted=token))
    else:
        row.data_encrypted = token
    db.commit()
