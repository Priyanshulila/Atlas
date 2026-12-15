import io
import os
import tarfile
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.config import get_settings
from app.main import app
from app.services import clients
from app.tools import backup, init

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module", autouse=True)
def initialised():
    init.main()


def test_readiness_against_real_services():
    response = TestClient(app).get("/api/v1/health/ready")
    assert response.status_code == 200, response.json()
    assert set(response.json()["services"]) == {"postgres", "redis", "minio"}


def test_database_is_migrated():
    with clients.get_engine().connect() as connection:
        query = text("SELECT value FROM app_metadata WHERE key = 'schema_created_by'")
        assert connection.execute(query).scalar() == "atlas"


def test_redis_round_trip():
    client = clients.get_redis()
    client.set("atlas:test", "value", ex=30)
    assert client.get("atlas:test") == b"value"
    client.delete("atlas:test")


@pytest.mark.skipif(
    not os.environ.get("ATLAS_COMPOSE_PROJECT", "").endswith("-test"),
    reason="replaces the database; run it with scripts/test.ps1 or scripts/test.sh",
)
def test_backup_and_restore_round_trip(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "BACKUP_DIR", tmp_path)
    bucket = get_settings().minio_bucket
    minio = clients.new_minio()
    marker = f"test-{uuid.uuid4().hex}"
    key = f"tests/{marker} with space.txt"
    insert = text("INSERT INTO app_metadata (key, value) VALUES (:k, 'before')")
    delete = text("DELETE FROM app_metadata WHERE key = :k")
    select = text("SELECT value FROM app_metadata WHERE key = :k")

    try:
        with clients.get_engine().begin() as connection:
            connection.execute(insert, {"k": marker})
        minio.put_object(
            bucket_name=bucket,
            object_name=key,
            data=io.BytesIO(b"artifact"),
            length=8,
            content_type="text/plain",
        )

        path = backup.create_backup()
        with tarfile.open(path) as archive:
            manifest = backup.read_manifest(archive)
        assert get_settings().postgres_password.get_secret_value() not in str(manifest)

        with clients.get_engine().begin() as connection:
            connection.execute(delete, {"k": marker})
        minio.remove_object(bucket_name=bucket, object_name=key)
        clients.get_engine().dispose()

        backup.restore_backup(path.name)

        with clients.get_engine().connect() as connection:
            assert connection.execute(select, {"k": marker}).scalar() == "before"
        restored = minio.get_object(bucket_name=bucket, object_name=key)
        try:
            assert restored.read() == b"artifact"
            assert restored.headers["Content-Type"] == "text/plain"
        finally:
            restored.close()
            restored.release_conn()
    finally:
        with clients.get_engine().begin() as connection:
            connection.execute(delete, {"k": marker})
        minio.remove_object(bucket_name=bucket, object_name=key)
