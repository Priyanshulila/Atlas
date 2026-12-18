"""The scan runner against the real database, with a fake git and Docker. Nothing real is run."""

import json
import os
import uuid
from pathlib import Path

import pytest
from test_runner import GIT_TOKEN, SHA, FakeDocker, clean_state, project, reload  # noqa: F401

from app.core.config import get_settings
from app.models import Build, ScanRun
from app.services import db as database
from app.services.scan_runner import REPORT, ScanRunner

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.environ.get("ATLAS_COMPOSE_PROJECT", "").endswith("-test"),
        reason="empties the user tables; run it with scripts/test.ps1 or scripts/test.sh",
    ),
]

SECRET = "AKIAIOSFODNN7EXAMPLE"
GITLEAKS = json.dumps([{"RuleID": "aws-access-token", "Description": "AWS key", "File": "a.py", "StartLine": 3,
                        "Commit": "abcdef0123456789", "Secret": "REDACTED"}])
TRIVY = json.dumps({"Results": [{"Target": "requirements.txt", "Vulnerabilities": [
    {"VulnerabilityID": "CVE-1", "PkgName": "flask", "InstalledVersion": "0.12", "FixedVersion": "2.2", "Severity": "CRITICAL"},
    {"VulnerabilityID": "CVE-2", "PkgName": "x", "InstalledVersion": "1", "Severity": "LOW"}]}]})


class ScanDocker(FakeDocker):
    def __init__(self):
        super().__init__()
        self.report: str | None = GITLEAKS
        self.tool_code = 0
        self.size = "1000"

    def __call__(self, argv, *, env, stdin, cwd, timeout, on_line, cancelled):
        if argv[:2] == ["docker", "run"] and "--name" in argv and argv[argv.index("--name") + 1].endswith("-step"):
            self.calls.append({"argv": list(argv), "env": env or {}, "stdin": stdin, "timeout": timeout})
            on_line("scanner output")
            return self.tool_code
        if argv[:2] == ["docker", "cp"] and f":/work/{REPORT}" in argv[2]:
            self.calls.append({"argv": list(argv), "env": env or {}, "stdin": stdin, "timeout": timeout})
            if self.report is None:
                return 1
            Path(argv[3]).write_text(self.report)
            return 0
        if argv[:3] == ["docker", "image", "inspect"]:
            self.calls.append({"argv": list(argv), "env": env or {}, "stdin": stdin, "timeout": timeout})
            if argv[-1] not in self.images:
                return 1
            on_line(self.size)
            return 0
        if argv[:2] == ["docker", "save"]:
            self.calls.append({"argv": list(argv), "env": env or {}, "stdin": stdin, "timeout": timeout})
            Path(argv[argv.index("-o") + 1]).write_bytes(b"tar")
            return 0
        return super().__call__(argv, env=env, stdin=stdin, cwd=cwd, timeout=timeout, on_line=on_line, cancelled=cancelled)


@pytest.fixture
def docker():
    return ScanDocker()


@pytest.fixture
def runner(docker):
    return ScanRunner(database._factory(), executor=docker, sleep=lambda _s: None)


def make_scan(project_id, user_id, kind, **fields):
    with database._factory()() as db:
        scan = ScanRun(project_id=project_id, kind=kind, requested_by=user_id, ref=fields.pop("ref", "main"), **fields)
        db.add(scan)
        db.commit()
        return scan.id


def findings(scan_id):
    with database._factory()() as db:
        return db.get(ScanRun, scan_id).findings


def tool_runs(docker):
    return [a for a in docker.ran("docker", "run") if "--rm" in a]


def test_a_secret_scan_checks_history_and_stores_only_locations(runner, docker, project):
    project_id, user_id = project
    scan_id = make_scan(project_id, user_id, "secrets")
    runner.run_scan(scan_id)
    scan = reload(ScanRun, scan_id)
    assert scan.status == "succeeded" and scan.commit_sha == SHA
    assert scan.summary == "1 possible secret(s) found." and scan.counts["high"] == 1
    assert findings(scan_id)[0]["target"] == "a.py" and findings(scan_id)[0]["commit"] == "abcdef012345"
    fetch = docker.ran("git", "-c", "protocol.allow=never", "-c", "protocol.https.allow=always", "-C")
    assert any("--depth" in a and a[a.index("--depth") + 1] == str(get_settings().scan_history_depth) for a in fetch)
    (tool,) = tool_runs(docker)
    assert tool[tool.index("--redact") - 1] == "git" and "--redact" in tool
    assert tool[-1] == "/work" and tool[tool.index("--exit-code") + 1] == "0"
    assert get_settings().gitleaks_image in tool


