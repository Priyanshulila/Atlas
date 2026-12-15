import httpx
import pytest

from app.core import crypto
from app.services.integrations import github
from app.services.integrations.github import GitHubClient, GitHubError


# ---- repository names -------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Priyanshulila/Atlas", "Priyanshulila/Atlas"),
        ("https://github.com/Priyanshulila/Atlas.git", "Priyanshulila/Atlas"),
        ("  https://github.com/octo-org/my.repo/  ", "octo-org/my.repo"),
    ],
)
def test_repository_reference_is_normalised(value, expected):
    assert github.parse_repository(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "no-slash",
        "a/b/c",
        "../etc/passwd",
        "owner/..",
        "http://github.com/a/b",
        "https://evil.example/a/b",
        "https://github.com/a/b?x=1",
        "a/b c",
        "a/b#frag",
        "",
    ],
)
def test_bad_repository_references_are_rejected(value):
    with pytest.raises(ValueError):
        github.parse_repository(value)


# ---- encryption -------------------------------------------------------------


def test_encryption_round_trip_and_nothing_readable_in_ciphertext():
    token = "github_pat_" + "a" * 30
    stored = crypto.encrypt(token)
    assert token not in stored
    assert crypto.decrypt(stored) == token


def test_decrypting_with_another_key_fails_cleanly():
    stored = crypto.encrypt("secret-value", key="k" * 40)
    with pytest.raises(crypto.DecryptionFailed):
        crypto.decrypt(stored, key="different-key-" + "z" * 30)


def test_garbage_does_not_decrypt():
    with pytest.raises(crypto.DecryptionFailed):
        crypto.decrypt("not-a-token")


# ---- client against a fake GitHub ------------------------------------------


def client_with(handler) -> GitHubClient:
    return GitHubClient(transport=httpx.MockTransport(handler))


REPO = {
    "full_name": "octo/app",
    "html_url": "https://github.com/octo/app",
    "description": "demo",
    "default_branch": "main",
    "language": "Python",
    "private": False,
    "stargazers_count": 7,
    "open_issues_count": 2,
}


def test_get_repo_sends_token_and_normalises():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("authorization")
        seen["url"] = str(request.url)
        return httpx.Response(200, json=REPO)

    info = client_with(handler).get_repo("octo/app", "tok_123456789")
    assert seen["auth"] == "Bearer tok_123456789"
    assert seen["url"] == "https://api.github.com/repos/octo/app"
    assert info["stars"] == 7 and info["is_private"] is False


def test_public_repo_works_without_a_token():
    def handler(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers
        return httpx.Response(200, json=REPO)

    assert client_with(handler).get_repo("octo/app", None)["default_branch"] == "main"


@pytest.mark.parametrize(
    ("status", "headers", "needle"),
    [
        (401, {}, "rejected the token"),
        (403, {"x-ratelimit-remaining": "0"}, "rate limit"),
        (403, {}, "not allowed"),
        (404, {}, "not found"),
        (301, {}, "moved or renamed"),
        (500, {}, "unexpected error"),
    ],
)
def test_github_errors_become_readable_messages_without_leaking_the_token(status, headers, needle):
    token = "ghp_supersecrettoken123"
    client = client_with(lambda r: httpx.Response(status, headers=headers, text=f"echo {token}"))
    with pytest.raises(GitHubError) as caught:
        client.get_repo("octo/app", token)
    assert needle in caught.value.message
    assert caught.value.status == status
    assert token not in caught.value.message


def test_empty_repository_has_no_commits_instead_of_failing():
    client = client_with(lambda r: httpx.Response(409, json={"message": "Git Repository is empty."}))
    assert client.list_commits("octo/app", None, "main") == []


def test_network_failure_is_reported_as_502():
    def handler(request):
        raise httpx.ConnectError("boom")

    with pytest.raises(GitHubError) as caught:
        client_with(handler).get_repo("octo/app", None)
    assert caught.value.status == 502


def test_commits_and_deployments_are_normalised():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/commits"):
            assert request.url.params["sha"] == "main"
            return httpx.Response(
                200,
                json=[
                    {
                        "sha": "a" * 40,
                        "html_url": "https://github.com/octo/app/commit/" + "a" * 40,
                        "commit": {
                            "message": "Fix bug\n\nlong body",
                            "author": {"name": "Ada", "date": "2026-12-01T10:00:00Z"},
                        },
                        "author": {"login": "ada"},
                    }
                ],
            )
        if path.endswith("/statuses"):
            return httpx.Response(200, json=[{"state": "success", "created_at": "2026-12-01T10:05:00Z"}])
        return httpx.Response(
            200,
            json=[
                {
                    "id": 42,
                    "sha": "a" * 40,
                    "ref": "main",
                    "environment": "production",
                    "creator": {"login": "ada"},
                    "created_at": "2026-12-01T10:01:00Z",
                    "updated_at": "2026-12-01T10:01:00Z",
                }
            ],
        )

    client = client_with(handler)
    commit = client.list_commits("octo/app", None, "main")[0]
    assert commit["author_login"] == "ada" and commit["message"].startswith("Fix bug")
    deployment = client.list_deployments("octo/app", None)[0]
    assert deployment["state"] == "success"
    assert deployment["environment"] == "production"
    assert deployment["updated_at"].minute == 5


def test_push_commit_normalisation():
    commit = github.commit_from_push(
        {
            "id": "b" * 40,
            "message": "x" * 9000,
            "timestamp": "2026-12-02T09:30:00+05:30",
            "url": "https://github.com/octo/app/commit/" + "b" * 40,
            "author": {"name": "Bo", "username": "bo"},
        },
        "main",
    )
    assert len(commit["message"]) == 4000
    assert commit["committed_at"].utcoffset() is not None
