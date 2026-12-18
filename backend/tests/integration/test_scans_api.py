"""Scan API against the real database. No worker is involved. Only runs in the "-test" project."""

import os
import uuid

import pytest
from test_github_api import admin, api, auth, clean_state, connected, fake, project  # noqa: F401

from app.models import Build, ScanRun
from app.services import db as database
from app.worker import claim_next

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.environ.get("ATLAS_COMPOSE_PROJECT", "").endswith("-test"),
        reason="empties the user tables; run it with scripts/test.ps1 or scripts/test.sh",
    ),
]


def url(project, path=""):
    return f"/api/v1/projects/{project['id']}/scans{path}"


def start(api, headers, project, kind, **body):
    return api.post(url(project), headers=headers, json={"kind": kind, **body})


def make_build(project, status="succeeded", image_tag="web-app:abc"):
    with database._factory()() as db:
        build = Build(project_id=uuid.UUID(project["id"]), ref="main", trigger="manual", status=status, image_tag=image_tag)
        db.add(build)
        db.commit()
        return build.id


def test_a_code_scan_is_queued_for_the_default_branch(api, admin, project, connected):
    response = start(api, admin, project, "secrets")
    assert response.status_code == 202
    body = response.json()
    assert body["kind"] == "secrets" and body["status"] == "queued" and body["ref"] == "main" and body["passed"] is None
    assert body["findings"] is None  # lists never carry findings or logs
    assert start(api, admin, project, "dependencies", ref="release/1").json()["ref"] == "release/1"


def test_bad_input_is_refused(api, admin, project, connected):
    assert start(api, admin, project, "malware").status_code == 422
    assert start(api, admin, project, "secrets", ref="-x; rm").status_code == 422
    assert start(api, admin, project, "secrets", ref="a" * 300).status_code == 422


def test_code_scans_need_a_repository(api, admin, project):
    response = start(api, admin, project, "secrets")
    assert response.status_code == 409 and "repository" in response.json()["detail"]


def test_one_scan_of_a_kind_at_a_time(api, admin, project, connected):
    assert start(api, admin, project, "secrets").status_code == 202
    assert start(api, admin, project, "secrets").status_code == 409
    assert start(api, admin, project, "dependencies").status_code == 202


def test_image_scans_use_the_latest_successful_build(api, admin, project):
    assert start(api, admin, project, "image").status_code == 409  # nothing built yet
    make_build(project, status="failed")
    assert start(api, admin, project, "image").status_code == 409
    make_build(project, image_tag="web-app:old")
    newest = make_build(project, image_tag="web-app:new")
    body = start(api, admin, project, "image").json()
    assert body["ref"] == "web-app:new"
    with database._factory()() as db:
        assert db.get(ScanRun, uuid.UUID(body["id"])).build_id == newest


def test_an_image_scan_cannot_name_another_projects_build(api, admin, project):
    other = api.post("/api/v1/projects", headers=admin, json={"name": "Other"}).json()
    foreign = make_build(other)
    assert start(api, admin, project, "image", build_id=str(foreign)).status_code == 409


def test_viewers_can_read_but_not_start(api, admin, project, connected):
    viewer = auth(api, "viewer@example.com", "viewer", admin)
    assert start(api, viewer, project, "secrets").status_code == 403
    assert api.get(url(project), headers=viewer).status_code == 200
    assert api.get(url(project)).status_code == 401


def test_overview_and_detail(api, admin, project, connected):
    scan = start(api, admin, project, "dependencies").json()
    overview = api.get(url(project), headers=admin).json()
    assert overview["has_repository"] is True and overview["has_image"] is False and overview["worker_online"] is False
    assert [s["id"] for s in overview["scans"]] == [scan["id"]]
    with database._factory()() as db:
        row = db.get(ScanRun, uuid.UUID(scan["id"]))
        row.status, row.counts = "succeeded", {"critical": 0, "high": 2, "medium": 0, "low": 0, "unknown": 0}
        row.findings, row.log = [{"id": "CVE-1", "severity": "high"}], "=== trivy\n"
        db.commit()
    detail = api.get(url(project, f"/{scan['id']}"), headers=admin).json()
    assert detail["passed"] is False and detail["findings"] == [{"id": "CVE-1", "severity": "high"}] and "trivy" in detail["log"]
    assert api.get(url(project, f"/{uuid.uuid4()}"), headers=admin).status_code == 404


def test_a_scan_of_another_project_is_not_reachable_through_this_one(api, admin, project, connected):
    other = api.post("/api/v1/projects", headers=admin, json={"name": "Other"}).json()
    scan = start(api, admin, project, "secrets").json()
    assert api.get(url(other, f"/{scan['id']}"), headers=admin).status_code == 404


def test_the_worker_claims_scans(api, admin, project, connected):
    scan = start(api, admin, project, "secrets").json()
    with database._factory()() as db:
        model, job_id = claim_next(db)
    assert model is ScanRun and str(job_id) == scan["id"]
