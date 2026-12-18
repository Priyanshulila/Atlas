"""Infrastructure API against the real database. No worker is involved: tests set the state a
worker would have produced. Only runs in the disposable "-test" Compose project."""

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
from test_pipeline_api import sql

from app.services import db as database
from app.worker import claim_next

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.environ.get("ATLAS_COMPOSE_PROJECT", "").endswith("-test"),
        reason="empties the user tables; run it with scripts/test.ps1 or scripts/test.sh",
    ),
]

DIGEST = "d" * 64


def url(project, path=""):
    return f"/api/v1/projects/{project['id']}/iac{path}"


def make_target(api, headers, project, **changes):
    body = {"name": "network", "tool": "terraform", "directory": "infra", **changes}
    return api.post(url(project, "/targets"), headers=headers, json=body)


@pytest.fixture
def target(api, admin, project, connected):
    response = make_target(api, admin, project)
    assert response.status_code == 201, response.text
    return response.json()


def plan(api, headers, project, target, **body):
    return api.post(url(project, f"/targets/{target['id']}/plan"), headers=headers, json=body)


def finish(run_id, **fields):
    values = {
        "status": "succeeded", "has_changes": True, "summary": "1 to add, 0 to change, 0 to destroy",
        "plan_digest": DIGEST, "commit_sha": "c" * 40, "finished_at": datetime.now(UTC), **fields,
    }
    assignments = ", ".join(f"{key} = :{key}" for key in values)
    sql(f"UPDATE iac_runs SET {assignments} WHERE id = :id", id=run_id, **values)


def planned(api, admin, project, target, **fields):
    run = plan(api, admin, project, target).json()
    finish(run["id"], **fields)
    return run


def apply(api, headers, project, target, run, digest=DIGEST, **body):
    return api.post(
        url(project, f"/targets/{target['id']}/apply"),
        headers=headers,
        json={"plan_id": run["id"], "plan_digest": digest, **body},
    )


# ---- targets ----------------------------------------------------------------------


def test_create_list_update_and_delete_a_target(api, admin, project, target):
    body = api.get(url(project), headers=admin).json()
    assert body["worker_online"] is False and body["has_repository"] is True
    assert [t["name"] for t in body["targets"]] == ["network"]
    assert body["targets"][0]["has_state"] is False and body["targets"][0]["busy"] is False

    updated = api.put(
        url(project, f"/targets/{target['id']}"), headers=admin,
        json={"name": "network", "tool": "terraform", "directory": "infra/prod"},
    )
    assert updated.status_code == 200 and updated.json()["directory"] == "infra/prod"
    assert api.delete(url(project, f"/targets/{target['id']}"), headers=admin).status_code == 204
    assert api.get(url(project), headers=admin).json()["targets"] == []


def test_validation_errors_are_422_and_duplicates_409(api, admin, project, target):
    assert make_target(api, admin, project, name="Bad Name").status_code == 422
    assert make_target(api, admin, project, name="x", directory="../etc").status_code == 422
    assert make_target(api, admin, project, name="x", tool="ansible").status_code == 422  # no playbook
    assert make_target(api, admin, project).status_code == 409


def test_environment_is_chosen_at_creation_and_validated(api, admin, project, connected):
    created = make_target(api, admin, project, name="aws", environment="aws-local")
    assert created.status_code == 201 and created.json()["environment"] == "aws-local"
    assert make_target(api, admin, project, name="odd", environment="azure-local").status_code == 422
    assert make_target(api, admin, project, name="a", tool="ansible", playbook="s.yml", environment="aws-local").status_code == 422
    assert make_target(api, admin, project, name="plain").json()["environment"] == "none"


def test_environment_cannot_change_later(api, admin, project, target):
    body = {"name": "network", "tool": "terraform", "directory": "infra", "environment": "aws-local"}
    assert api.put(url(project, f"/targets/{target['id']}"), headers=admin, json=body).status_code == 409


def test_name_and_tool_cannot_change(api, admin, project, target):
    for change in ({"name": "other"}, {"tool": "ansible", "playbook": "a.yml"}):
        body = {"name": "network", "tool": "terraform", "directory": "infra", **change}
        assert api.put(url(project, f"/targets/{target['id']}"), headers=admin, json=body).status_code == 409


