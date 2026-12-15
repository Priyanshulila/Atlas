"""GitHub REST client and payload normalisation.

Only https://api.github.com is ever contacted: no part of a request URL comes from user input
except a repository name that has been validated by `parse_repository`.
"""

import re
from datetime import datetime
from typing import Any

import httpx

API = "https://api.github.com"
_NAME = r"[A-Za-z0-9_.-]{1,100}"
_MAX_MESSAGE = 4000


class GitHubError(Exception):
    """A failure talking to GitHub. The message is safe to show to users (never contains a token)."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.message = message
        self.status = status


def parse_repository(value: str) -> str:
    """Accepts `owner/name` or `https://github.com/owner/name(.git)`; returns `owner/name`."""
    text = value.strip().removeprefix("https://github.com/").rstrip("/")
    match = re.fullmatch(rf"({_NAME})/({_NAME})", text)
    if not match:
        raise ValueError("Enter a repository as owner/name or a https://github.com/owner/name link")
    owner, name = match.group(1), match.group(2).removesuffix(".git")
    if not name or {owner, name} & {".", ".."}:
        raise ValueError("That is not a valid repository name")
    return f"{owner}/{name}"


def _time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def commit_from_api(item: dict[str, Any], branch: str | None) -> dict[str, Any]:
    commit = item["commit"]
    return {
        "sha": item["sha"],
        "message": commit["message"][:_MAX_MESSAGE],
        "author_name": (commit.get("author") or {}).get("name") or "unknown",
        "author_login": (item.get("author") or {}).get("login"),
        "branch": branch,
        "committed_at": _time(commit["author"]["date"]),
        "url": item.get("html_url"),
    }


def commit_from_push(item: dict[str, Any], branch: str) -> dict[str, Any]:
    author = item.get("author") or {}
    return {
        "sha": item["id"],
        "message": item["message"][:_MAX_MESSAGE],
        "author_name": author.get("name") or "unknown",
        "author_login": author.get("username"),
        "branch": branch,
        "committed_at": _time(item["timestamp"]),
        "url": item.get("url"),
    }


def deployment_normalised(
    deployment: dict[str, Any], state: str, updated_at: str | None
) -> dict[str, Any]:
    return {
        "github_id": deployment["id"],
        "environment": deployment.get("environment") or "unknown",
        "ref": deployment.get("ref") or "",
        "sha": deployment["sha"],
        "state": state,
        "creator": (deployment.get("creator") or {}).get("login"),
        "created_at": _time(deployment["created_at"]),
        "updated_at": _time(updated_at or deployment.get("updated_at") or deployment["created_at"]),
    }


def _failure(response: httpx.Response) -> GitHubError:
    status = response.status_code
    if status == 401:
        return GitHubError("GitHub rejected the token. It may be wrong or expired.", status)
    if status in (403, 429) and response.headers.get("x-ratelimit-remaining") == "0":
        return GitHubError("GitHub's rate limit was reached. Try again later.", status)
    if status == 403:
        return GitHubError("The token is not allowed to read this repository.", status)
    if status == 404:
        return GitHubError(
            "Repository not found. If it is private, add a token that can access it.", status
        )
    if status in (301, 302, 307, 308):
        return GitHubError("The repository was moved or renamed. Connect it by its new name.", status)
    return GitHubError(f"GitHub returned an unexpected error ({status}).", status)


class GitHubClient:
    def __init__(self, transport: httpx.BaseTransport | None = None):
        self._transport = transport

    def _get(self, path: str, token: str | None, params: dict | None = None) -> Any:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "atlas-platform",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            with httpx.Client(
                base_url=API, transport=self._transport, timeout=10, follow_redirects=False
            ) as client:
                response = client.get(path, params=params, headers=headers)
        except httpx.HTTPError as error:
            raise GitHubError("Could not reach GitHub.", 502) from error
        if response.status_code != 200:
            raise _failure(response)
        return response.json()

    def get_repo(self, full_name: str, token: str | None) -> dict[str, Any]:
        data = self._get(f"/repos/{full_name}", token)
        return {
            "full_name": data["full_name"],
            "html_url": data["html_url"],
            "description": data.get("description"),
            "default_branch": data["default_branch"],
            "language": data.get("language"),
            "is_private": bool(data["private"]),
            "stars": data.get("stargazers_count", 0),
            "open_issues": data.get("open_issues_count", 0),
        }

    def list_commits(
        self, full_name: str, token: str | None, branch: str, limit: int = 30
    ) -> list[dict[str, Any]]:
        try:
            items = self._get(
                f"/repos/{full_name}/commits", token, {"sha": branch, "per_page": limit}
            )
        except GitHubError as error:
            if error.status == 409:  # GitHub's answer for a repository with no commits yet
                return []
            raise
        return [commit_from_api(item, branch) for item in items]

    def list_deployments(
        self, full_name: str, token: str | None, limit: int = 10
    ) -> list[dict[str, Any]]:
        results = []
        for deployment in self._get(f"/repos/{full_name}/deployments", token, {"per_page": limit}):
            statuses = self._get(
                f"/repos/{full_name}/deployments/{deployment['id']}/statuses", token, {"per_page": 1}
            )
            state = statuses[0]["state"] if statuses else "pending"
            updated = statuses[0]["created_at"] if statuses else None
            results.append(deployment_normalised(deployment, state, updated))
        return results
