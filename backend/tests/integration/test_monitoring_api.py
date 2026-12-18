"""/metrics (token protected) and the monitoring endpoints, with Prometheus and Loki faked."""

import os
from datetime import UTC, datetime

import httpx
import pytest
from pydantic import SecretStr
from test_github_api import admin, api, auth, clean_state, fake  # noqa: F401

import app.main as main_module
from app.api import monitoring
from app.core.config import get_settings
from app.services import clients, containers, pipeline

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.environ.get("ATLAS_COMPOSE_PROJECT", "").endswith("-test"),
        reason="empties the user tables; run it with scripts/test.ps1 or scripts/test.sh",
    ),
]

TOKEN = "t" * 40


@pytest.fixture
def token(monkeypatch):
    settings = get_settings().model_copy(update={"metrics_token": SecretStr(TOKEN)})
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)


def scrape(api, token_value=TOKEN):
    headers = {"Authorization": f"Bearer {token_value}"} if token_value else {}
    return api.get("/metrics", headers=headers)


def test_metrics_are_off_without_a_configured_token(api):
    assert scrape(api).status_code == 404


def test_metrics_need_the_token(api, token):
    assert scrape(api, None).status_code == 401
    assert scrape(api, "wrong").status_code == 401
    assert scrape(api, TOKEN[:-1]).status_code == 401
    response = scrape(api)
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/plain")


def test_a_user_token_does_not_open_metrics(api, admin, token):
    assert api.get("/metrics", headers=admin).status_code == 401


def test_metrics_report_jobs_worker_and_dependencies(api, token):
    body = scrape(api).text
    assert 'atlas_jobs{kind="builds",status="queued"} 0' in body
    assert 'atlas_jobs{kind="iac_runs",status="failed"} 0' in body
    assert "atlas_worker_up 0" in body and "atlas_queue_depth 0" in body
    assert 'atlas_dependency_up{name="postgres"} 1' in body
    assert "atlas_cluster_up 0" in body
    clients.get_redis().set(pipeline.HEARTBEAT_KEY, "1")
    assert "atlas_worker_up 1" in scrape(api).text


def test_metrics_include_containers_from_the_snapshot_and_no_secrets(api, token):
    containers.publish({
        "taken_at": datetime.now(UTC).isoformat(),
        "containers": [{
            "id": "a", "name": "atlas-web", "image": "x", "state": "running", "status": "Up", "ports": "",
            "created": "", "managed": False, "project_id": None, "compose_project": None, "cloud": None,
            "cpu_percent": 12.5, "memory_bytes": 1000, "memory_limit_bytes": 2000,
        }],
    })
    body = scrape(api).text
    assert 'atlas_container_running{name="atlas-web"} 1' in body
    assert 'atlas_container_cpu_percent{name="atlas-web"} 12.5' in body
    assert 'atlas_container_memory_bytes{name="atlas-web"} 1000' in body
    assert TOKEN not in body and get_settings().jwt_secret.get_secret_value() not in body


def test_metrics_still_answer_when_redis_fails(api, token, monkeypatch):
    # Exactly when a dependency is down the metrics are needed most, so they must not fail with it.
    def broken(*_a, **_k):
        raise ConnectionError("redis is down")

    monkeypatch.setattr(containers, "read_snapshot", broken)
    monkeypatch.setattr(clients, "get_redis", broken)
    response = scrape(api)
    assert response.status_code == 200
    assert "atlas_worker_up 0" in response.text and "atlas_cluster_up 0" in response.text


def test_requests_are_counted_by_template_not_by_real_path(api, admin, token):
    api.get("/api/v1/projects/00000000-0000-0000-0000-000000000001", headers=admin)
    api.get("/no/such/path/with/an/id/123")
    body = scrape(api).text
    assert 'route="/projects/{project_id}"' in body
    assert "00000000-0000-0000-0000-000000000001" not in body and "/no/such/path" not in body
    assert 'route="unmatched"' in body


# ---- monitoring endpoints ------------------------------------------------------------------------


