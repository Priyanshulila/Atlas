"""Pipeline API against the real database. The worker is not involved: these tests set the
state a worker would have produced. Only runs in the disposable "-test" Compose project."""

import os
import uuid

import pytest
from sqlalchemy import text

# Fixtures and helpers shared with the GitHub tests (same folder, so importable by file name).
from test_github_api import (  # noqa: F401
    FakeGitHub,
    admin,
    api,
    auth,
    clean_state,
    connect,
    connected,
    deliver,
    fake,
    project,
    push_payload,
)

from app.services import clients, pipeline
from app.services import db as database
from app.worker import claim_next, recover_interrupted

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.environ.get("ATLAS_COMPOSE_PROJECT", "").endswith("-test"),
        reason="empties the user tables; run it with scripts/test.ps1 or scripts/test.sh",
    ),
]

SETTINGS = {"image_repo": "web-app", "test_command": "pytest -q", "container_port": 80, "host_port": 18080}


def url(project, path=""):
    return f"/api/v1/projects/{project['id']}/pipeline{path}"


def configure(api, admin, project, **changes):
    return api.put(url(project, "/settings"), headers=admin, json={**SETTINGS, **changes})


def sql(statement, **params):
    with clients.get_engine().begin() as connection:
        return connection.execute(text(statement), params)


def finish_build(build_id, **fields):
    values = {"status": "succeeded", "image_tag": f"web-app:{str(build_id)[:12]}", "commit_sha": "c" * 40, **fields}
    assignments = ", ".join(f"{key} = :{key}" for key in values)
    sql(f"UPDATE builds SET {assignments} WHERE id = :id", id=build_id, **values)


def start_build(api, headers, project, ref=None):
    return api.post(url(project, "/builds"), headers=headers, json={"ref": ref} if ref else {})


@pytest.fixture
def ready(api, admin, project, connected):
    """A project with a repository and saved pipeline settings."""
    assert configure(api, admin, project).status_code == 200
    return project


# ---- settings ---------------------------------------------------------------


def test_new_project_has_no_pipeline_and_no_worker(api, admin, project):
    body = api.get(url(project), headers=admin).json()
    assert body == {"settings": None, "worker_online": False, "current_deployment": None}


def test_saving_and_reading_settings(api, admin, project):
    response = configure(api, admin, project, dockerfile="docker/Dockerfile", auto_build_branch="main")
    assert response.status_code == 200
    saved = api.get(url(project), headers=admin).json()["settings"]
    assert saved["image_repo"] == "web-app" and saved["dockerfile"] == "docker/Dockerfile"
    assert saved["auto_build_branch"] == "main" and saved["pushes_to_registry"] is False
    assert saved["has_registry_token"] is False and saved["credentials_ok"] is True
    # Saving again updates it rather than failing.
    assert configure(api, admin, project, test_command=None).json()["test_command"] is None


@pytest.mark.parametrize(
    "changes",
    [
        {"image_repo": "Bad Name"},
        {"image_repo": "docker.io/library/app"},
        {"dockerfile": "../Dockerfile"},
        {"context_dir": "/etc"},
        {"test_command": "a\nb"},
        {"host_port": 80},
        {"container_port": None},
        {"auto_build_branch": "--evil"},
        {"image_repo": "ghcr.io/octo/app"},  # a username is required
    ],
)
def test_invalid_settings_are_422(api, admin, project, changes):
    assert configure(api, admin, project, **changes).status_code == 422


def test_two_projects_cannot_share_a_host_port(api, admin, project):
    other = api.post("/api/v1/projects", headers=admin, json={"name": "Other App"}).json()
    assert configure(api, admin, project).status_code == 200
    clash = configure(api, admin, other)
    assert clash.status_code == 409 and "host port" in clash.json()["detail"]
    assert configure(api, admin, other, host_port=18081).status_code == 200


def test_ports_used_by_atlas_are_refused(api, admin, project, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "atlas_reserved_ports", "18080")
    assert configure(api, admin, project).status_code == 422


def test_registry_token_is_encrypted_and_never_returned(api, admin, project):
    token = "ghp_registry_token_value_9999"
    assert api.put(url(project, "/registry-token"), headers=admin, json={"token": token}).status_code == 409
    configure(api, admin, project, image_repo="ghcr.io/octo/app", registry_username="octo")
    response = api.put(url(project, "/registry-token"), headers=admin, json={"token": token})
    assert response.status_code == 200 and response.json()["has_registry_token"] is True
    assert token not in response.text
    assert token not in api.get(url(project), headers=admin).text
    stored = sql("SELECT registry_token_encrypted FROM pipeline_settings").scalar_one()
    assert stored and token not in stored
    assert api.put(url(project, "/registry-token"), headers=admin, json={"token": None}).json()[
        "has_registry_token"
    ] is False