def test_a_target_with_state_is_not_deleted_by_accident(api, admin, project, target):
    sql("INSERT INTO iac_states (target_id, data_encrypted) VALUES (:t, 'x')", t=target["id"])
    refused = api.delete(url(project, f"/targets/{target['id']}"), headers=admin)
    assert refused.status_code == 409 and "state" in refused.json()["detail"]
    assert api.delete(url(project, f"/targets/{target['id']}?discard_state=true"), headers=admin).status_code == 204
    assert sql("SELECT count(*) FROM iac_states").scalar_one() == 0


def test_viewers_and_strangers_cannot_manage_targets(api, admin, project, target):
    viewer = auth(api, "viewer@example.com", "viewer", admin)
    stranger = auth(api, "dev@example.com", "developer", admin)
    for headers in (viewer, stranger):
        assert make_target(api, headers, project, name="x").status_code == 403
        assert api.delete(url(project, f"/targets/{target['id']}"), headers=headers).status_code == 403
        assert plan(api, headers, project, target).status_code == 403
    assert api.get(url(project)).status_code == 401


def test_a_target_of_another_project_is_not_found(api, admin, project, target):
    other = api.post("/api/v1/projects", headers=admin, json={"name": "Other"}).json()
    assert api.delete(url(other, f"/targets/{target['id']}"), headers=admin).status_code == 404
    assert plan(api, admin, other, target).status_code == 404


# ---- plans --------------------------------------------------------------------------


def test_plan_is_queued_against_the_default_branch(api, admin, project, target):
    response = plan(api, admin, project, target)
    assert response.status_code == 202
    run = response.json()
    assert run["action"] == "plan" and run["status"] == "queued" and run["destroy"] is False
    assert run["ref"] == "main" and run["approvable"] is False


def test_a_branch_or_commit_can_be_planned_and_bad_refs_are_refused(api, admin, project, target):
    assert plan(api, admin, project, target, ref="feature/x").json()["ref"] == "feature/x"
    sql("UPDATE iac_runs SET status = 'failed'")
    assert plan(api, admin, project, target, ref="--upload-pack=evil").status_code == 422


def test_one_run_at_a_time_per_target(api, admin, project, target):
    assert plan(api, admin, project, target).status_code == 202
    assert plan(api, admin, project, target).status_code == 409
    second = make_target(api, admin, project, name="other", directory="x").json()
    assert plan(api, admin, project, second).status_code == 202


def test_plans_need_a_repository(api, admin, project):
    target = make_target(api, admin, project).json()  # no repository connected
    response = plan(api, admin, project, target)
    assert response.status_code == 409 and "repository" in response.json()["detail"]


def test_kubernetes_targets_are_created_on_the_local_cluster_and_can_be_destroyed(api, admin, project, connected):
    body = {"name": "web", "tool": "kubernetes", "directory": "k8s", "environment": "k8s-local"}
    created = api.post(url(project, "/targets"), headers=admin, json=body)
    assert created.status_code == 201 and created.json()["environment"] == "k8s-local"
    assert api.post(url(project, "/targets"), headers=admin, json={**body, "name": "x", "environment": "none"}).status_code == 422
    assert api.post(url(project, "/targets"), headers=admin, json={**body, "name": "y", "playbook": "s.yml"}).status_code == 422
    assert make_target(api, admin, project, name="tf", environment="k8s-local").status_code == 422
    assert plan(api, admin, project, created.json(), destroy=True).status_code == 202


def test_only_terraform_and_kubernetes_can_be_destroyed(api, admin, project, connected):
    target = make_target(api, admin, project, name="web", tool="ansible", directory=".", playbook="site.yml").json()
    assert plan(api, admin, project, target, destroy=True).status_code == 409
    assert plan(api, admin, project, target).status_code == 202


# ---- approval --------------------------------------------------------------------------


def test_a_reviewed_plan_can_be_applied_with_its_digest(api, admin, project, target):
    run = planned(api, admin, project, target)
    state = api.get(url(project, f"/runs/{run['id']}"), headers=admin).json()
    assert state["approvable"] is True and state["plan_digest"] == DIGEST

    response = apply(api, admin, project, target, run)
    assert response.status_code == 202
    applied = response.json()
    assert applied["action"] == "apply" and applied["plan_run_id"] == run["id"]
    assert applied["commit_sha"] == "c" * 40 and applied["ref"] == "c" * 40  # the planned commit, not the branch
    # Once an apply exists the plan is spent.
    assert api.get(url(project, f"/runs/{run['id']}"), headers=admin).json()["approvable"] is False