class Reply:
    def __init__(self, payload=None, status=200):
        self.payload, self.status_code = payload, status

    def json(self):
        return self.payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("bad", request=None, response=None)


def fake_backends(monkeypatch, *, up=("prometheus", "alertmanager", "loki", "grafana"), alerts=None, streams=None):
    seen = []

    def get(url, params=None):
        seen.append((url, params))
        name = next((n for n in ("prometheus", "alertmanager", "loki", "grafana") if f"//{n}:" in url), None)
        if name not in up:
            raise httpx.ConnectError("down")
        if url.endswith("/api/v1/alerts"):
            return Reply({"data": {"alerts": alerts or []}})
        if url.endswith("/label/service/values"):
            return Reply({"data": ["backend", "worker"]})
        if url.endswith("/query_range"):
            return Reply({"data": {"result": streams or []}})
        return Reply()

    monkeypatch.setattr(monitoring, "_get", get)
    return seen


def test_status_when_nothing_runs(api, admin, monkeypatch):
    fake_backends(monkeypatch, up=())
    body = api.get("/api/v1/monitoring", headers=admin).json()
    assert body["running"] is False and [c["up"] for c in body["components"]] == [False] * 4 and body["alerts"] == []


def test_status_lists_alerts_firing_first(api, admin, monkeypatch):
    alert = lambda name, state, sev: {  # noqa: E731
        "labels": {"alertname": name, "severity": sev}, "state": state,
        "annotations": {"summary": f"{name} happened"}, "activeAt": "2026-12-18T10:00:00Z",
    }
    fake_backends(monkeypatch, alerts=[alert("B", "pending", "warning"), alert("A", "firing", "critical")])
    viewer = auth(api, "viewer@example.com", "viewer", admin)
    body = api.get("/api/v1/monitoring", headers=viewer).json()
    assert body["running"] is True and [a["name"] for a in body["alerts"]] == ["A", "B"]
    assert body["alerts"][0]["summary"] == "A happened" and body["grafana_port"] == get_settings().grafana_port


def test_status_needs_a_login(api):
    assert api.get("/api/v1/monitoring").status_code == 401


def test_logs_are_for_administrators(api, admin, monkeypatch):
    fake_backends(monkeypatch)
    viewer = auth(api, "viewer@example.com", "viewer", admin)
    assert api.get("/api/v1/monitoring/logs", headers=viewer).status_code == 403
    assert api.get("/api/v1/monitoring/logs").status_code == 401


def test_logs_are_merged_newest_first_and_filtered_here(api, admin, monkeypatch):
    streams = [
        {"values": [["1000000000000000300", "third\n"], ["1000000000000000100", "first ERROR\n"]]},
        {"values": [["1000000000000000200", "second error"]]},
    ]
    seen = fake_backends(monkeypatch, streams=streams)
    body = api.get("/api/v1/monitoring/logs?service=backend", headers=admin).json()
    assert body["services"] == ["backend", "worker"]
    assert [entry["line"] for entry in body["lines"]] == ["third", "second error", "first ERROR"]
    query = next(p for u, p in seen if u.endswith("/query_range"))
    assert query["query"] == '{service="backend"}' and query["direction"] == "backward"

    filtered = api.get("/api/v1/monitoring/logs?contains=error", headers=admin).json()
    assert [entry["line"] for entry in filtered["lines"]] == ["second error", "first ERROR"]


def test_the_service_name_cannot_inject_a_query(api, admin, monkeypatch):
    seen = fake_backends(monkeypatch)
    for bad in ('a"}', "a b", "{x}", "../x", "UP", "a|b"):
        assert api.get("/api/v1/monitoring/logs", params={"service": bad}, headers=admin).status_code == 422
    assert not any(u.endswith("/query_range") for u, _ in seen)


def test_logs_say_clearly_when_loki_is_down(api, admin, monkeypatch):
    fake_backends(monkeypatch, up=("prometheus",))
    response = api.get("/api/v1/monitoring/logs", headers=admin)
    assert response.status_code == 409 and "Loki is not running" in response.json()["detail"]
