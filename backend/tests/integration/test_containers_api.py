"""Container API against the real database and Redis. The worker is not running: each test
publishes the snapshot the worker would have published. Only runs in the "-test" project."""

import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from test_github_api import (  # noqa: F401
    admin,
    api,
    auth,
    clean_state,
    connected,
    fake,
    project,
)
from test_pipeline_api import (  # noqa: F401
    configure,
    finish_build,
    make_succeeded_build,
    ready,
    sql,
    url,
)

from app.services import containers
from app.services import db as database
from app.worker import claim_next

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.environ.get("ATLAS_COMPOSE_PROJECT", "").endswith("-test"),
        reason="empties the user tables; run it with scripts/test.ps1 or scripts/test.sh",
    ),
]


def name_for(project) -> str:
    return f"atlas-app-{project['id'].replace('-', '')[:12]}"


def container(name, state="running", managed=False, project_id=None, **extra):
    return {
        "id": uuid.uuid4().hex[:12],
        "name": name,
        "image": "app:1",
        "state": state,
        "status": "Up 1 minute" if state == "running" else "Exited (0) 1 minute ago",
        "ports": "127.0.0.1:18080->80/tcp",
        "created": "2026-12-15 09:00:00 +0000 UTC",
        "managed": managed,
        "project_id": project_id,
        "compose_project": None,
        "cloud": None,
        "cpu_percent": 1.5 if state == "running" else None,
        "memory_bytes": 10 * 1024**2 if state == "running" else None,
        "memory_limit_bytes": 512 * 1024**2 if state == "running" else None,
        **extra,
    }


def publish(*items, taken_at=None):
    containers.publish(
        {"taken_at": (taken_at or datetime.now(UTC)).isoformat(), "containers": list(items)}
    )


def app_container(project, state="running"):
    return container(name_for(project), state, managed=True, project_id=project["id"])


def control(api, headers, project, action):
    return api.post(f"/api/v1/projects/{project['id']}/container/{action}", headers=headers)


def container_of(api, headers, project):
    return api.get(f"/api/v1/projects/{project['id']}/container", headers=headers).json()


# ---- the host-wide list ---------------------------------------------------------


def test_admin_sees_every_container_with_usage(api, admin, project):
    publish(container("somebody-elses-app"), app_container(project))
    body = api.get("/api/v1/containers", headers=admin).json()
    assert body["available"] is True and body["age_seconds"] in (0, 1, 2)
    assert [c["name"] for c in body["containers"]] == ["somebody-elses-app", name_for(project)]
    other, mine = body["containers"]
    assert other["managed"] is False and mine["managed"] is True
    assert mine["cpu_percent"] == 1.5 and mine["memory_limit_bytes"] == 512 * 1024**2
    assert mine["project_id"] == project["id"]


def test_without_a_worker_the_list_says_unavailable(api, admin):
    body = api.get("/api/v1/containers", headers=admin).json()
    assert body == {"available": False, "age_seconds": None, "containers": []}


def test_a_stale_snapshot_is_not_shown_as_current(api, admin, project):
    publish(app_container(project), taken_at=datetime.now(UTC) - timedelta(seconds=60))
    assert api.get("/api/v1/containers", headers=admin).json()["available"] is False
    assert container_of(api, admin, project)["available"] is False


def test_only_admins_see_the_host_wide_list(api, admin):
    publish(container("x"))
    for role in ("developer", "viewer"):
        headers = auth(api, f"{role}@example.com", role, admin)
        assert api.get("/api/v1/containers", headers=headers).status_code == 403
    assert api.get("/api/v1/containers").status_code == 401


# ---- one project's container ------------------------------------------------------


def test_project_container_is_found_by_labels_and_name(api, admin, project):
    other = api.post("/api/v1/projects", headers=admin, json={"name": "Other App"}).json()
    publish(
        container(name_for(project)),  # right name but not labelled: ignored
        app_container(other),
        app_container(project, "exited"),
    )
    body = container_of(api, admin, project)
    assert body["available"] is True
    assert body["container"]["state"] == "exited" and body["container"]["project_id"] == project["id"]
    assert body["pending"] is None and body["last"] is None


def test_everyone_logged_in_can_read_a_project_container(api, admin, project):
    publish(app_container(project))
    viewer = auth(api, "viewer@example.com", "viewer", admin)
    assert container_of(api, viewer, project)["container"]["state"] == "running"
    assert api.get(f"/api/v1/projects/{project['id']}/container").status_code == 401


