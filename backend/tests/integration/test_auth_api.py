"""API behaviour against the real database and Redis.

These tests empty the users and projects tables, so they only run in the disposable
"-test" Compose project started by scripts/test.ps1 or scripts/test.sh.
"""

import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.main import app
from app.services import clients
from app.tools import init

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.environ.get("ATLAS_COMPOSE_PROJECT", "").endswith("-test"),
        reason="empties the user tables; run it with scripts/test.ps1 or scripts/test.sh",
    ),
]

PASSWORD = "a-long-test-password"


@pytest.fixture(autouse=True)
def clean_state():
    init.migrate()
    with clients.get_engine().begin() as connection:
        connection.execute(text("TRUNCATE projects, users, audit_events CASCADE"))
    clients.get_redis().flushdb()


@pytest.fixture
def api():
    return TestClient(app)


def register(api, email, name="Test User", password=PASSWORD):
    return api.post(
        "/api/v1/auth/register", json={"email": email, "full_name": name, "password": password}
    )


def login(api, email, password=PASSWORD):
    return api.post("/api/v1/auth/login", json={"email": email, "password": password})


def headers_for(api, email):
    token = login(api, email).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def admin(api):
    register(api, "admin@example.com", "Admin")
    return headers_for(api, "admin@example.com")


def make_user(api, admin, email, role):
    response = api.post(
        "/api/v1/users",
        headers=admin,
        json={"email": email, "full_name": email, "password": PASSWORD, "role": role},
    )
    assert response.status_code == 201, response.text
    return headers_for(api, email)


# ---- registration and login -------------------------------------------------


def test_first_user_is_admin_and_later_users_are_viewers(api):
    first = register(api, "first@example.com")
    second = register(api, "second@example.com")
    assert first.status_code == second.status_code == 201
    assert first.json()["role"] == "admin"
    assert second.json()["role"] == "viewer"
    assert "password" not in first.text


def test_email_is_case_insensitive_and_unique(api):
    register(api, "Mixed@Example.com")
    assert register(api, "mixed@example.com").status_code == 409
    assert login(api, "MIXED@example.COM").status_code == 200


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "not-an-email", "full_name": "x", "password": PASSWORD},
        {"email": "a@example.com", "full_name": "x", "password": "short"},
        {"email": "a@example.com", "full_name": "", "password": PASSWORD},
    ],
)
def test_registration_validates_input(api, payload):
    assert api.post("/api/v1/auth/register", json=payload).status_code == 422


def test_login_failures_do_not_reveal_which_part_was_wrong(api):
    register(api, "real@example.com")
    wrong_password = login(api, "real@example.com", "not-the-password")
    unknown_user = login(api, "ghost@example.com")
    assert wrong_password.status_code == unknown_user.status_code == 401
    assert wrong_password.json() == unknown_user.json()


def test_me_requires_a_valid_token(api, admin):
    assert api.get("/api/v1/auth/me").status_code == 401
    assert api.get("/api/v1/auth/me", headers={"Authorization": "Bearer junk"}).status_code == 401
    me = api.get("/api/v1/auth/me", headers=admin)
    assert me.status_code == 200
    assert me.json()["email"] == "admin@example.com"


def test_repeated_failures_lock_the_account_for_a_while(api):
    register(api, "target@example.com")
    for _ in range(5):
        assert login(api, "target@example.com", "wrong-password-x").status_code == 401
    assert login(api, "target@example.com").status_code == 429  # even the right password


def test_successful_login_resets_the_failure_count(api):
    register(api, "reset@example.com")
    for _ in range(4):
        login(api, "reset@example.com", "wrong-password-x")
    assert login(api, "reset@example.com").status_code == 200
    for _ in range(4):
        assert login(api, "reset@example.com", "wrong-password-x").status_code == 401
    assert login(api, "reset@example.com").status_code == 200


def test_registration_can_be_closed_but_the_first_account_still_works(api, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "registration_enabled", False)
    assert register(api, "first@example.com").status_code == 201
    assert register(api, "later@example.com").status_code == 403


# ---- users and RBAC ---------------------------------------------------------


def test_only_admins_manage_users(api, admin):
    viewer = make_user(api, admin, "viewer@example.com", "viewer")
    developer = make_user(api, admin, "dev@example.com", "developer")
    assert api.get("/api/v1/users", headers=admin).status_code == 200
    for headers in (viewer, developer):
        assert api.get("/api/v1/users", headers=headers).status_code == 403
    assert api.get("/api/v1/users").status_code == 401


def test_deactivated_user_loses_access_immediately(api, admin):
    make_user(api, admin, "temp@example.com", "developer")
    headers = headers_for(api, "temp@example.com")
    user_id = next(
        u["id"] for u in api.get("/api/v1/users", headers=admin).json() if u["email"] == "temp@example.com"
    )
    api.patch(f"/api/v1/users/{user_id}", headers=admin, json={"is_active": False})
    assert api.get("/api/v1/auth/me", headers=headers).status_code == 401
    assert login(api, "temp@example.com").status_code == 401