def test_registry_token_is_refused_for_local_images_and_dropped_on_switch(api, admin, project):
    configure(api, admin, project)
    refused = api.put(url(project, "/registry-token"), headers=admin, json={"token": "x" * 20})
    assert refused.status_code == 422
    configure(api, admin, project, image_repo="ghcr.io/octo/app", registry_username="octo")
    api.put(url(project, "/registry-token"), headers=admin, json={"token": "x" * 20})
    configure(api, admin, project)  # back to a local image
    assert sql("SELECT registry_token_encrypted FROM pipeline_settings").scalar_one() is None


# ---- permissions ----------------------------------------------------------------


def test_viewers_and_other_developers_cannot_change_anything(api, admin, project, connected):
    configure(api, admin, project)
    viewer = auth(api, "viewer@example.com", "viewer", admin)
    stranger = auth(api, "dev@example.com", "developer", admin)
    for headers in (viewer, stranger):
        assert configure(api, headers, project).status_code == 403
        assert start_build(api, headers, project).status_code == 403
        assert api.put(url(project, "/registry-token"), headers=headers, json={"token": None}).status_code == 403
        assert api.post(url(project, "/deployments"), headers=headers, json={"build_id": str(uuid.uuid4())}).status_code == 403
        assert api.post(url(project, f"/builds/{uuid.uuid4()}/cancel"), headers=headers).status_code == 403
        assert api.post(url(project, f"/deployments/{uuid.uuid4()}/rollback"), headers=headers).status_code == 403
        # ...but they can look.
        assert api.get(url(project), headers=headers).status_code == 200
        assert api.get(url(project, "/builds"), headers=headers).status_code == 200
        assert api.get(url(project, "/deployments"), headers=headers).status_code == 200


def test_the_project_owner_can_build_and_everything_needs_a_login(api, admin):
    owner = auth(api, "owner@example.com", "developer", admin)
    mine = api.post("/api/v1/projects", headers=owner, json={"name": "Mine"}).json()
    api.post(f"/api/v1/projects/{mine['id']}/repository", headers=owner, json={"repository": "octo/app"})
    assert configure(api, owner, mine).status_code == 200
    assert start_build(api, owner, mine).status_code == 202
    assert api.get(url(mine)).status_code == 401
    assert api.post(url(mine, "/builds"), json={}).status_code == 401


def test_logs_are_only_shown_to_people_who_can_change_the_project(api, admin, ready):
    build = start_build(api, admin, ready).json()
    sql("UPDATE builds SET log = 'secret output' WHERE id = :id", id=build["id"])
    viewer = auth(api, "viewer@example.com", "viewer", admin)
    assert api.get(url(ready, f"/builds/{build['id']}"), headers=admin).json()["log"] == "secret output"
    assert api.get(url(ready, f"/builds/{build['id']}"), headers=viewer).json()["log"] is None
    assert all(b["log"] is None for b in api.get(url(ready, "/builds"), headers=admin).json())


# ---- builds ---------------------------------------------------------------------


def test_build_needs_settings_and_a_repository(api, admin, project):
    assert start_build(api, admin, project).status_code == 409  # no settings
    configure(api, admin, project)
    response = start_build(api, admin, project)
    assert response.status_code == 409 and "repository" in response.json()["detail"]


def test_build_is_queued_for_the_default_branch(api, admin, ready):
    response = start_build(api, admin, ready)
    assert response.status_code == 202
    build = response.json()
    assert build["status"] == "queued" and build["ref"] == "main" and build["trigger"] == "manual"
    assert build["commit_sha"] is None


def test_only_one_unfinished_build_per_project(api, admin, ready):
    first = start_build(api, admin, ready)
    assert first.status_code == 202
    assert start_build(api, admin, ready).status_code == 409
    finish_build(first.json()["id"], status="failed")
    assert start_build(api, admin, ready, "feature/x").status_code == 202


@pytest.mark.parametrize("ref", ["--upload-pack=x", "a..b", "a b", "x;y"])
def test_unsafe_refs_are_rejected(api, admin, ready, ref):
    assert start_build(api, admin, ready, ref).status_code == 422


def test_cancelling_a_queued_build_is_immediate(api, admin, ready):
    build = start_build(api, admin, ready).json()
    cancelled = api.post(url(ready, f"/builds/{build['id']}/cancel"), headers=admin)
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    assert api.post(url(ready, f"/builds/{build['id']}/cancel"), headers=admin).status_code == 409
    assert start_build(api, admin, ready).status_code == 202  # the slot is free again


def test_cancelling_a_running_build_asks_the_worker_to_stop(api, admin, ready):
    build = start_build(api, admin, ready).json()
    sql("UPDATE builds SET status = 'running' WHERE id = :id", id=build["id"])
    response = api.post(url(ready, f"/builds/{build['id']}/cancel"), headers=admin)
    assert response.status_code == 200 and response.json()["status"] == "running"
    assert sql("SELECT cancel_requested FROM builds").scalar_one() is True