def test_unknown_project_is_404(api, admin):
    assert api.get(f"/api/v1/projects/{uuid.uuid4()}/container", headers=admin).status_code == 404


# ---- start and stop -----------------------------------------------------------------


def test_stop_queues_a_command(api, admin, ready):
    publish(app_container(ready))
    response = control(api, admin, ready, "stop")
    assert response.status_code == 202
    command = response.json()
    assert command["action"] == "stop" and command["status"] == "queued" and command["error"] is None
    state = container_of(api, admin, ready)
    assert state["pending"]["id"] == command["id"] and state["last"]["id"] == command["id"]


def test_start_needs_a_stopped_container_and_stop_a_running_one(api, admin, ready):
    publish(app_container(ready, "running"))
    refused = control(api, admin, ready, "start")
    assert refused.status_code == 409 and "already running" in refused.json()["detail"]
    publish(app_container(ready, "exited"))
    refused = control(api, admin, ready, "stop")
    assert refused.status_code == 409 and "not running" in refused.json()["detail"]
    assert control(api, admin, ready, "start").status_code == 202


def test_only_one_action_at_a_time(api, admin, ready):
    publish(app_container(ready))
    assert control(api, admin, ready, "stop").status_code == 202
    assert control(api, admin, ready, "stop").status_code == 409


def test_no_action_while_a_deployment_is_running(api, admin, ready):
    publish(app_container(ready))
    build_id = make_succeeded_build(api, admin, ready)
    api.post(url(ready, "/deployments"), headers=admin, json={"build_id": build_id})
    response = control(api, admin, ready, "stop")
    assert response.status_code == 409 and "in progress" in response.json()["detail"]


def test_no_container_means_nothing_to_control(api, admin, ready):
    other = api.post("/api/v1/projects", headers=admin, json={"name": "Other App"}).json()
    publish(app_container(other), container(name_for(ready)))  # not ours / not labelled
    response = control(api, admin, ready, "stop")
    assert response.status_code == 409 and "Deploy a build first" in response.json()["detail"]


def test_without_a_worker_control_explains_why(api, admin, ready):
    response = control(api, admin, ready, "stop")
    assert response.status_code == 409 and "worker is not running" in response.json()["detail"]


@pytest.mark.parametrize("action", ["restart", "kill", "rm", "STOP", "exec"])
def test_only_start_and_stop_exist(api, admin, ready, action):
    publish(app_container(ready))
    assert control(api, admin, ready, action).status_code == 422
    assert sql("SELECT count(*) FROM container_commands").scalar_one() == 0


def test_viewers_and_other_developers_cannot_control(api, admin, ready):
    publish(app_container(ready))
    viewer = auth(api, "viewer@example.com", "viewer", admin)
    stranger = auth(api, "dev@example.com", "developer", admin)
    for headers in (viewer, stranger):
        assert control(api, headers, ready, "stop").status_code == 403
    assert api.post(f"/api/v1/projects/{ready['id']}/container/stop").status_code == 401
    assert sql("SELECT count(*) FROM container_commands").scalar_one() == 0


def test_the_owner_can_control_their_own_container(api, admin):
    owner = auth(api, "owner@example.com", "developer", admin)
    mine = api.post("/api/v1/projects", headers=owner, json={"name": "Mine"}).json()
    publish(app_container(mine))
    assert control(api, owner, mine, "stop").status_code == 202


def test_deleting_the_project_removes_its_commands(api, admin, ready):
    publish(app_container(ready))
    control(api, admin, ready, "stop")
    api.delete(f"/api/v1/projects/{ready['id']}", headers=admin)
    assert sql("SELECT count(*) FROM container_commands").scalar_one() == 0


def test_worker_takes_container_commands_before_builds(api, admin, ready):
    publish(app_container(ready))
    build = api.post(url(ready, "/builds"), headers=admin, json={}).json()
    command = control(api, admin, ready, "stop").json()
    with database._factory()() as db:
        model, job_id = claim_next(db)
        assert model.__tablename__ == "container_commands" and str(job_id) == command["id"]
        model, job_id = claim_next(db)
        assert model.__tablename__ == "builds" and str(job_id) == build["id"]
