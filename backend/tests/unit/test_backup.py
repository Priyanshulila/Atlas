import io
import tarfile

import pytest

from app.tools import backup


def make_archive(path, members: dict[str, bytes]):
    with tarfile.open(path, "w:gz") as archive:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))


def test_restore_needs_confirmation(capsys):
    assert backup.main(["restore", "x.tar.gz"]) == 1
    assert "--yes" in capsys.readouterr().err


def test_damaged_member_is_rejected(tmp_path):
    path = tmp_path / "a.tar.gz"
    make_archive(path, {"postgres.dump": b"data"})
    with tarfile.open(path) as archive, pytest.raises(backup.BackupError, match="checksum"):
        backup.extract_verified(archive, "postgres.dump", tmp_path / "out", "0" * 64)


def test_archive_without_manifest_is_rejected(tmp_path):
    path = tmp_path / "a.tar.gz"
    make_archive(path, {"other": b""})
    with tarfile.open(path) as archive, pytest.raises(backup.BackupError, match="manifest"):
        backup.read_manifest(archive)


def test_newer_schema_is_rejected():
    with pytest.raises(backup.BackupError, match="unknown to this code"):
        backup.check_revision_known("9999")


def test_no_secret_is_in_the_settings_allow_list():
    words = ("PASSWORD", "SECRET", "TOKEN", "KEY")
    assert not [name for name in backup.SAFE_SETTINGS if any(w in name for w in words)]