def test_role_change_applies_to_existing_tokens(api, admin):
    developer = make_user(api, admin, "promote@example.com", "developer")
    assert api.get("/api/v1/users", headers=developer).status_code == 403
    user_id = api.get("/api/v1/auth/me", headers=developer).json()["id"]
    api.patch(f"/api/v1/users/{user_id}", headers=admin, json={"role": "admin"})
    assert api.get("/api/v1/users", headers=developer).status_code == 200


def test_last_active_admin_cannot_be_demoted_or_deactivated(api, admin):
    admin_id = api.get("/api/v1/auth/me", headers=admin).json()["id"]
    assert api.patch(f"/api/v1/users/{admin_id}", headers=admin, json={"role": "viewer"}).status_code == 409
    assert api.patch(f"/api/v1/users/{admin_id}", headers=admin, json={"is_active": False}).status_code == 409
    # With a second admin, the first may step down.
    other = make_user(api, admin, "second-admin@example.com", "admin")
    assert api.patch(f"/api/v1/users/{admin_id}", headers=other, json={"role": "viewer"}).status_code == 200


def test_unknown_user_is_404(api, admin):
    response = api.patch(
        "/api/v1/users/00000000-0000-0000-0000-000000000000", headers=admin, json={"role": "viewer"}
    )
    assert response.status_code == 404


# ---- projects ---------------------------------------------------------------


def create_project(api, headers, name="Payments API", description="demo"):
    return api.post("/api/v1/projects", headers=headers, json={"name": name, "description": description})


def test_projects_require_authentication(api):
    assert api.get("/api/v1/projects").status_code == 401
    assert api.post("/api/v1/projects", json={"name": "abc"}).status_code == 401


def test_viewer_can_read_but_not_write(api, admin):
    viewer = make_user(api, admin, "viewer@example.com", "viewer")
    project = create_project(api, admin).json()
    assert create_project(api, viewer, "Mine").status_code == 403
    listed = api.get("/api/v1/projects", headers=viewer).json()
    assert [p["name"] for p in listed] == ["Payments API"]
    assert listed[0]["can_modify"] is False
    assert api.patch(f"/api/v1/projects/{project['id']}", headers=viewer, json={"name": "Hacked"}).status_code == 403
    assert api.delete(f"/api/v1/projects/{project['id']}", headers=viewer).status_code == 403


def test_developer_manages_only_own_projects(api, admin):
    dev_a = make_user(api, admin, "a@example.com", "developer")
    dev_b = make_user(api, admin, "b@example.com", "developer")
    mine = create_project(api, dev_a, "Alpha").json()
    assert mine["can_modify"] is True
    assert mine["owner_name"] == "a@example.com"

    assert api.patch(f"/api/v1/projects/{mine['id']}", headers=dev_b, json={"description": "x"}).status_code == 403
    assert api.delete(f"/api/v1/projects/{mine['id']}", headers=dev_b).status_code == 403
    updated = api.patch(f"/api/v1/projects/{mine['id']}", headers=dev_a, json={"description": "new"})
    assert updated.json()["description"] == "new"
    assert api.patch(f"/api/v1/projects/{mine['id']}", headers=admin, json={"name": "Alpha 2"}).status_code == 200
    assert api.delete(f"/api/v1/projects/{mine['id']}", headers=dev_a).status_code == 204
    assert api.get(f"/api/v1/projects/{mine['id']}", headers=dev_a).status_code == 404


def test_project_names_are_unique_ignoring_case(api, admin):
    assert create_project(api, admin, "Alpha").status_code == 201
    assert create_project(api, admin, "alpha").status_code == 409
    other = create_project(api, admin, "Beta").json()
    assert api.patch(f"/api/v1/projects/{other['id']}", headers=admin, json={"name": "ALPHA"}).status_code == 409


@pytest.mark.parametrize("name", ["ab", "-starts-with-dash", "has/slash", "x" * 65, "<script>alert(1)</script>"])
def test_project_name_validation(api, admin, name):
    assert create_project(api, admin, name).status_code == 422


def test_overview_counts_and_hides_user_count_from_non_admins(api, admin):
    viewer = make_user(api, admin, "viewer@example.com", "viewer")
    create_project(api, admin)
    assert api.get("/api/v1/overview", headers=admin).json() == {"projects": 1, "users": 2}
    assert api.get("/api/v1/overview", headers=viewer).json() == {"projects": 1, "users": None}


def test_malformed_project_id_is_rejected(api, admin):
    assert api.get("/api/v1/projects/not-a-uuid", headers=admin).status_code == 422
