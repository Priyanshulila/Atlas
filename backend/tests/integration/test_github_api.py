"""GitHub integration against the real database, with a fake GitHub.

These tests empty the user tables, so they only run in the disposable "-test" Compose project.
"""

import hashlib
import hmac
import json
import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.api.repositories import get_github
from app.core import crypto
from app.main import app
from app.services import clients
from app.services.integrations.github import GitHubError
from app.tools import init

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.environ.get("ATLAS_COMPOSE_PROJECT", "").endswith("-test"),
        reason="empties the user tables; run it with scripts/test.ps1 or scripts/test.sh",
    ),
]

PASSWORD = "a-long-test-password"
TOKEN = "ghp_this_is_a_secret_token_value"


class FakeGitHub:
    """Stands in for GitHubClient. Records tokens it was given."""

    def __init__(self):
        self.tokens = []
        self.missing = False
        self.commit_sha = "c" * 40

    def get_repo(self, full_name, token):
        self.tokens.append(token)
        if self.missing or full_name.endswith("/missing"):
            raise GitHubError("Repository not found. If it is private, add a token.", 404)
        if full_name.endswith("/private") and not token:
            raise GitHubError("Repository not found. If it is private, add a token.", 404)
        return {
            "full_name": full_name,
            "html_url": f"https://github.com/{full_name}",
            "description": "A demo",
            "default_branch": "main",
            "language": "Python",
            "is_private": full_name.endswith("/private"),
            "stars": 3,
            "open_issues": 1,
        }

    def list_commits(self, full_name, token, branch, limit=30):
        from datetime import UTC, datetime

        return [
            {
                "sha": self.commit_sha,
                "message": "Initial commit",
                "author_name": "Ada",
                "author_login": "ada",
                "branch": branch,
                "committed_at": datetime(2026, 12, 1, tzinfo=UTC),
                "url": None,
            }
        ]

    def list_deployments(self, full_name, token, limit=10):
        from datetime import UTC, datetime

        return [
            {
                "github_id": 1,
                "environment": "production",
                "ref": "main",
                "sha": self.commit_sha,
                "state": "success",
                "creator": "ada",
                "created_at": datetime(2026, 12, 1, tzinfo=UTC),
                "updated_at": datetime(2026, 12, 1, 0, 5, tzinfo=UTC),
            }
        ]


@pytest.fixture(autouse=True)
def clean_state():
    init.migrate()
    with clients.get_engine().begin() as connection:
        connection.execute(text("TRUNCATE projects, users, audit_events CASCADE"))
    clients.get_redis().flushdb()


@pytest.fixture
def fake():
    instance = FakeGitHub()
    app.dependency_overrides[get_github] = lambda: instance
    yield instance
    app.dependency_overrides.clear()


@pytest.fixture
def api(fake):
    return TestClient(app)


def auth(api, email, role=None, admin=None):
    if role:
        api.post(
            "/api/v1/users",
            headers=admin,
            json={"email": email, "full_name": email, "password": PASSWORD, "role": role},
        )
    else:
        api.post(
            "/api/v1/auth/register",
            json={"email": email, "full_name": email, "password": PASSWORD},
        )
    token = api.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD}).json()
    return {"Authorization": f"Bearer {token['access_token']}"}


@pytest.fixture
def admin(api):
    return auth(api, "admin@example.com")


@pytest.fixture
def project(api, admin):
    return api.post("/api/v1/projects", headers=admin, json={"name": "Web App"}).json()


def connect(api, headers, project, repository="octo/app", token=None):
    body = {"repository": repository}
    if token:
        body["token"] = token
    return api.post(f"/api/v1/projects/{project['id']}/repository", headers=headers, json=body)


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def deliver(api, connected, event, payload, secret=None, signature=None):
    body = json.dumps(payload).encode()
    headers = {
        "X-GitHub-Event": event,
        "X-Hub-Signature-256": signature or sign(secret or connected["webhook_secret"], body),
        "Content-Type": "application/json",
    }
    return api.post(connected["webhook_path"], content=body, headers=headers)


# ---- connecting -------------------------------------------------------------


def test_connect_stores_repository_and_never_returns_the_token(api, admin, project, fake):
    response = connect(api, admin, project, "https://github.com/octo/app.git", TOKEN)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["full_name"] == "octo/app" and body["has_token"] is True
    assert len(body["webhook_secret"]) == 48
    assert fake.tokens == [TOKEN]

    again = api.get(f"/api/v1/projects/{project['id']}/repository", headers=admin)
    assert again.status_code == 200
    assert "webhook_secret" not in again.json()
    assert TOKEN not in response.text + again.text


def test_token_and_secret_are_encrypted_in_the_database(api, admin, project):
    connect(api, admin, project, token=TOKEN)
    with clients.get_engine().connect() as connection:
        token_col, secret_col = connection.execute(
            text("SELECT token_encrypted, webhook_secret_encrypted FROM repositories")
        ).one()
    assert TOKEN not in token_col
    assert crypto.decrypt(token_col) == TOKEN
    assert len(crypto.decrypt(secret_col)) == 48


