"""Connected GitHub repositories: connect, sync, and process webhook deliveries."""

import hashlib
import hmac
import logging
import re
import secrets
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import crypto
from app.models import Commit, GitHubDeployment, Project, Repository
from app.services import pipeline
from app.services.integrations import github
from app.services.integrations.github import GitHubClient

logger = logging.getLogger(__name__)


class AlreadyConnected(Exception):
    pass


class CredentialsUnreadable(Exception):
    """Stored secrets cannot be decrypted (for example after restoring with a different key)."""


class InvalidSignature(Exception):
    pass


def get_by_project(db: Session, project_id: uuid.UUID) -> Repository | None:
    return db.scalar(select(Repository).where(Repository.project_id == project_id))


def credentials_ok(repo: Repository) -> bool:
    try:
        crypto.decrypt(repo.webhook_secret_encrypted)
        if repo.token_encrypted:
            crypto.decrypt(repo.token_encrypted)
    except crypto.DecryptionFailed:
        return False
    return True


def _token(repo: Repository) -> str | None:
    if not repo.token_encrypted:
        return None
    try:
        return crypto.decrypt(repo.token_encrypted)
    except crypto.DecryptionFailed as error:
        raise CredentialsUnreadable from error


def _apply(repo: Repository, info: dict[str, Any]) -> None:
    for field in (
        "full_name",
        "html_url",
        "description",
        "default_branch",
        "language",
        "is_private",
        "stars",
        "open_issues",
    ):
        setattr(repo, field, info[field])


def connect(
    db: Session, project: Project, client: GitHubClient, reference: str, token: str | None
) -> tuple[Repository, str]:
    """Validates with GitHub first, so only reachable repositories are stored.

    Returns the repository and the webhook secret, which is shown to the user only this once.
    """
    if get_by_project(db, project.id):
        raise AlreadyConnected
    info = client.get_repo(github.parse_repository(reference), token)
    webhook_secret = secrets.token_hex(24)
    repo = Repository(
        project_id=project.id,
        token_encrypted=crypto.encrypt(token) if token else None,
        webhook_secret_encrypted=crypto.encrypt(webhook_secret),
        **info,
    )
    db.add(repo)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise AlreadyConnected from error
    return repo, webhook_secret


def set_token(db: Session, repo: Repository, client: GitHubClient, token: str | None) -> None:
    """Replaces the token (or removes it). The new token is checked before it is saved."""
    info = client.get_repo(repo.full_name, token)
    _apply(repo, info)
    repo.token_encrypted = crypto.encrypt(token) if token else None
    db.commit()


def rotate_secret(db: Session, repo: Repository) -> str:
    secret = secrets.token_hex(24)
    repo.webhook_secret_encrypted = crypto.encrypt(secret)
    db.commit()
    return secret


def disconnect(db: Session, repo: Repository) -> None:
    db.delete(repo)
    db.commit()


# ---- storing commits and deployments ----------------------------------------


def store_commits(db: Session, repo: Repository, commits: list[dict[str, Any]]) -> int:
    if not commits:
        return 0
    rows = [{"id": uuid.uuid4(), "repository_id": repo.id, **c} for c in commits]
    statement = insert(Commit).values(rows).on_conflict_do_nothing(
        index_elements=["repository_id", "sha"]
    )
    inserted = db.execute(statement.returning(Commit.id)).all()
    return len(inserted)


def store_deployment(db: Session, repo: Repository, deployment: dict[str, Any]) -> None:
    statement = insert(GitHubDeployment).values(
        id=uuid.uuid4(), repository_id=repo.id, **deployment
    )
    # GitHub can deliver events out of order: never let an older status replace a newer one.
    statement = statement.on_conflict_do_update(
        index_elements=["repository_id", "github_id"],
        set_={
            "state": statement.excluded.state,
            "updated_at": statement.excluded.updated_at,
            "creator": statement.excluded.creator,
        },
        where=GitHubDeployment.updated_at <= statement.excluded.updated_at,
    )
    db.execute(statement)


def sync(db: Session, repo: Repository, client: GitHubClient) -> dict[str, int]:
    token = _token(repo)
    _apply(repo, client.get_repo(repo.full_name, token))
    commits = client.list_commits(repo.full_name, token, repo.default_branch)
    deployments = client.list_deployments(repo.full_name, token)
    added = store_commits(db, repo, commits)
    for deployment in deployments:
        store_deployment(db, repo, deployment)
    repo.last_synced_at = datetime.now(UTC)
    db.commit()
    return {"commits_added": added, "deployments_seen": len(deployments)}


def list_commits(db: Session, repo: Repository, limit: int) -> list[Commit]:
    return list(
        db.scalars(
            select(Commit)
            .where(Commit.repository_id == repo.id)
            .order_by(Commit.committed_at.desc())
            .limit(limit)
        )
    )


def list_deployments(db: Session, repo: Repository, limit: int) -> list[GitHubDeployment]:
    return list(
        db.scalars(
            select(GitHubDeployment)
            .where(GitHubDeployment.repository_id == repo.id)
            .order_by(GitHubDeployment.created_at.desc())
            .limit(limit)
        )
    )


# ---- webhooks ---------------------------------------------------------------


def verify_signature(db: Session, repository_id: uuid.UUID, body: bytes, header: str | None) -> Repository:
    """Checks X-Hub-Signature-256. Unknown repository, unreadable secret and bad signature all
    look the same to the caller, so a webhook URL reveals nothing."""
    repo = db.get(Repository, repository_id)
    if repo is None or not header:
        raise InvalidSignature
    try:
        secret = crypto.decrypt(repo.webhook_secret_encrypted)
    except crypto.DecryptionFailed:
        logger.warning("webhook secret for %s cannot be decrypted", repository_id)
        raise InvalidSignature from None
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, header):
        raise InvalidSignature
    return repo


def _maybe_start_build(db: Session, repo: Repository, branch: str, after: Any) -> str:
    """A push to the project's auto-build branch queues a build of exactly the pushed commit."""
    settings = pipeline.get_pipeline_settings(db, repo.project_id)
    if settings is None or settings.auto_build_branch != branch:
        return ""
    if not isinstance(after, str) or not re.fullmatch(r"[0-9a-f]{40}", after) or set(after) == {"0"}:
        return ""  # a deleted branch has an all-zero "after"
    project = db.get(Project, repo.project_id)
    try:
        pipeline.enqueue_build(db, project, after, "webhook", None)
    except pipeline.Busy:
        db.rollback()
        return "; build skipped, another build is already running"
    return "; build queued"


def handle_event(db: Session, repo: Repository, event: str, payload: dict[str, Any]) -> str:
    if event == "ping":
        return "pong"

    if event == "push":
        ref = payload.get("ref", "")
        if not ref.startswith("refs/heads/"):
            return "ignored"  # tags and other refs
        branch = ref.removeprefix("refs/heads/")
        commits = [github.commit_from_push(c, branch) for c in payload.get("commits", [])]
        result = f"stored {store_commits(db, repo, commits)} commit(s)"
        return result + _maybe_start_build(db, repo, branch, payload.get("after"))

    if event == "deployment":
        store_deployment(db, repo, github.deployment_normalised(payload["deployment"], "pending", None))
        return "stored deployment"

    if event == "deployment_status":
        status = payload["deployment_status"]
        store_deployment(
            db,
            repo,
            github.deployment_normalised(payload["deployment"], status["state"], status.get("created_at")),
        )
        return "stored deployment status"

    return "ignored"
