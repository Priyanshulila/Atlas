import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Role(enum.StrEnum):
    ADMIN = "admin"
    DEVELOPER = "developer"
    VIEWER = "viewer"


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('admin', 'developer', 'viewer')", name="ck_users_role"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    full_name: Mapped[str] = mapped_column(String(100))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(String(500), default="", server_default="")
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    owner: Mapped[User] = relationship(lazy="joined")


class Repository(Base):
    """A GitHub repository connected to one project."""

    __tablename__ = "repositories"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), unique=True
    )
    full_name: Mapped[str] = mapped_column(String(201))
    html_url: Mapped[str] = mapped_column(String(300))
    description: Mapped[str | None] = mapped_column(Text)
    default_branch: Mapped[str] = mapped_column(String(250))
    language: Mapped[str | None] = mapped_column(String(100))
    is_private: Mapped[bool] = mapped_column(Boolean)
    stars: Mapped[int] = mapped_column(default=0)
    open_issues: Mapped[int] = mapped_column(default=0)
    token_encrypted: Mapped[str | None] = mapped_column(Text)
    webhook_secret_encrypted: Mapped[str] = mapped_column(Text)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Commit(Base):
    __tablename__ = "commits"
    __table_args__ = (UniqueConstraint("repository_id", "sha", name="uq_commits_repo_sha"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    repository_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), index=True
    )
    sha: Mapped[str] = mapped_column(String(64))
    message: Mapped[str] = mapped_column(Text)
    author_name: Mapped[str] = mapped_column(String(200))
    author_login: Mapped[str | None] = mapped_column(String(100))
    branch: Mapped[str | None] = mapped_column(String(250))
    committed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    url: Mapped[str | None] = mapped_column(String(500))


class GitHubDeployment(Base):
    """Deployments reported by GitHub. (ATLAS's own deployments arrive with Phase 3.)"""

    __tablename__ = "github_deployments"
    __table_args__ = (UniqueConstraint("repository_id", "github_id", name="uq_ghdep_repo_id"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    repository_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), index=True
    )
    github_id: Mapped[int] = mapped_column(BigInteger)
    environment: Mapped[str] = mapped_column(String(100))
    ref: Mapped[str] = mapped_column(String(250))
    sha: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(30))
    creator: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PipelineSettings(Base):
    """How a project is built, tested, pushed and run. One row per project."""

    __tablename__ = "pipeline_settings"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), unique=True
    )
    # "ghcr.io/owner/name" is pushed to GitHub's registry; a bare "name" stays on this machine.
    image_repo: Mapped[str] = mapped_column(String(200))
    dockerfile: Mapped[str] = mapped_column(String(200), default="Dockerfile", server_default="Dockerfile")
    context_dir: Mapped[str] = mapped_column(String(200), default=".", server_default=".")
    test_command: Mapped[str | None] = mapped_column(String(500))
    auto_build_branch: Mapped[str | None] = mapped_column(String(250))
    container_port: Mapped[int | None] = mapped_column()
    host_port: Mapped[int | None] = mapped_column()
    registry_username: Mapped[str | None] = mapped_column(String(100))
    registry_token_encrypted: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Build(Base):
    __tablename__ = "builds"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')", name="ck_builds_status"
        ),
        # At most one unfinished build per project.
        Index(
            "uq_builds_one_active",
            "project_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
        Index("ix_builds_project_queued", "project_id", "queued_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    ref: Mapped[str] = mapped_column(String(250))  # branch name or commit SHA that was asked for
    commit_sha: Mapped[str | None] = mapped_column(String(64))  # what was actually built
    trigger: Mapped[str] = mapped_column(String(20))  # "manual" or "webhook"
    triggered_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(20), default="queued", server_default="queued")
    stage: Mapped[str | None] = mapped_column(String(20))  # clone / build / test / push
    tests_ran: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    pushed: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    image_tag: Mapped[str | None] = mapped_column(String(300))
    image_digest: Mapped[str | None] = mapped_column(String(300))  # "repo@sha256:..." once pushed
    error: Mapped[str | None] = mapped_column(String(500))
    log: Mapped[str] = mapped_column(Text, default="", server_default="")
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Deployment(Base):
    """A container started by ATLAS from a successful build. A rollback is a deployment too."""

    __tablename__ = "deployments"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')", name="ck_deployments_status"
        ),
        CheckConstraint("kind IN ('deploy', 'rollback')", name="ck_deployments_kind"),
        Index(
            "uq_deployments_one_active",
            "project_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
        Index("ix_deployments_project_queued", "project_id", "queued_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    build_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("builds.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(20))
    triggered_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(20), default="queued", server_default="queued")
    # The one running version has status "succeeded" and no superseded_at.
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(String(500))
    log: Mapped[str] = mapped_column(Text, default="", server_default="")
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    build: Mapped[Build] = relationship(lazy="joined")


