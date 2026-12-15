import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.api import projects as project_api
from app.api.deps import DB, CurrentUser
from app.api.schemas import (
    ChangeToken,
    CommitOut,
    ConnectRepository,
    GitHubDeploymentOut,
    RepositoryCreated,
    RepositoryOut,
    SyncResult,
    WebhookSecret,
)
from app.models import Project, Repository, User
from app.services import projects as project_service
from app.services import repositories
from app.services.integrations.github import GitHubClient, GitHubError

router = APIRouter(prefix="/projects/{project_id}/repository", tags=["github"])


def get_github() -> GitHubClient:
    return GitHubClient()


GitHub = Annotated[GitHubClient, Depends(get_github)]


def to_out(repo: Repository) -> dict:
    return {
        "id": repo.id,
        "project_id": repo.project_id,
        "full_name": repo.full_name,
        "html_url": repo.html_url,
        "description": repo.description,
        "default_branch": repo.default_branch,
        "language": repo.language,
        "is_private": repo.is_private,
        "stars": repo.stars,
        "open_issues": repo.open_issues,
        "has_token": repo.token_encrypted is not None,
        "credentials_ok": repositories.credentials_ok(repo),
        "last_synced_at": repo.last_synced_at,
        "webhook_path": f"/api/v1/webhooks/github/{repo.id}",
    }


def github_failure(error: GitHubError) -> HTTPException:
    # Problems with the user's input or token are 400; GitHub being unreachable or broken is 502.
    code = status.HTTP_400_BAD_REQUEST if error.status in (401, 403, 404, 301, 302, 307, 308, 429) else status.HTTP_502_BAD_GATEWAY
    return HTTPException(code, error.message)


def writable_project(db: DB, project_id: uuid.UUID, user: User) -> Project:
    project = project_api.load(db, project_id)
    if not project_service.can_modify(user, project):
        raise project_api.FORBIDDEN
    return project


def existing(db: DB, project_id: uuid.UUID) -> Repository:
    project_api.load(db, project_id)
    repo = repositories.get_by_project(db, project_id)
    if repo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No repository is connected to this project")
    return repo


@router.get("", response_model=RepositoryOut)
def get_repository(project_id: uuid.UUID, _: CurrentUser, db: DB):
    return to_out(existing(db, project_id))


@router.post("", response_model=RepositoryCreated, status_code=status.HTTP_201_CREATED)
def connect_repository(
    project_id: uuid.UUID, body: ConnectRepository, user: CurrentUser, db: DB, client: GitHub
):
    """The response contains the webhook secret. It is shown only once."""
    project = writable_project(db, project_id, user)
    try:
        repo, secret = repositories.connect(db, project, client, body.repository, body.token)
    except repositories.AlreadyConnected:
        raise HTTPException(status.HTTP_409_CONFLICT, "A repository is already connected") from None
    except ValueError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(error)) from None
    except GitHubError as error:
        raise github_failure(error) from None
    return {**to_out(repo), "webhook_secret": secret}


@router.put("/token", response_model=RepositoryOut)
def change_token(project_id: uuid.UUID, body: ChangeToken, user: CurrentUser, db: DB, client: GitHub):
    """Replace the token, or send null to remove it."""
    writable_project(db, project_id, user)
    repo = existing(db, project_id)
    try:
        repositories.set_token(db, repo, client, body.token)
    except GitHubError as error:
        raise github_failure(error) from None
    return to_out(repo)


@router.post("/webhook-secret", response_model=WebhookSecret)
def rotate_webhook_secret(project_id: uuid.UUID, user: CurrentUser, db: DB):
    """Creates a new secret (shown once). Update it in GitHub too; the old one stops working."""
    writable_project(db, project_id, user)
    return WebhookSecret(webhook_secret=repositories.rotate_secret(db, existing(db, project_id)))


@router.post("/sync", response_model=SyncResult)
def sync_repository(project_id: uuid.UUID, user: CurrentUser, db: DB, client: GitHub):
    writable_project(db, project_id, user)
    repo = existing(db, project_id)
    try:
        return repositories.sync(db, repo, client)
    except repositories.CredentialsUnreadable:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "The stored token cannot be read (the encryption key changed). Enter the token again.",
        ) from None
    except GitHubError as error:
        raise github_failure(error) from None


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def disconnect_repository(project_id: uuid.UUID, user: CurrentUser, db: DB):
    writable_project(db, project_id, user)
    repositories.disconnect(db, existing(db, project_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/commits", response_model=list[CommitOut])
def commits(
    project_id: uuid.UUID, _: CurrentUser, db: DB, limit: Annotated[int, Query(ge=1, le=100)] = 30
):
    return repositories.list_commits(db, existing(db, project_id), limit)


@router.get("/deployments", response_model=list[GitHubDeploymentOut])
def deployments(
    project_id: uuid.UUID, _: CurrentUser, db: DB, limit: Annotated[int, Query(ge=1, le=100)] = 30
):
    return repositories.list_deployments(db, existing(db, project_id), limit)
