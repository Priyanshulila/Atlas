"""Pipeline settings, build and deployment records. The worker (runner.py) does the actual work."""

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import crypto
from app.core.config import get_settings
from app.models import Build, Deployment, PipelineSettings, Project, Repository
from app.services import clients

HEARTBEAT_KEY = "atlas:worker:alive"
HEARTBEAT_SECONDS = 30

_NAME = r"[a-z0-9]+(?:[._-][a-z0-9]+)*"
_LOCAL_REPO = re.compile(rf"^{_NAME}(?:/{_NAME})?$")
_GHCR_REPO = re.compile(rf"^ghcr\.io/{_NAME}/{_NAME}(?:/{_NAME})*$")
_PATH = re.compile(r"^[A-Za-z0-9._/-]+$")
_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")
_GH_USER = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")


class NotConfigured(Exception):
    """The project has no pipeline settings yet."""


class NoRepository(Exception):
    pass


class Busy(Exception):
    """Another build (or deployment) of this project is already queued or running."""


class PortInUse(Exception):
    pass


class NotAllowed(Exception):
    """The request is valid but not possible in the current state. The message is safe to show."""


class CredentialsUnreadable(Exception):
    pass


@dataclass
class SettingsInput:
    image_repo: str
    dockerfile: str = "Dockerfile"
    context_dir: str = "."
    test_command: str | None = None
    auto_build_branch: str | None = None
    container_port: int | None = None
    host_port: int | None = None
    registry_username: str | None = None


# ---- validation (pure functions) ---------------------------------------------


def pushes_to_registry(image_repo: str) -> bool:
    return image_repo.startswith("ghcr.io/")


def validate_image_repo(value: str) -> str:
    value = value.strip()
    if len(value) <= 200:
        if _GHCR_REPO.match(value):
            return value
        # "my.app/web" would be read by Docker as a registry host called my.app.
        if _LOCAL_REPO.match(value) and not ("/" in value and "." in value.split("/")[0]):
            return value
    raise ValueError(
        "Image name must be lowercase: either ghcr.io/owner/name (pushed to GitHub's registry) "
        "or a plain local name such as my-app."
    )


def validate_relative_path(value: str, what: str) -> str:
    value = value.strip() or "."
    parts = value.split("/")
    if (
        len(value) > 200
        or not _PATH.match(value)
        or value.startswith(("/", "-"))
        or ".." in parts
        or "" in parts[:-1]
    ):
        raise ValueError(f"{what} must be a relative path inside the repository.")
    return value


def validate_ref(value: str) -> str:
    value = value.strip()
    if not _REF.match(value) or ".." in value or "//" in value or value.endswith(("/", ".")):
        raise ValueError("That is not a valid branch name or commit.")
    return value


