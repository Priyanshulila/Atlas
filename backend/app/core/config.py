"""Runtime settings, read from environment variables only."""

from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings
from sqlalchemy import URL


class Settings(BaseSettings):
    atlas_env: str = "development"
    log_level: str = "INFO"

    postgres_host: str = "postgres"
    postgres_port: int = 5432
    postgres_db: str = "atlas"
    postgres_user: str = "atlas"
    postgres_password: SecretStr

    redis_host: str = "redis"
    redis_port: int = 6379
    redis_password: SecretStr

    minio_endpoint: str = "minio:9000"
    minio_access_key: str
    minio_secret_key: SecretStr
    minio_bucket: str = "atlas-artifacts"
    minio_secure: bool = False

    # Authentication
    jwt_secret: SecretStr = Field(min_length=32)
    access_token_minutes: int = Field(default=60, ge=1, le=1440)
    registration_enabled: bool = True
    login_max_attempts: int = Field(default=5, ge=1)
    login_window_seconds: int = Field(default=900, ge=1)

    # Encrypts stored GitHub tokens and webhook secrets. Not part of backups (see PORTABILITY.md).
    encryption_key: SecretStr = Field(min_length=32)

    # Host ports used by ATLAS itself (comma separated). Deployed apps may not take them.
    atlas_reserved_ports: str = ""

    # Build worker limits (see docs/CICD.md).
    build_timeout_seconds: int = Field(default=1200, ge=10)
    test_timeout_seconds: int = Field(default=600, ge=10)
    push_timeout_seconds: int = Field(default=900, ge=10)
    worker_dir: str = "/work"
    # Phase 5. Images used to run IaC tools; set in .env to change versions.
    terraform_image: str = "hashicorp/terraform:1.13"
    ansible_image: str = "python:3.13-slim-trixie"
    ansible_core_requirement: str = "ansible-core>=2.19,<2.20"
    cloud_network: str = "atlas-cloud"
    iac_timeout_seconds: int = Field(default=1800, ge=10)
    iac_plan_max_age_hours: int = Field(default=24, ge=1)

    # Phase 9. Scanner images (pinned by digest) and limits.
    gitleaks_image: str = "ghcr.io/gitleaks/gitleaks@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f"
    trivy_image: str = "aquasec/trivy@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36"
    trivy_cache_volume: str = "atlas-trivy-cache"
    scan_timeout_seconds: int = Field(default=1200, ge=10)
    scan_history_depth: int = Field(default=200, ge=1)
    scan_max_image_bytes: int = Field(default=2_000_000_000, ge=1)

    # Phase 8 (monitoring, optional). /metrics answers only to this token and is off when it is empty.
    metrics_token: SecretStr = SecretStr("")
    grafana_port: int = 3000
    prometheus_url: str = "http://prometheus:9090"
    alertmanager_url: str = "http://alertmanager:9093"
    loki_url: str = "http://loki:3100"
    grafana_url: str = "http://grafana:3000"

    @property
    def reserved_ports(self) -> set[int]:
        return {int(p) for p in self.atlas_reserved_ports.split(",") if p.strip().isdigit()}

    @property
    def database_url(self) -> URL:
        return URL.create(
            "postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
