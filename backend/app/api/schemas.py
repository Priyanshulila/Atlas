import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.models import Role

Email = Annotated[
    str, StringConstraints(max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", strip_whitespace=True)
]
FullName = Annotated[str, StringConstraints(min_length=1, max_length=100, strip_whitespace=True)]
NewPassword = Annotated[str, Field(min_length=12, max_length=128)]
ProjectName = Annotated[
    str,
    StringConstraints(
        min_length=3, max_length=64, strip_whitespace=True, pattern=r"^[A-Za-z0-9][A-Za-z0-9 ._-]*$"
    ),
]
Description = Annotated[str, StringConstraints(max_length=500)]


class RegisterRequest(BaseModel):
    email: Email
    full_name: FullName
    password: NewPassword


class LoginRequest(BaseModel):
    email: Email
    password: Annotated[str, Field(min_length=1, max_length=128)]


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str
    role: Role
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None


class UserCreate(RegisterRequest):
    role: Role = Role.VIEWER


class UserUpdate(BaseModel):
    role: Role | None = None
    is_active: bool | None = None


class ProjectCreate(BaseModel):
    name: ProjectName
    description: Description = ""


class ProjectUpdate(BaseModel):
    name: ProjectName | None = None
    description: Description | None = None


class ProjectOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str
    owner_id: uuid.UUID
    owner_name: str
    can_modify: bool
    created_at: datetime
    updated_at: datetime


class ConnectRepository(BaseModel):
    repository: Annotated[str, StringConstraints(min_length=3, max_length=300, strip_whitespace=True)]
    # Optional: public repositories work without one. Never returned by any endpoint.
    token: Annotated[str, StringConstraints(min_length=10, max_length=500, strip_whitespace=True)] | None = None


class ChangeToken(BaseModel):
    token: Annotated[str, StringConstraints(min_length=10, max_length=500, strip_whitespace=True)] | None


class RepositoryOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    full_name: str
    html_url: str
    description: str | None
    default_branch: str
    language: str | None
    is_private: bool
    stars: int
    open_issues: int
    has_token: bool
    # False when stored secrets cannot be decrypted (for example after a restore with a new key).
    credentials_ok: bool
    last_synced_at: datetime | None
    webhook_path: str


class RepositoryCreated(RepositoryOut):
    webhook_secret: str


class WebhookSecret(BaseModel):
    webhook_secret: str


class SyncResult(BaseModel):
    commits_added: int
    deployments_seen: int


class CommitOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    sha: str
    message: str
    author_name: str
    author_login: str | None
    branch: str | None
    committed_at: datetime
    url: str | None


class GitHubDeploymentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    github_id: int
    environment: str
    ref: str
    sha: str
    state: str
    creator: str | None
    created_at: datetime
    updated_at: datetime


class PipelineSettingsIn(BaseModel):
    image_repo: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    dockerfile: Annotated[str, StringConstraints(max_length=200)] = "Dockerfile"
    context_dir: Annotated[str, StringConstraints(max_length=200)] = "."
    test_command: Annotated[str, StringConstraints(max_length=500)] | None = None
    auto_build_branch: Annotated[str, StringConstraints(max_length=250)] | None = None
    container_port: int | None = None
    host_port: int | None = None
    registry_username: Annotated[str, StringConstraints(max_length=100)] | None = None


class PipelineSettingsOut(BaseModel):
    image_repo: str
    dockerfile: str
    context_dir: str
    test_command: str | None
    auto_build_branch: str | None
    container_port: int | None
    host_port: int | None
    registry_username: str | None
    pushes_to_registry: bool
    has_registry_token: bool
    credentials_ok: bool


class RegistryToken(BaseModel):
    token: Annotated[str, StringConstraints(min_length=10, max_length=500, strip_whitespace=True)] | None


class StartBuild(BaseModel):
    ref: Annotated[str, StringConstraints(max_length=250, strip_whitespace=True)] | None = None


class StartDeployment(BaseModel):
    build_id: uuid.UUID


class BuildOut(BaseModel):
    id: uuid.UUID
    ref: str
    commit_sha: str | None
    trigger: str
    status: str
    stage: str | None
    tests_ran: bool
    pushed: bool
    image_tag: str | None
    image_digest: str | None
    error: str | None
    queued_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    # Only for people who can change the project: logs can contain anything the build printed.
    log: str | None = None


class DeploymentOut(BaseModel):
    id: uuid.UUID
    build_id: uuid.UUID
    kind: str
    status: str
    is_current: bool
    image: str | None
    commit_sha: str | None
    ref: str
    error: str | None
    queued_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    log: str | None = None


class PipelineOut(BaseModel):
    settings: PipelineSettingsOut | None
    worker_online: bool
    current_deployment: DeploymentOut | None


Short = Annotated[str, StringConstraints(max_length=200, strip_whitespace=True)]


class IacTargetIn(BaseModel):
    name: Annotated[str, StringConstraints(max_length=40, strip_whitespace=True)]
    tool: Annotated[str, StringConstraints(max_length=20)]
    directory: Short = "."
    playbook: Short | None = None
    inventory: Short | None = None
    environment: Annotated[str, StringConstraints(max_length=20)] = "none"


class StartPlan(BaseModel):
    ref: Annotated[str, StringConstraints(max_length=250, strip_whitespace=True)] | None = None
    destroy: bool = False


class StartApply(BaseModel):
    plan_id: uuid.UUID
    plan_digest: Annotated[str, StringConstraints(max_length=128)]
    confirm_name: Annotated[str, StringConstraints(max_length=40)] | None = None


class IacRunOut(BaseModel):
    id: uuid.UUID
    target_id: uuid.UUID
    action: str
    destroy: bool
    ref: str
    commit_sha: str | None
    plan_run_id: uuid.UUID | None
    status: str
    has_changes: bool | None
    summary: str | None
    plan_digest: str | None  # only for people who can approve
    approvable: bool
    error: str | None
    queued_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    log: str | None


class IacTargetOut(BaseModel):
    id: uuid.UUID
    name: str
    tool: str
    directory: str
    playbook: str | None
    inventory: str | None
    environment: str
    has_state: bool
    busy: bool


class IacOut(BaseModel):
    worker_online: bool
    has_repository: bool
    targets: list[IacTargetOut]
    runs: list[IacRunOut]


class ContainerOut(BaseModel):
    id: str
    name: str
    image: str
    state: str
    status: str
    ports: str
    created: str
    managed: bool  # deployed by ATLAS: the only containers ATLAS will start or stop
    project_id: uuid.UUID | None
    compose_project: str | None
    cloud: str | None = None  # "aws", "gcp" or "azure" for the local emulators
    cpu_percent: float | None
    memory_bytes: int | None
    memory_limit_bytes: int | None


class ContainerList(BaseModel):
    available: bool
    age_seconds: int | None
    containers: list[ContainerOut]


class ContainerCommandOut(BaseModel):
    id: uuid.UUID
    action: str
    status: str
    error: str | None
    queued_at: datetime
    finished_at: datetime | None


class ProjectContainer(BaseModel):
    available: bool  # false when the worker is not running
    container: ContainerOut | None
    pending: ContainerCommandOut | None
    last: ContainerCommandOut | None


class Overview(BaseModel):
    projects: int
    users: int | None
