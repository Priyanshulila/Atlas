"""Start-up tasks: apply database migrations and create the storage bucket."""

import logging

from alembic import command
from alembic.config import Config

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.services.clients import new_minio

logger = logging.getLogger("atlas.init")


def migrate() -> None:
    command.upgrade(Config("alembic.ini"), "head")


def ensure_bucket() -> None:
    bucket = get_settings().minio_bucket
    client = new_minio()
    if not client.bucket_exists(bucket_name=bucket):
        client.make_bucket(bucket_name=bucket)
        logger.info("created bucket %s", bucket)


def main() -> None:
    configure_logging(get_settings().log_level)
    migrate()
    ensure_bucket()
    logger.info("initialisation complete")


if __name__ == "__main__":
    main()
