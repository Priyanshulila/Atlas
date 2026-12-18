"""The /cloud endpoint reads the emulators' state from the worker's container snapshot."""

import os
from datetime import UTC, datetime

import pytest
from test_github_api import admin, api, auth, clean_state, fake  # noqa: F401

from app.services import containers, kube

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.environ.get("ATLAS_COMPOSE_PROJECT", "").endswith("-test"),
        reason="empties the user tables; run it with scripts/test.ps1 or scripts/test.sh",
    ),
]


def box(name, cloud, state="running"):
    return {
        "id": name, "name": name, "image": "x", "state": state, "status": "Up", "ports": "", "created": "",
        "managed": False, "project_id": None, "compose_project": "atlas", "cloud": cloud,
        "cpu_percent": None, "memory_bytes": None, "memory_limit_bytes": None,
    }


def publish(*items):
    containers.publish({"taken_at": datetime.now(UTC).isoformat(), "containers": list(items)})


def test_without_a_worker_the_state_is_unknown(api, admin):
    body = api.get("/api/v1/cloud", headers=admin).json()
    assert body["available"] is False
    assert [e["running"] for e in body["emulators"]] == [False] * 4


def test_running_and_stopped_emulators_are_reported(api, admin):
    publish(box("atlas-moto-1", "aws"), box("atlas-fake-gcs-1", "gcp", "exited"))
    body = api.get("/api/v1/cloud", headers=admin).json()
    by_cloud = {e["cloud"]: e for e in body["emulators"]}
    assert body["available"] is True
    assert by_cloud["aws"]["running"] is True and by_cloud["aws"]["terraform"] is True
    assert by_cloud["gcp"]["running"] is False and by_cloud["gcp"]["state"] == "exited"
    assert by_cloud["azure"]["running"] is False and by_cloud["azure"]["state"] is None
    assert by_cloud["azure"]["terraform"] is False
    assert [(e["key"], e["tool"]) for e in body["environments"]] == [
        ("aws-local", "terraform"), ("gcp-local", "terraform"), ("k8s-local", "kubernetes"),
    ]


def test_any_signed_in_user_can_read_it_but_nobody_else(api, admin):
    viewer = auth(api, "viewer@example.com", "viewer", admin)
    assert api.get("/api/v1/cloud", headers=viewer).status_code == 200
    assert api.get("/api/v1/cloud").status_code == 401


def test_a_container_that_merely_claims_a_cloud_name_is_not_an_emulator(api, admin):
    publish(box("moto", None))  # right name, no label
    body = api.get("/api/v1/cloud", headers=admin).json()
    assert not any(e["running"] for e in body["emulators"])


def test_the_cluster_is_not_running_without_a_snapshot(api, admin):
    body = api.get("/api/v1/cloud/kubernetes", headers=admin).json()
    assert body["running"] is False and body["pods"] == [] and body["nodes"] == []


def test_the_cluster_snapshot_is_served_to_any_signed_in_user(api, admin):
    kube.publish({
        "taken_at": "2026-12-17T10:00:00+00:00",
        "nodes": [{"name": "n1", "ready": True, "version": "v1.34.1"}],
        "deployments": [{"namespace": "demo", "name": "web", "ready": 1, "desired": 2}],
        "pods": [{"namespace": "demo", "name": "web-1", "phase": "Running", "ready": True, "restarts": 0}],
        "pods_total": 1,
    })
    viewer = auth(api, "viewer@example.com", "viewer", admin)
    body = api.get("/api/v1/cloud/kubernetes", headers=viewer).json()
    assert body["running"] is True and body["deployments"][0]["desired"] == 2 and body["pods_total"] == 1
    assert api.get("/api/v1/cloud/kubernetes").status_code == 401
