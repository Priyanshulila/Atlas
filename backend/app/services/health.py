"""Dependency health checks."""

import logging
import time
from collections.abc import Callable

from sqlalchemy import text

from app.core.config import get_settings
from app.services import clients

logger = logging.getLogger(__name__)

Check = Callable[[], None]


def check_postgres() -> None:
    with clients.get_engine().connect() as connection:
        connection.execute(text("SELECT 1"))


def check_redis() -> None:
    clients.get_redis().ping()


def check_minio() -> None:
    bucket = get_settings().minio_bucket
    if not clients.get_health_minio().bucket_exists(bucket_name=bucket):
        raise RuntimeError(f"bucket {bucket!r} does not exist")


def get_checks() -> dict[str, Check]:
    return {"postgres": check_postgres, "redis": check_redis, "minio": check_minio}


def run_checks(checks: dict[str, Check]) -> dict[str, dict]:
    results: dict[str, dict] = {}
    for name, check in checks.items():
        started = time.perf_counter()
        try:
            check()
            status = "up"
        except Exception:
            # Details go to the log only: error text can reveal hosts and user names.
            logger.warning("health check failed: %s", name, exc_info=True)
            status = "down"
        latency = round((time.perf_counter() - started) * 1000, 1)
        results[name] = {"status": status, "latency_ms": latency}
    return results
