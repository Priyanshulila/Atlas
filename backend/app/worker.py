"""The build worker: `python -m app.worker`.

It takes queued deployments and builds from PostgreSQL one at a time. Because the queue is the
database, nothing is lost if the worker or Redis restarts (Redis only carries a heartbeat so the
UI can tell whether a worker is running).
"""

import logging
import shutil
import signal
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.models import Build, ContainerCommand, Deployment, IacRun, ScanRun
from app.services import clients, containers, kube, pipeline
from app.services import db as database
from app.services.scan_runner import ScanRunner

logger = logging.getLogger("atlas.worker")
POLL_SECONDS = 2
INVENTORY_SECONDS = 5


def claim_next(
    db: Session,
) -> tuple[type[Build] | type[Deployment] | type[ContainerCommand] | type[IacRun] | type[ScanRun], uuid.UUID] | None:
    """Marks the oldest queued job as running. Safe with several workers (SKIP LOCKED)."""
    # A rollback or a stop should not wait behind a long build.
    for model in (Deployment, ContainerCommand, IacRun, ScanRun, Build):
        row = db.scalar(
            select(model)
            .where(model.status == "queued")
            .order_by(model.queued_at)
            .with_for_update(skip_locked=True, of=model)  # Deployment joins its Build
            .limit(1)
        )
        if row is not None:
            row.status = "running"
            row.started_at = datetime.now(UTC)
            db.commit()
            return model, row.id
    return None


def recover_interrupted(db: Session) -> int:
    """Jobs left 'running' by a worker that died cannot be resumed: mark them failed."""
    count = 0
    for model in (Build, Deployment, ContainerCommand, IacRun, ScanRun):
        result = db.execute(
            update(model)
            .where(model.status == "running")
            .values(
                status="failed",
                error="The worker stopped while this was running.",
                finished_at=datetime.now(UTC),
            )
        )
        count += result.rowcount
    db.commit()
    return count


def clean_workspace() -> None:
    for pattern in ("build-*", "iac-*", "scan-*"):
        for leftover in Path(get_settings().worker_dir).glob(pattern):
            shutil.rmtree(leftover, ignore_errors=True)


def heartbeat(stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            clients.get_redis().set(pipeline.HEARTBEAT_KEY, "1", ex=pipeline.HEARTBEAT_SECONDS)
        except Exception:  # noqa: BLE001
            logger.warning("cannot reach Redis for the heartbeat")
        stop.wait(10)


def inventory(stop: threading.Event, runner: ScanRunner) -> None:
    """Publishes the container list on its own thread, so it stays fresh during long builds."""
    while not stop.is_set():
        try:
            snapshot = runner.collect_inventory()
            if snapshot is not None:
                containers.publish(snapshot)
            else:
                logger.warning("docker did not answer for the container list")
        except Exception:  # noqa: BLE001
            logger.exception("inventory failed")
        try:
            cluster = runner.collect_cluster()
            if cluster is not None:
                kube.publish(cluster)
        except Exception:  # noqa: BLE001
            logger.exception("cluster snapshot failed")
        stop.wait(INVENTORY_SECONDS)


def main() -> None:
    configure_logging(get_settings().log_level)
    stop = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stop.set())

    factory = database._factory()
    runner = ScanRunner(factory)
    with factory() as session:
        interrupted = recover_interrupted(session)
    if interrupted:
        logger.warning("marked %d interrupted job(s) as failed", interrupted)
    clean_workspace()
    threading.Thread(target=heartbeat, args=(stop,), daemon=True).start()
    threading.Thread(target=inventory, args=(stop, runner), daemon=True).start()
    logger.info("worker started")

    while not stop.is_set():
        try:
            with factory() as session:
                job = claim_next(session)
            if job is None:
                stop.wait(POLL_SECONDS)
                continue
            model, job_id = job
            logger.info("running %s %s", model.__tablename__, job_id)
            started = time.monotonic()
            handlers = {
                Build: runner.run_build,
                Deployment: runner.run_deployment,
                ContainerCommand: runner.run_container_command,
                IacRun: runner.run_iac,
                ScanRun: runner.run_scan,
            }
            handlers[model](job_id)
            logger.info("finished %s %s in %.0fs", model.__tablename__, job_id, time.monotonic() - started)
        except Exception:  # noqa: BLE001 - keep the worker alive
            logger.exception("worker loop error")
            stop.wait(POLL_SECONDS)
    logger.info("worker stopped")


if __name__ == "__main__":
    main()
