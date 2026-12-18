"""Factories for the backing services. Modules get connections from here only."""

from functools import lru_cache

import redis
import urllib3
from minio import Minio
from redis.backoff import NoBackoff
from redis.retry import Retry
from sqlalchemy import Engine, create_engine

from app.core.config import get_settings


@lru_cache
def get_engine() -> Engine:
    return create_engine(
        get_settings().database_url,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 3},
    )


@lru_cache
def get_redis() -> redis.Redis:
    settings = get_settings()
    return redis.Redis(
        host=settings.redis_host,
        port=settings.redis_port,
        password=settings.redis_password.get_secret_value(),
        socket_connect_timeout=3,
        socket_timeout=3,
        # Fail at once when Redis is down. The default retries with growing pauses, which made
        # the readiness check and /metrics take about 40 seconds exactly when they matter.
        retry=Retry(NoBackoff(), 0),
    )


def new_minio(timeout: urllib3.Timeout | None = None, retries: int = 3) -> Minio:
    settings = get_settings()
    http = urllib3.PoolManager(
        timeout=timeout or urllib3.Timeout(connect=5, read=300),
        retries=urllib3.Retry(total=retries, backoff_factor=0.2),
    )
    return Minio(
        endpoint=settings.minio_endpoint,
        access_key=settings.minio_access_key,
        secret_key=settings.minio_secret_key.get_secret_value(),
        secure=settings.minio_secure,
        http_client=http,
    )


@lru_cache
def get_health_minio() -> Minio:
    """Short timeouts and no retries, so a readiness probe fails fast."""
    return new_minio(timeout=urllib3.Timeout(connect=2, read=2), retries=0)