def test_builds_are_scoped_to_their_project(api, admin, ready):
    other = api.post("/api/v1/projects", headers=admin, json={"name": "Other App"}).json()
    build = start_build(api, admin, ready).json()
    assert api.get(url(other, f"/builds/{build['id']}"), headers=admin).status_code == 404
    assert api.get(url(ready, f"/builds/{uuid.uuid4()}"), headers=admin).status_code == 404


def test_deleting_the_project_removes_its_pipeline(api, admin, ready):
    build = start_build(api, admin, ready).json()
    finish_build(build["id"])
    api.post(url(ready, "/deployments"), headers=admin, json={"build_id": build["id"]})
    assert api.delete(f"/api/v1/projects/{ready['id']}", headers=admin).status_code == 204
    for table in ("pipeline_settings", "builds", "deployments"):
        assert sql(f"SELECT count(*) FROM {table}").scalar_one() == 0


# ---- deployments and rollback -------------------------------------------------------


def make_succeeded_build(api, admin, project, ref="main"):
    build = start_build(api, admin, project, ref).json()
    finish_build(build["id"])
    return build["id"]


def finish_deployment(deployment_id, **fields):
    values = {"status": "succeeded", **fields}
    assignments = ", ".join(f"{key} = :{key}" for key in values)
    sql(f"UPDATE deployments SET {assignments}, finished_at = now() WHERE id = :id", id=deployment_id, **values)


def test_only_a_successful_build_can_be_deployed(api, admin, ready):
    build = start_build(api, admin, ready).json()
    response = api.post(url(ready, "/deployments"), headers=admin, json={"build_id": build["id"]})
    assert response.status_code == 409 and "succeeded" in response.json()["detail"]
    assert api.post(url(ready, "/deployments"), headers=admin, json={"build_id": str(uuid.uuid4())}).status_code == 404


def test_deploy_queues_a_deployment_and_blocks_a_second(api, admin, ready):
    build_id = make_succeeded_build(api, admin, ready)
    response = api.post(url(ready, "/deployments"), headers=admin, json={"build_id": build_id})
    assert response.status_code == 202
    deployment = response.json()
    assert deployment["status"] == "queued" and deployment["kind"] == "deploy" and deployment["is_current"] is False
    again = api.post(url(ready, "/deployments"), headers=admin, json={"build_id": build_id})
    assert again.status_code == 409


def test_the_running_version_cannot_be_deployed_again(api, admin, ready):
    build_id = make_succeeded_build(api, admin, ready)
    deployment = api.post(url(ready, "/deployments"), headers=admin, json={"build_id": build_id}).json()
    finish_deployment(deployment["id"])
    current = api.get(url(ready), headers=admin).json()["current_deployment"]
    assert current["id"] == deployment["id"] and current["is_current"] is True
    again = api.post(url(ready, "/deployments"), headers=admin, json={"build_id": build_id})
    assert again.status_code == 409 and "already running" in again.json()["detail"]


def test_rollback_redeploys_an_earlier_version(api, admin, ready):
    build_1 = make_succeeded_build(api, admin, ready)
    first = api.post(url(ready, "/deployments"), headers=admin, json={"build_id": build_1}).json()
    finish_deployment(first["id"])
    build_2 = make_succeeded_build(api, admin, ready, "feature/x")
    second = api.post(url(ready, "/deployments"), headers=admin, json={"build_id": build_2}).json()
    finish_deployment(second["id"])
    sql("UPDATE deployments SET superseded_at = now() WHERE id = :id", id=first["id"])

    response = api.post(url(ready, f"/deployments/{first['id']}/rollback"), headers=admin)
    assert response.status_code == 202
    rollback = response.json()
    assert rollback["kind"] == "rollback" and rollback["build_id"] == build_1 and rollback["status"] == "queued"

    history = api.get(url(ready, "/deployments"), headers=admin).json()
    assert [d["kind"] for d in history] == ["rollback", "deploy", "deploy"]


def test_rollback_to_the_running_or_a_failed_version_is_refused(api, admin, ready):
    build_id = make_succeeded_build(api, admin, ready)
    deployment = api.post(url(ready, "/deployments"), headers=admin, json={"build_id": build_id}).json()
    finish_deployment(deployment["id"], status="failed")
    refused = api.post(url(ready, f"/deployments/{deployment['id']}/rollback"), headers=admin)
    assert refused.status_code == 409 and "successfully" in refused.json()["detail"]

    sql("UPDATE deployments SET status = 'succeeded' WHERE id = :id", id=deployment["id"])
    running = api.post(url(ready, f"/deployments/{deployment['id']}/rollback"), headers=admin)
    assert running.status_code == 409 and "already running" in running.json()["detail"]
    assert api.post(url(ready, f"/deployments/{uuid.uuid4()}/rollback"), headers=admin).status_code == 404