def test_public_repo_connects_without_a_token_but_private_needs_one(api, admin, project):
    assert connect(api, admin, project, "octo/private").status_code == 400
    assert connect(api, admin, project, "octo/private", TOKEN).status_code == 201


@pytest.mark.parametrize("value", ["nonsense", "https://evil.example/a/b", "../x/y"])
def test_invalid_repository_reference_is_422(api, admin, project, value):
    assert connect(api, admin, project, value).status_code == 422


def test_unknown_repository_is_a_clear_400(api, admin, project):
    response = connect(api, admin, project, "octo/missing")
    assert response.status_code == 400
    assert "not found" in response.json()["detail"].lower()


def test_second_connection_is_409(api, admin, project):
    assert connect(api, admin, project).status_code == 201
    assert connect(api, admin, project).status_code == 409


def test_only_people_who_can_edit_the_project_can_connect(api, admin, project):
    viewer = auth(api, "viewer@example.com", "viewer", admin)
    other_dev = auth(api, "dev@example.com", "developer", admin)
    assert connect(api, viewer, project).status_code == 403
    assert connect(api, other_dev, project).status_code == 403  # not the owner
    assert api.get(f"/api/v1/projects/{project['id']}/repository", headers=viewer).status_code == 404
    assert connect(api, admin, project).status_code == 201
    # Viewers may read, but not change or sync.
    assert api.get(f"/api/v1/projects/{project['id']}/repository", headers=viewer).status_code == 200
    for method, suffix in (("post", "/sync"), ("post", "/webhook-secret"), ("delete", "")):
        response = getattr(api, method)(f"/api/v1/projects/{project['id']}/repository{suffix}", headers=viewer)
        assert response.status_code == 403
    assert api.get(f"/api/v1/projects/{project['id']}/repository").status_code == 401


def test_replacing_the_token_checks_it_with_github(api, admin, project, fake):
    connect(api, admin, project, "octo/private", TOKEN)
    url = f"/api/v1/projects/{project['id']}/repository/token"
    assert api.put(url, headers=admin, json={"token": None}).status_code == 400  # private needs one
    assert api.put(url, headers=admin, json={"token": "ghp_new_token_value_1"}).json()["has_token"] is True
    assert fake.tokens[-1] == "ghp_new_token_value_1"


def test_disconnect_and_project_deletion_remove_everything(api, admin, project):
    connect(api, admin, project)
    assert api.delete(f"/api/v1/projects/{project['id']}/repository", headers=admin).status_code == 204
    assert api.get(f"/api/v1/projects/{project['id']}/repository", headers=admin).status_code == 404
    connect(api, admin, project)
    api.delete(f"/api/v1/projects/{project['id']}", headers=admin)
    with clients.get_engine().connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM repositories")).scalar() == 0


# ---- sync -------------------------------------------------------------------


def test_sync_pulls_commits_and_deployments_idempotently(api, admin, project):
    connect(api, admin, project)
    base = f"/api/v1/projects/{project['id']}/repository"
    first = api.post(f"{base}/sync", headers=admin).json()
    second = api.post(f"{base}/sync", headers=admin).json()
    assert first == {"commits_added": 1, "deployments_seen": 1}
    assert second["commits_added"] == 0
    assert len(api.get(f"{base}/commits", headers=admin).json()) == 1
    deployments = api.get(f"{base}/deployments", headers=admin).json()
    assert deployments[0]["state"] == "success" and deployments[0]["environment"] == "production"
    assert api.get(base, headers=admin).json()["last_synced_at"] is not None


def test_sync_reports_github_failures(api, admin, project, fake):
    connect(api, admin, project)
    fake.missing = True
    response = api.post(f"/api/v1/projects/{project['id']}/repository/sync", headers=admin)
    assert response.status_code == 400


# ---- webhooks ---------------------------------------------------------------


def push_payload(*shas, ref="refs/heads/main"):
    return {
        "ref": ref,
        "commits": [
            {
                "id": sha,
                "message": f"commit {sha[:4]}",
                "timestamp": "2026-12-02T09:30:00+00:00",
                "url": f"https://github.com/octo/app/commit/{sha}",
                "author": {"name": "Bo", "username": "bo"},
            }
            for sha in shas
        ],
    }


@pytest.fixture
def connected(api, admin, project):
    return {**connect(api, admin, project).json(), "headers": admin, "project": project}


def commits_of(api, connected):
    url = f"/api/v1/projects/{connected['project']['id']}/repository/commits"
    return api.get(url, headers=connected["headers"]).json()


def test_valid_push_stores_commits_once(api, connected):
    payload = push_payload("1" * 40, "2" * 40)
    assert deliver(api, connected, "push", payload).status_code == 202
    assert deliver(api, connected, "push", payload).status_code == 202  # GitHub retries
    stored = commits_of(api, connected)
    assert sorted(c["sha"][0] for c in stored) == ["1", "2"]
    assert stored[0]["branch"] == "main" and stored[0]["author_login"] == "bo"


