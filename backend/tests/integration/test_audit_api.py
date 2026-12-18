"""The audit log against the real database. Only runs in the disposable "-test" Compose project."""

import os

import pytest
from sqlalchemy import text
from test_github_api import admin, api, auth, clean_state, fake  # noqa: F401

from app.services import clients

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.environ.get("ATLAS_COMPOSE_PROJECT", "").endswith("-test"),
        reason="empties the user tables; run it with scripts/test.ps1 or scripts/test.sh",
    ),
]


def events(api, admin, **params):
    response = api.get("/api/v1/audit", headers=admin, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def actions(api, admin, **params):
    return [e["action"] for e in events(api, admin, **params)["events"]]


def test_changes_are_recorded_with_who_and_where_but_reads_are_not(api, admin):
    created = api.post("/api/v1/projects", headers=admin, json={"name": "Web", "description": "x"})
    assert created.status_code == 201
    api.get("/api/v1/projects", headers=admin)
    page = events(api, admin)
    created_event = next(e for e in page["events"] if e["action"] == "POST /projects")
    assert created_event["actor_email"] == "admin@example.com" and created_event["status"] == 201
    assert not any(e["action"].startswith("GET") for e in page["events"])


def test_the_path_ids_are_kept_and_the_body_never_is(api, admin):
    project = api.post("/api/v1/projects", headers=admin, json={"name": "Secretive", "description": "hunter2-body"}).json()
    api.patch(f"/api/v1/projects/{project['id']}", headers=admin, json={"description": "hunter2-patch"})
    page = events(api, admin)
    patch = next(e for e in page["events"] if e["action"] == "PATCH /projects/{project_id}")
    assert patch["project_id"] == project["id"] and project["id"] in patch["detail"]["params"]
    assert "hunter2" not in str(page) and "Secretive" not in str(page)


def test_failed_attempts_are_recorded_too(api, admin):
    api.delete("/api/v1/projects/00000000-0000-0000-0000-000000000001", headers=admin)  # 404
    viewer = auth(api, "viewer@example.com", "viewer", admin)
    api.post("/api/v1/projects", headers=viewer, json={"name": "Not allowed"})  # forbidden for viewers
    rows = events(api, admin)["events"]
    assert any(e["action"] == "DELETE /projects/{project_id}" and e["status"] == 404 for e in rows)
    assert any(e["action"] == "POST /projects" and e["status"] == 403 and e["actor_email"] == "viewer@example.com" for e in rows)


def test_sign_ins_are_recorded_by_email_and_never_with_the_password(api, admin):
    api.post("/api/v1/auth/login", json={"email": "admin@example.com", "password": "Wrong-password-123"})
    api.post("/api/v1/auth/login", json={"email": "Nobody@Example.com", "password": "Wrong-password-456"})
    rows = events(api, admin)["events"]
    failed = [e for e in rows if e["action"] == "auth.login" and e["status"] == 401]
    assert {e["actor_email"] for e in failed} == {"admin@example.com", "nobody@example.com"}
    assert any(e["action"] == "auth.login" and e["status"] == 200 for e in rows)  # the fixture's own login
    assert "Wrong-password" not in str(rows)


def test_webhook_deliveries_are_not_recorded(api, admin):
    api.post("/api/v1/webhooks/github/00000000-0000-0000-0000-000000000001", json={})
    assert not any("webhooks" in a for a in actions(api, admin))


def test_the_log_is_for_administrators_only(api, admin):
    viewer = auth(api, "viewer@example.com", "viewer", admin)
    assert api.get("/api/v1/audit", headers=viewer).status_code == 403
    assert api.get("/api/v1/audit/verify", headers=viewer).status_code == 403
    assert api.get("/api/v1/audit").status_code == 401


def test_paging_and_filters(api, admin):
    for i in range(5):
        api.post("/api/v1/projects", headers=admin, json={"name": f"P{i}"})
    first = events(api, admin, limit=3)
    assert len(first["events"]) == 3 and first["next_before"] == first["events"][-1]["seq"]
    seqs = [e["seq"] for e in first["events"]]
    assert seqs == sorted(seqs, reverse=True)
    second = events(api, admin, limit=3, before=first["next_before"])
    assert all(e["seq"] < first["next_before"] for e in second["events"])
    only = events(api, admin, contains="/PROJECTS")["events"]
    assert only and all("/projects" in e["action"] for e in only)
    assert events(api, admin, contains="%")["events"] == []  # a % typed by the user is not a wildcard
    assert events(api, admin, actor="nobody@example.com")["events"] == []
    assert all(e["actor_email"] == "admin@example.com" for e in events(api, admin, actor="admin@example.com")["events"])


def test_the_chain_verifies_and_the_database_refuses_edits(api, admin):
    api.post("/api/v1/projects", headers=admin, json={"name": "A"})
    api.post("/api/v1/projects", headers=admin, json={"name": "B"})
    body = api.get("/api/v1/audit/verify", headers=admin).json()
    assert body["ok"] is True and body["checked"] >= 3 and len(body["head_hash"]) == 64
    with clients.get_engine().begin() as c:
        with pytest.raises(Exception, match="append-only"):
            c.execute(text("UPDATE audit_events SET action = 'x'"))
    with clients.get_engine().begin() as c:
        with pytest.raises(Exception, match="append-only"):
            c.execute(text("DELETE FROM audit_events"))


def tamper(sql):
    with clients.get_engine().begin() as c:
        c.execute(text("ALTER TABLE audit_events DISABLE TRIGGER audit_events_no_change"))
        c.execute(text(sql))
        c.execute(text("ALTER TABLE audit_events ENABLE TRIGGER audit_events_no_change"))


def test_an_edited_row_is_detected(api, admin):
    api.post("/api/v1/projects", headers=admin, json={"name": "A"})
    api.post("/api/v1/projects", headers=admin, json={"name": "B"})
    rows = events(api, admin)["events"]
    victim = rows[1]["seq"]
    tamper(f"UPDATE audit_events SET actor_email = 'someone-else@example.com' WHERE seq = {victim}")
    body = api.get("/api/v1/audit/verify", headers=admin).json()
    assert body["ok"] is False and body["first_bad_seq"] == victim


def test_a_removed_row_is_detected(api, admin):
    for name in "ABC":
        api.post("/api/v1/projects", headers=admin, json={"name": name})
    victim = events(api, admin)["events"][1]["seq"]
    tamper(f"DELETE FROM audit_events WHERE seq = {victim}")
    body = api.get("/api/v1/audit/verify", headers=admin).json()
    assert body["ok"] is False and body["first_bad_seq"] > victim


def test_concurrent_writers_keep_one_unbroken_chain(api, admin):
    from concurrent.futures import ThreadPoolExecutor

    from app.services import audit
    from app.services import db as database

    def write(i):
        with database._factory()() as db:
            audit.record(db, action=f"test.{i}", status=200)

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(write, range(40)))
    body = api.get("/api/v1/audit/verify", headers=admin).json()
    assert body["ok"] is True and body["checked"] >= 40