def test_scanner_containers_are_isolated(runner, docker, project):
    project_id, user_id = project
    runner.run_scan(make_scan(project_id, user_id, "secrets"))
    (tool,) = tool_runs(docker)
    assert tool[tool.index("--cap-drop") + 1] == "ALL" and "no-new-privileges" in tool
    assert "--memory" in tool and "--pids-limit" in tool and "--label" in tool
    assert not any("docker.sock" in a for a in tool) and GIT_TOKEN not in " ".join(tool)
    assert not any(a.startswith("/") and ":" in a and a.split(":")[0].startswith("/") for a in tool if a != "/work")


def test_a_dependency_scan_uses_trivy_with_the_shared_cache(runner, docker, project):
    project_id, user_id = project
    docker.report = TRIVY
    scan_id = make_scan(project_id, user_id, "dependencies")
    runner.run_scan(scan_id)
    scan = reload(ScanRun, scan_id)
    assert scan.status == "succeeded" and scan.counts["critical"] == 1 and scan.counts["low"] == 1
    assert scan.summary == "2 finding(s): 1 critical, 1 low"
    assert [f["id"] for f in findings(scan_id)] == ["CVE-1", "CVE-2"]
    (tool,) = tool_runs(docker)
    assert f"{get_settings().trivy_cache_volume}:/cache" in tool and tool[tool.index("--scanners") + 1] == "vuln,misconfig"
    assert docker.ran("git", "-c", "protocol.allow=never", "-c", "protocol.https.allow=always", "-C")
    fetch = [a for a in docker.argvs() if "fetch" in a]
    assert fetch and fetch[0][fetch[0].index("--depth") + 1] == "1"
    assert ["docker", "volume", "create", get_settings().trivy_cache_volume] in docker.argvs()


def test_an_image_scan_exports_the_image_and_scans_the_file(runner, docker, project):
    project_id, user_id = project
    docker.images.add("web-app:abc")
    docker.report = TRIVY
    with database._factory()() as db:
        build = Build(project_id=project_id, ref="main", trigger="manual", status="succeeded", image_tag="web-app:abc")
        db.add(build)
        db.commit()
        build_id = build.id
    scan_id = make_scan(project_id, user_id, "image", ref="web-app:abc", build_id=build_id)
    runner.run_scan(scan_id)
    assert reload(ScanRun, scan_id).status == "succeeded"
    assert docker.ran("docker", "save")[0][-1] == "web-app:abc"
    (tool,) = tool_runs(docker)
    assert tool[tool.index("--input") + 1] == "/work/image.tar" and "image" in tool
    assert not [a for a in docker.argvs() if a[0] == "git"]  # no repository involved


def test_a_missing_or_oversized_image_fails_clearly(runner, docker, project):
    project_id, user_id = project
    with database._factory()() as db:
        build = Build(project_id=project_id, ref="main", trigger="manual", status="succeeded", image_tag="gone:1")
        db.add(build)
        db.commit()
        build_id = build.id
    scan_id = make_scan(project_id, user_id, "image", build_id=build_id)
    runner.run_scan(scan_id)
    assert "no longer exists" in reload(ScanRun, scan_id).error and tool_runs(docker) == []
    docker.images.add("gone:1")
    docker.size = str(get_settings().scan_max_image_bytes + 1)
    again = make_scan(project_id, user_id, "image", build_id=build_id)
    runner.run_scan(again)
    assert "larger than the scan limit" in reload(ScanRun, again).error and docker.ran("docker", "save") == []


def test_scanner_failures_and_bad_reports_are_reported(runner, docker, project):
    project_id, user_id = project
    docker.tool_code = 125
    scan_id = make_scan(project_id, user_id, "secrets")
    runner.run_scan(scan_id)
    assert "gitleaks failed (exit code 125)" in reload(ScanRun, scan_id).error

    docker.tool_code, docker.report = 0, None
    missing = make_scan(project_id, user_id, "secrets")
    runner.run_scan(missing)
    assert "did not produce a report" in reload(ScanRun, missing).error

    docker.report = "{ not json"
    broken = make_scan(project_id, user_id, "dependencies")
    runner.run_scan(broken)
    run = reload(ScanRun, broken)
    assert run.status == "failed" and "could not be read" in run.error and run.counts is None


def test_a_removed_repository_fails_the_scan(runner, docker, project):
    project_id, user_id = project
    with database._factory()() as db:
        from sqlalchemy import delete

        from app.models import Repository

        db.execute(delete(Repository))
        db.commit()
    scan_id = make_scan(project_id, user_id, "secrets")
    runner.run_scan(scan_id)
    assert "repository was removed" in reload(ScanRun, scan_id).error and docker.calls == []


def test_everything_is_cleaned_up_even_when_the_scan_fails(runner, docker, project):
    project_id, user_id = project
    docker.tool_code = 1
    scan_id = make_scan(project_id, user_id, "secrets")
    runner.run_scan(scan_id)
    removed = [a for a in docker.argvs() if a[:3] == ["docker", "volume", "rm"]]
    assert removed and removed[0][-1].startswith("atlas-iac-")
    assert not any(p.name.startswith("scan-") for p in Path(get_settings().worker_dir).iterdir())
