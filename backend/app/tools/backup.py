"""Portable backup and restore of PostgreSQL and MinIO.

One implementation for every operating system; the shell scripts only call this.

Archive layout (tar.gz):
    manifest.json     versions, non-secret settings, checksums, object index
    postgres.dump     pg_dump custom format
    objects/<n>       one file per MinIO object; real names live in the manifest

Secrets from .env are never written to the archive.
"""

import argparse
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text

from app.core.config import Settings, get_settings
from app.services.clients import get_engine, new_minio
from app.tools.init import ensure_bucket, migrate

FORMAT_VERSION = 1
BACKUP_DIR = Path(os.environ.get("BACKUP_DIR", "/backups"))
# Allow-list: anything not named here is left out, so new secrets cannot leak by default.
SAFE_SETTINGS = (
    "ATLAS_ENV",
    "LOG_LEVEL",
    "FRONTEND_PORT",
    "BACKEND_PORT",
    "MINIO_CONSOLE_PORT",
    "POSTGRES_DB",
    "MINIO_BUCKET",
)


class BackupError(Exception):
    pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def pg_env(settings: Settings) -> dict[str, str]:
    """Connection details go through the environment, never the command line."""
    return {
        **os.environ,
        "PGHOST": settings.postgres_host,
        "PGPORT": str(settings.postgres_port),
        "PGUSER": settings.postgres_user,
        "PGDATABASE": settings.postgres_db,
        "PGPASSWORD": settings.postgres_password.get_secret_value(),
    }


def run_pg(args: list[str], settings: Settings) -> None:
    result = subprocess.run(args, env=pg_env(settings), capture_output=True, text=True)
    if result.returncode != 0:
        raise BackupError(f"{args[0]} failed: {result.stderr.strip()}")


def current_revision() -> str | None:
    with get_engine().connect() as connection:
        return connection.execute(text("SELECT version_num FROM alembic_version")).scalar()


def create_backup() -> Path:
    settings = get_settings()
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    target = BACKUP_DIR / f"atlas-backup-{stamp}.tar.gz"
    partial = target.with_name(target.name + ".partial")

    try:
        with tempfile.TemporaryDirectory() as tmp, tarfile.open(partial, "w:gz") as archive:
            work = Path(tmp)
            dump = work / "postgres.dump"
            run_pg(["pg_dump", "--format=custom", f"--file={dump}"], settings)
            archive.add(dump, arcname="postgres.dump")

            client = new_minio()
            bucket = settings.minio_bucket
            objects = []
            listing = client.list_objects(bucket_name=bucket, recursive=True)
            for index, item in enumerate(listing):
                local = work / "object"
                client.fget_object(
                    bucket_name=bucket, object_name=item.object_name, file_path=str(local)
                )
                stat = client.stat_object(bucket_name=bucket, object_name=item.object_name)
                member = f"objects/{index}"
                archive.add(local, arcname=member)
                objects.append(
                    {
                        "member": member,
                        "key": item.object_name,
                        "content_type": stat.content_type or "application/octet-stream",
                        "size": local.stat().st_size,
                        "sha256": sha256_file(local),
                    }
                )
                local.unlink()

            manifest = {
                "format_version": FORMAT_VERSION,
                "created_at": stamp,
                "schema_revision": current_revision(),
                "bucket": bucket,
                "settings": {k: os.environ[k] for k in SAFE_SETTINGS if k in os.environ},
                "postgres_sha256": sha256_file(dump),
                "objects": objects,
            }
            data = json.dumps(manifest, indent=2).encode()
            info = tarfile.TarInfo("manifest.json")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)

    print(f"Backup written: backups/{target.name} ({len(objects)} object(s))")
    return target


def extract_verified(archive: tarfile.TarFile, member: str, dest: Path, sha256: str) -> None:
    """Copy one named member to a path we choose (no archive-controlled paths)."""
    try:
        source = archive.extractfile(member)
    except KeyError:
        source = None
    if source is None:
        raise BackupError(f"backup is missing {member}")
    with source, dest.open("wb") as out:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            out.write(chunk)
    if sha256_file(dest) != sha256:
        raise BackupError(f"checksum mismatch for {member}: the backup is damaged")


def read_manifest(archive: tarfile.TarFile) -> dict:
    try:
        handle = archive.extractfile("manifest.json")
    except KeyError:
        handle = None
    if handle is None:
        raise BackupError("not an ATLAS backup: manifest.json is missing")
    manifest = json.load(handle)
    if manifest.get("format_version") != FORMAT_VERSION:
        raise BackupError(f"unsupported backup format: {manifest.get('format_version')}")
    return manifest


def check_revision_known(revision: str | None) -> None:
    scripts = ScriptDirectory.from_config(Config("alembic.ini"))
    known = {script.revision for script in scripts.walk_revisions()}
    if revision not in known:
        raise BackupError(
            f"backup uses database revision {revision!r}, unknown to this code. "
            "Update ATLAS (git pull) before restoring."
        )


def restore_backup(name: str) -> None:
    settings = get_settings()
    path = BACKUP_DIR / Path(name).name
    if not path.is_file():
        raise BackupError(f"no such file: backups/{path.name}")

    with tarfile.open(path, "r:gz") as archive, tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        manifest = read_manifest(archive)
        check_revision_known(manifest["schema_revision"])

        # Verify everything before changing anything.
        dump = work / "postgres.dump"
        extract_verified(archive, "postgres.dump", dump, manifest["postgres_sha256"])
        files = []
        for index, entry in enumerate(manifest["objects"]):
            local = work / f"object-{index}"
            extract_verified(archive, entry["member"], local, entry["sha256"])
            files.append((entry, local))

        # Replace the schema in a single transaction: all of it applies, or none.
        sql = work / "restore.sql"
        run_pg(
            ["pg_restore", "--no-owner", "--no-privileges", f"--file={sql}", str(dump)], settings
        )
        run_pg(
            [
                "psql",
                "--no-psqlrc",
                "--quiet",
                "--single-transaction",
                "--set=ON_ERROR_STOP=1",
                "--command=DROP SCHEMA public CASCADE",
                "--command=CREATE SCHEMA public",
                f"--file={sql}",
            ],
            settings,
        )
        migrate()

        ensure_bucket()
        client = new_minio()
        for entry, local in files:
            client.fput_object(
                bucket_name=settings.minio_bucket,
                object_name=entry["key"],
                file_path=str(local),
                content_type=entry["content_type"],
            )

    print(f"Restore complete: database and {len(files)} object(s)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="atlas-backup")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("create", help="write a new backup to ./backups")
    restore = sub.add_parser("restore", help="restore a file from ./backups")
    restore.add_argument("file")
    restore.add_argument("--yes", action="store_true", help="confirm that data will be replaced")
    args = parser.parse_args(argv)

    try:
        if args.action == "create":
            create_backup()
        elif not args.yes:
            raise BackupError("restore replaces the current database; pass --yes to confirm")
        else:
            restore_backup(args.file)
    except (BackupError, tarfile.TarError, OSError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