def test_deployment_detail_hides_the_log_from_viewers(api, admin, ready):
    build_id = make_succeeded_build(api, admin, ready)
    deployment = api.post(url(ready, "/deployments"), headers=admin, json={"build_id": build_id}).json()
    sql("UPDATE deployments SET log = 'container output' WHERE id = :id", id=deployment["id"])
    viewer = auth(api, "viewer@example.com", "viewer", admin)
    assert api.get(url(ready, f"/deployments/{deployment['id']}"), headers=admin).json()["log"] == "container output"
    assert api.get(url(ready, f"/deployments/{deployment['id']}"), headers=viewer).json()["log"] is None


# ---- webhook-triggered builds -------------------------------------------------------


def push_to(branch, sha):
    payload = push_payload(sha)
    payload["ref"] = f"refs/heads/{branch}"
    payload["after"] = sha
    return payload


def builds(api, admin, project):
    return api.get(url(project, "/builds"), headers=admin).json()


def test_push_to_the_auto_build_branch_queues_a_build_of_that_commit(api, admin, project, connected):
    configure(api, admin, project, auto_build_branch="main")
    sha = "d" * 40
    response = deliver(api, connected, "push", push_to("main", sha))
    assert response.status_code == 202 and response.json()["result"].endswith("build queued")
    (build,) = builds(api, admin, project)
    assert build["ref"] == sha and build["trigger"] == "webhook" and build["status"] == "queued"


def test_second_push_while_building_is_skipped_not_an_error(api, admin, project, connected):
    configure(api, admin, project, auto_build_branch="main")
    deliver(api, connected, "push", push_to("main", "d" * 40))
    response = deliver(api, connected, "push", push_to("main", "e" * 40))
    assert response.status_code == 202 and "skipped" in response.json()["result"]
    assert len(builds(api, admin, project)) == 1


def test_other_branches_tags_and_deleted_branches_do_not_build(api, admin, project, connected):
    configure(api, admin, project, auto_build_branch="main")
    deliver(api, connected, "push", push_to("feature/x", "d" * 40))
    tag = push_to("main", "d" * 40)
    tag["ref"] = "refs/tags/v1"
    deliver(api, connected, "push", tag)
    deleted = push_to("main", "0" * 40)
    assert deliver(api, connected, "push", deleted).status_code == 202
    assert builds(api, admin, project) == []


def test_pushes_do_not_build_unless_auto_build_is_on(api, admin, project, connected):
    configure(api, admin, project)  # no auto_build_branch
    deliver(api, connected, "push", push_to("main", "d" * 40))
    assert builds(api, admin, project) == []


def test_a_forged_push_cannot_start_a_build(api, admin, project, connected):
    configure(api, admin, project, auto_build_branch="main")
    response = deliver(api, connected, "push", push_to("main", "d" * 40), signature="sha256=" + "0" * 64)
    assert response.status_code == 401
    assert builds(api, admin, project) == []


# ---- the worker's queue ---------------------------------------------------------------


def test_worker_claims_jobs_once_and_deployments_first(api, admin, ready):
    build = start_build(api, admin, ready).json()
    finish_build(build["id"])
    deployment = api.post(url(ready, "/deployments"), headers=admin, json={"build_id": build["id"]}).json()
    second = start_build(api, admin, ready, "feature/y").json()

    with database._factory()() as db:
        model, job_id = claim_next(db)
        assert model.__tablename__ == "deployments" and str(job_id) == deployment["id"]
        model, job_id = claim_next(db)
        assert model.__tablename__ == "builds" and str(job_id) == second["id"]
        assert claim_next(db) is None

    assert sql("SELECT status FROM deployments").scalar_one() == "running"
    assert sql("SELECT started_at IS NOT NULL FROM builds WHERE id = :id", id=second["id"]).scalar_one()


def test_interrupted_jobs_are_marked_failed_on_worker_start(api, admin, ready):
    build = start_build(api, admin, ready).json()
    sql("UPDATE builds SET status = 'running' WHERE id = :id", id=build["id"])
    with database._factory()() as db:
        assert recover_interrupted(db) == 1
    row = sql("SELECT status, error, finished_at IS NOT NULL FROM builds").one()
    assert row[0] == "failed" and "worker stopped" in row[1] and row[2]
    assert start_build(api, admin, ready).status_code == 202  # not stuck


def test_worker_heartbeat_controls_the_online_flag(api, admin, project):
    assert api.get(url(project), headers=admin).json()["worker_online"] is False
    clients.get_redis().set(pipeline.HEARTBEAT_KEY, "1", ex=30)
    assert api.get(url(project), headers=admin).json()["worker_online"] is True