class IacTarget(Base):
    """A Terraform directory or an Ansible playbook in the project's repository."""

    __tablename__ = "iac_targets"
    __table_args__ = (
        CheckConstraint("tool IN ('terraform', 'ansible', 'kubernetes')", name="ck_iac_targets_tool"),
        UniqueConstraint("project_id", "name", name="uq_iac_targets_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(40))
    tool: Mapped[str] = mapped_column(String(20))
    directory: Mapped[str] = mapped_column(String(200), default=".", server_default=".")
    playbook: Mapped[str | None] = mapped_column(String(200))  # ansible only
    inventory: Mapped[str | None] = mapped_column(String(200))  # ansible only
    environment: Mapped[str] = mapped_column(String(20), default="none", server_default="none")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class IacState(Base):
    """Terraform state, encrypted. Kept here so it survives the worker's throw-away workspaces."""

    __tablename__ = "iac_states"

    target_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("iac_targets.id", ondelete="CASCADE"), primary_key=True
    )
    data_encrypted: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class IacRun(Base):
    """A plan or an apply. An apply points at the plan that was approved."""

    __tablename__ = "iac_runs"
    __table_args__ = (
        CheckConstraint("action IN ('plan', 'apply')", name="ck_iac_runs_action"),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')", name="ck_iac_runs_status"
        ),
        # One unfinished run per target: also serialises access to the Terraform state.
        Index(
            "uq_iac_runs_one_active",
            "target_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
        Index("ix_iac_runs_project_queued", "project_id", "queued_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    target_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("iac_targets.id", ondelete="CASCADE"))
    action: Mapped[str] = mapped_column(String(10))
    destroy: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    ref: Mapped[str] = mapped_column(String(250))
    commit_sha: Mapped[str | None] = mapped_column(String(64))
    plan_run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("iac_runs.id", ondelete="SET NULL"))
    requested_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(20), default="queued", server_default="queued")
    has_changes: Mapped[bool | None] = mapped_column(Boolean)  # plans only
    summary: Mapped[str | None] = mapped_column(String(200))
    plan_digest: Mapped[str | None] = mapped_column(String(64))
    plan_encrypted: Mapped[str | None] = mapped_column(Text, deferred=True)  # terraform plan file
    error: Mapped[str | None] = mapped_column(String(500))
    log: Mapped[str] = mapped_column(Text, default="", server_default="")
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ContainerCommand(Base):
    """A start or stop of the container ATLAS deployed for a project. Run by the worker."""

    __tablename__ = "container_commands"
    __table_args__ = (
        CheckConstraint("action IN ('start', 'stop')", name="ck_container_commands_action"),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')", name="ck_container_commands_status"
        ),
        Index(
            "uq_container_commands_one_active",
            "project_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
        Index("ix_container_commands_project_queued", "project_id", "queued_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    action: Mapped[str] = mapped_column(String(10))
    requested_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(20), default="queued", server_default="queued")
    error: Mapped[str | None] = mapped_column(String(500))
    log: Mapped[str] = mapped_column(Text, default="", server_default="")
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# Project names are unique regardless of letter case.
Index("uq_projects_name_lower", func.lower(Project.name), unique=True)


class AuditEvent(Base):
    """An append-only record of who did what. Each row's hash covers the one before it, so a
    removed or edited row breaks the chain (and a database trigger refuses UPDATE and DELETE).
    No foreign keys: history must outlive the users and projects it mentions."""

    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_events_project", "project_id", "seq"),)

    seq: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    actor_id: Mapped[uuid.UUID | None] = mapped_column()
    actor_email: Mapped[str | None] = mapped_column(String(254))
    action: Mapped[str] = mapped_column(String(160))
    project_id: Mapped[uuid.UUID | None] = mapped_column()
    status: Mapped[int | None] = mapped_column()
    ip: Mapped[str | None] = mapped_column(String(45))
    detail: Mapped[dict] = mapped_column(JSONB, default=dict)
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))


class ScanRun(Base):
    """A security scan of a project's code or image, run by the worker (Gitleaks or Trivy)."""

    __tablename__ = "scan_runs"
    __table_args__ = (
        CheckConstraint("kind IN ('secrets', 'dependencies', 'image')", name="ck_scan_runs_kind"),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')", name="ck_scan_runs_status"
        ),
        # One unfinished scan of each kind per project.
        Index(
            "uq_scan_runs_one_active",
            "project_id",
            "kind",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
        Index("ix_scan_runs_project_queued", "project_id", "queued_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(20))
    ref: Mapped[str | None] = mapped_column(String(250))
    commit_sha: Mapped[str | None] = mapped_column(String(64))
    build_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("builds.id", ondelete="SET NULL"))
    requested_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(20), default="queued", server_default="queued")
    summary: Mapped[str | None] = mapped_column(String(200))
    counts: Mapped[dict | None] = mapped_column(JSONB)  # {"critical": 0, "high": 2, ...}
    findings: Mapped[list | None] = mapped_column(JSONB, deferred=True)
    error: Mapped[str | None] = mapped_column(String(500))
    log: Mapped[str] = mapped_column(Text, default="", server_default="")
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