def test_the_wrong_digest_is_not_an_approval(api, admin, project, target):
    run = planned(api, admin, project, target)
    for digest in ("0" * 64, "", DIGEST[:-1]):
        response = apply(api, admin, project, target, run, digest=digest)
        assert response.status_code == 409 and "does not match" in response.json()["detail"]
    assert sql("SELECT count(*) FROM iac_runs WHERE action = 'apply'").scalar_one() == 0


def test_a_newer_plan_makes_the_older_one_unusable(api, admin, project, target):
    old = planned(api, admin, project, target)
    planned(api, admin, project, target)
    response = apply(api, admin, project, target, old)
    assert response.status_code == 409 and "out of date" in response.json()["detail"]


def test_an_old_plan_expires(api, admin, project, target):
    run = planned(api, admin, project, target, finished_at=datetime.now(UTC) - timedelta(hours=25))
    assert apply(api, admin, project, target, run).status_code == 409


@pytest.mark.parametrize("fields", [{"status": "failed"}, {"has_changes": False}])
def test_failed_or_empty_plans_cannot_be_applied(api, admin, project, target, fields):
    run = planned(api, admin, project, target, **fields)
    assert apply(api, admin, project, target, run).status_code == 409


def test_an_apply_cannot_be_used_as_a_plan(api, admin, project, target):
    run = planned(api, admin, project, target)
    applied = apply(api, admin, project, target, run).json()
    finish(applied["id"])
    assert apply(api, admin, project, target, applied).status_code == 409


def test_a_plan_of_another_target_cannot_be_used(api, admin, project, target):
    other = make_target(api, admin, project, name="other", directory="x").json()
    run = planned(api, admin, project, target)
    assert apply(api, admin, project, other, run).status_code == 409


def test_unknown_plan_is_refused(api, admin, project, target):
    assert apply(api, admin, project, target, {"id": str(uuid.uuid4())}).status_code == 409


def test_destroy_needs_the_target_name_typed_in(api, admin, project, target):
    run = plan(api, admin, project, target, destroy=True).json()
    finish(run["id"])
    assert run["destroy"] is True
    for confirm in (None, "", "Network", "other"):
        body = {} if confirm is None else {"confirm_name": confirm}
        response = apply(api, admin, project, target, run, **body)
        assert response.status_code == 409 and "Type the target name" in response.json()["detail"]
    ok = apply(api, admin, project, target, run, confirm_name="network")
    assert ok.status_code == 202 and ok.json()["destroy"] is True


def test_only_people_who_can_change_the_project_can_approve_or_see_plans(api, admin, project, target):
    run = planned(api, admin, project, target)
    viewer = auth(api, "viewer@example.com", "viewer", admin)
    assert apply(api, viewer, project, target, run).status_code == 403
    seen = api.get(url(project, f"/runs/{run['id']}"), headers=viewer).json()
    assert seen["plan_digest"] is None and seen["log"] is None
    listed = api.get(url(project), headers=viewer).json()["runs"][0]
    assert listed["plan_digest"] is None
    assert api.get(url(project, f"/runs/{run['id']}"), headers=admin).json()["log"] == ""


def test_the_owning_developer_can_manage_targets_of_their_own_project(api, admin):
    owner = auth(api, "owner@example.com", "developer", admin)
    mine = api.post("/api/v1/projects", headers=owner, json={"name": "Mine"}).json()
    created = make_target(api, owner, mine)
    assert created.status_code == 201
    assert api.delete(url(mine, f"/targets/{created.json()['id']}"), headers=owner).status_code == 204


def test_worker_takes_iac_runs_after_deployments_and_stops(api, admin, project, target):
    run = plan(api, admin, project, target).json()
    with database._factory()() as db:
        model, job_id = claim_next(db)
        assert model.__tablename__ == "iac_runs" and str(job_id) == run["id"]


def test_deleting_the_project_removes_everything(api, admin, project, target):
    planned(api, admin, project, target)
    sql("INSERT INTO iac_states (target_id, data_encrypted) VALUES (:t, 'x')", t=target["id"])
    api.delete(f"/api/v1/projects/{project['id']}", headers=admin)
    for table in ("iac_targets", "iac_runs", "iac_states"):
        assert sql(f"SELECT count(*) FROM {table}").scalar_one() == 0