def test_tag_pushes_are_ignored(api, connected):
    assert deliver(api, connected, "push", push_payload("3" * 40, ref="refs/tags/v1")).json() == {
        "result": "ignored"
    }
    assert commits_of(api, connected) == []


def test_ping_is_answered(api, connected):
    assert deliver(api, connected, "ping", {"zen": "hi"}).json() == {"result": "pong"}


@pytest.mark.parametrize("mode", ["wrong-secret", "no-header", "tampered-body", "bad-format"])
def test_bad_signatures_are_rejected_and_store_nothing(api, connected, mode):
    payload = push_payload("4" * 40)
    body = json.dumps(payload).encode()
    headers = {"X-GitHub-Event": "push", "Content-Type": "application/json"}
    if mode == "wrong-secret":
        headers["X-Hub-Signature-256"] = sign("not-the-secret", body)
    elif mode == "tampered-body":
        headers["X-Hub-Signature-256"] = sign(connected["webhook_secret"], body)
        body = body.replace(b"commit", b"hacked")
    elif mode == "bad-format":
        headers["X-Hub-Signature-256"] = "sha1=abcdef"
    response = api.post(connected["webhook_path"], content=body, headers=headers)
    assert response.status_code == 401
    assert commits_of(api, connected) == []


def test_unknown_repository_gets_the_same_401(api):
    response = api.post(
        "/api/v1/webhooks/github/00000000-0000-0000-0000-000000000000",
        content=b"{}",
        headers={"X-GitHub-Event": "ping", "X-Hub-Signature-256": sign("x", b"{}")},
    )
    assert response.status_code == 401


def test_signed_but_malformed_payload_is_400(api, connected):
    body = b"not json"
    response = api.post(
        connected["webhook_path"],
        content=body,
        headers={"X-GitHub-Event": "push", "X-Hub-Signature-256": sign(connected["webhook_secret"], body)},
    )
    assert response.status_code == 400
    assert deliver(api, connected, "push", {"ref": "refs/heads/main", "commits": [{"nope": 1}]}).status_code == 400


def test_oversized_payload_is_refused(api, connected):
    body = b"x" * (5 * 1024 * 1024 + 1)
    response = api.post(connected["webhook_path"], content=body, headers={"X-GitHub-Event": "push"})
    assert response.status_code == 413


def deployment_payload(state, when, event="deployment_status"):
    deployment = {
        "id": 99,
        "sha": "5" * 40,
        "ref": "main",
        "environment": "staging",
        "creator": {"login": "bo"},
        "created_at": "2026-12-03T10:00:00Z",
    }
    if event == "deployment":
        return {"deployment": deployment}
    return {"deployment": deployment, "deployment_status": {"state": state, "created_at": when}}


def test_deployment_history_follows_status_events_even_out_of_order(api, connected):
    url = f"/api/v1/projects/{connected['project']['id']}/repository/deployments"
    deliver(api, connected, "deployment", deployment_payload(None, None, "deployment"))
    assert api.get(url, headers=connected["headers"]).json()[0]["state"] == "pending"

    deliver(api, connected, "deployment_status", deployment_payload("success", "2026-12-03T10:10:00Z"))
    # A late-arriving older event must not overwrite the newer state.
    deliver(api, connected, "deployment_status", deployment_payload("in_progress", "2026-12-03T10:05:00Z"))
    rows = api.get(url, headers=connected["headers"]).json()
    assert len(rows) == 1 and rows[0]["state"] == "success" and rows[0]["environment"] == "staging"


def test_rotating_the_secret_invalidates_the_old_one(api, connected):
    old = connected["webhook_secret"]
    url = f"/api/v1/projects/{connected['project']['id']}/repository/webhook-secret"
    new = api.post(url, headers=connected["headers"]).json()["webhook_secret"]
    assert new != old
    assert deliver(api, connected, "ping", {}, secret=old).status_code == 401
    assert deliver(api, connected, "ping", {}, secret=new).status_code == 202


def test_secrets_that_cannot_be_decrypted_are_flagged_and_safe(api, connected, monkeypatch):
    """Simulates restoring a backup on a computer with a different ENCRYPTION_KEY."""
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "encryption_key", type(get_settings().encryption_key)("another-key-" + "q" * 30))
    base = f"/api/v1/projects/{connected['project']['id']}/repository"
    assert api.get(base, headers=connected["headers"]).json()["credentials_ok"] is False
    assert deliver(api, connected, "ping", {}, secret=connected["webhook_secret"]).status_code == 401
    # Rotating the webhook secret repairs it.
    api.post(f"{base}/webhook-secret", headers=connected["headers"])
    assert api.get(base, headers=connected["headers"]).json()["credentials_ok"] is True


def test_sync_with_unreadable_token_asks_for_it_again(api, admin, project, monkeypatch):
    connect(api, admin, project, token=TOKEN)
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "encryption_key", type(get_settings().encryption_key)("another-key-" + "q" * 30))
    response = api.post(f"/api/v1/projects/{project['id']}/repository/sync", headers=admin)
    assert response.status_code == 409
    assert "Enter the token again" in response.json()["detail"]