def validate_test_command(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    value = value.strip()
    if len(value) > 500 or any(ord(c) < 32 for c in value):
        raise ValueError("The test command must be one line of at most 500 characters.")
    return value


def validate_ports(container: int | None, host: int | None) -> None:
    if (container is None) != (host is None):
        raise ValueError("Set both the container port and the host port, or neither.")
    if container is None or host is None:
        return
    if not 1 <= container <= 65535:
        raise ValueError("Container port must be between 1 and 65535.")
    if not 1024 <= host <= 65535:
        raise ValueError("Host port must be between 1024 and 65535.")
    if host in get_settings().reserved_ports:
        raise ValueError(f"Port {host} is used by ATLAS itself. Choose another.")


def clean_settings(data: SettingsInput) -> SettingsInput:
    image_repo = validate_image_repo(data.image_repo)
    username = (data.registry_username or "").strip() or None
    if pushes_to_registry(image_repo):
        if not username or not _GH_USER.match(username):
            raise ValueError("A GitHub username is needed to push to ghcr.io.")
    else:
        username = None
    branch = (data.auto_build_branch or "").strip() or None
    if branch:
        validate_ref(branch)
    validate_ports(data.container_port, data.host_port)
    return SettingsInput(
        image_repo=image_repo,
        dockerfile=validate_relative_path(data.dockerfile, "Dockerfile path"),
        context_dir=validate_relative_path(data.context_dir, "Build context"),
        test_command=validate_test_command(data.test_command),
        auto_build_branch=branch,
        container_port=data.container_port,
        host_port=data.host_port,
        registry_username=username,
    )


# ---- settings ---------------------------------------------------------------


def get_pipeline_settings(db: Session, project_id: uuid.UUID) -> PipelineSettings | None:
    return db.scalar(select(PipelineSettings).where(PipelineSettings.project_id == project_id))


def registry_credentials_ok(settings: PipelineSettings) -> bool:
    if not settings.registry_token_encrypted:
        return True
    try:
        crypto.decrypt(settings.registry_token_encrypted)
    except crypto.DecryptionFailed:
        return False
    return True


def registry_token(settings: PipelineSettings) -> str | None:
    if not settings.registry_token_encrypted:
        return None
    try:
        return crypto.decrypt(settings.registry_token_encrypted)
    except crypto.DecryptionFailed as error:
        raise CredentialsUnreadable from error


def save_settings(db: Session, project: Project, data: SettingsInput) -> PipelineSettings:
    """Raises ValueError for bad input and PortInUse if another project owns the host port."""
    cleaned = clean_settings(data)
    row = get_pipeline_settings(db, project.id)
    if row is None:
        row = PipelineSettings(project_id=project.id, **vars(cleaned))
        db.add(row)
    else:
        for key, value in vars(cleaned).items():
            setattr(row, key, value)
        if not pushes_to_registry(cleaned.image_repo):
            row.registry_token_encrypted = None
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise PortInUse from error
    return row


def set_registry_token(db: Session, settings: PipelineSettings, token: str | None) -> None:
    if token and not pushes_to_registry(settings.image_repo):
        raise NotAllowed("A registry token is only used with ghcr.io image names.")
    settings.registry_token_encrypted = crypto.encrypt(token) if token else None
    db.commit()


# ---- builds -----------------------------------------------------------------


def enqueue_build(
    db: Session,
    project: Project,
    ref: str | None,
    trigger: str,
    user_id: uuid.UUID | None,
) -> Build:
    if get_pipeline_settings(db, project.id) is None:
        raise NotConfigured
    repo = db.scalar(select(Repository).where(Repository.project_id == project.id))
    if repo is None:
        raise NoRepository
    build = Build(
        project_id=project.id,
        ref=validate_ref(ref) if ref else repo.default_branch,
        trigger=trigger,
        triggered_by=user_id,
    )
    db.add(build)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise Busy from error
    return build


def get_build(db: Session, project_id: uuid.UUID, build_id: uuid.UUID) -> Build | None:
    build = db.get(Build, build_id)
    return build if build and build.project_id == project_id else None


def list_builds(db: Session, project_id: uuid.UUID, limit: int) -> list[Build]:
    return list(
        db.scalars(
            select(Build).where(Build.project_id == project_id).order_by(Build.queued_at.desc()).limit(limit)
        )
    )


def cancel_build(db: Session, build: Build) -> Build:
    """A queued build is cancelled at once; a running one is stopped by the worker within seconds."""
    if build.status == "queued":
        result = db.execute(
            update(Build)
            .where(Build.id == build.id, Build.status == "queued")
            .values(status="cancelled", finished_at=datetime.now(UTC), error="Cancelled")
        )
        if result.rowcount == 0:  # the worker picked it up in the meantime
            build.cancel_requested = True
    elif build.status == "running":
        build.cancel_requested = True
    else:
        raise NotAllowed("This build has already finished.")
    db.commit()
    db.refresh(build)
    return build


# ---- deployments --------------------------------------------------------------


def current_deployment(db: Session, project_id: uuid.UUID) -> Deployment | None:
    return db.scalar(
        select(Deployment)
        .where(
            Deployment.project_id == project_id,
            Deployment.status == "succeeded",
            Deployment.superseded_at.is_(None),
        )
        .order_by(Deployment.finished_at.desc())
        .limit(1)
    )


def get_deployment(db: Session, project_id: uuid.UUID, deployment_id: uuid.UUID) -> Deployment | None:
    deployment = db.get(Deployment, deployment_id)
    return deployment if deployment and deployment.project_id == project_id else None


def list_deployments(db: Session, project_id: uuid.UUID, limit: int) -> list[Deployment]:
    return list(
        db.scalars(
            select(Deployment)
            .where(Deployment.project_id == project_id)
            .order_by(Deployment.queued_at.desc())
            .limit(limit)
        )
    )


def _enqueue_deployment(
    db: Session, project: Project, build: Build, kind: str, user_id: uuid.UUID
) -> Deployment:
    if get_pipeline_settings(db, project.id) is None:
        raise NotConfigured
    deployment = Deployment(project_id=project.id, build_id=build.id, kind=kind, triggered_by=user_id)
    db.add(deployment)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise Busy from error
    return deployment


def enqueue_deploy(db: Session, project: Project, build: Build, user_id: uuid.UUID) -> Deployment:
    if build.status != "succeeded":
        raise NotAllowed("Only a build that succeeded can be deployed.")
    current = current_deployment(db, project.id)
    if current and current.build_id == build.id:
        raise NotAllowed("This build is already running.")
    return _enqueue_deployment(db, project, build, "deploy", user_id)


def enqueue_rollback(
    db: Session, project: Project, target: Deployment, user_id: uuid.UUID
) -> Deployment:
    """Runs the build of an earlier successful deployment again."""
    if target.status != "succeeded":
        raise NotAllowed("You can only roll back to a version that was deployed successfully.")
    current = current_deployment(db, project.id)
    if current and current.build_id == target.build_id:
        raise NotAllowed("This version is already running.")
    return _enqueue_deployment(db, project, target.build, "rollback", user_id)


# ---- worker state -------------------------------------------------------------


def worker_online() -> bool:
    try:
        return bool(clients.get_redis().exists(HEARTBEAT_KEY))
    except Exception:  # noqa: BLE001 - Redis down means we cannot tell
        return False


def container_name(project_id: uuid.UUID) -> str:
    return f"atlas-app-{project_id.hex[:12]}"
