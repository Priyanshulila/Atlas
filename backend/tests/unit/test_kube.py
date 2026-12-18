import json

from app.services import kube


def pod(namespace, name, phase="Running", ready=True, restarts=0):
    return {"kind": "Pod", "metadata": {"namespace": namespace, "name": name},
            "status": {"phase": phase, "containerStatuses": [{"ready": ready, "restartCount": restarts}]}}


def test_counts_apply_and_delete_output_but_not_unchanged_objects():
    lines = [
        "namespace/demo unchanged",
        "deployment.apps/web configured",
        "service/web created (server dry run)",
        'deployment.apps "web" deleted from demo namespace',
        'namespace "demo" deleted',
        "Warning: something",
    ]
    assert kube.count_changes(lines) == 4


def test_counts_diffed_and_listed_objects():
    assert kube.count_diffed(["--- a", "+++ b", "-x", "+++ c"]) == 2
    assert kube.count_listed(["namespace/demo", "deployment.apps/web", "error: nope", ""]) == 2


def test_detects_a_namespace_that_does_not_exist_yet():
    assert kube.missing_namespace(['Error from server (NotFound): namespaces "demo" not found'])
    assert not kube.missing_namespace(['Error from server (NotFound): pods "x" not found'])


def test_reduce_cluster_keeps_only_what_the_ui_shows():
    raw = json.dumps({"items": [
        {"kind": "Node", "metadata": {"name": "n"}, "status": {"conditions": [{"type": "Ready", "status": "False"}]}},
        {"kind": "Deployment", "metadata": {"namespace": "kube-system", "name": "coredns"},
         "spec": {"replicas": 1}, "status": {"readyReplicas": 1}},
        {"kind": "Deployment", "metadata": {"namespace": "demo", "name": "web"}, "spec": {"replicas": 2}, "status": {}},
        pod("kube-system", "dns"), pod("demo", "web-1", "Pending", False, 3),
        {"kind": "Secret", "metadata": {"name": "ignored"}, "data": {"password": "x"}},
    ]})
    snapshot = kube.reduce_cluster(raw)
    assert snapshot["nodes"][0]["ready"] is False
    # user namespaces come before kube-system
    assert [d["name"] for d in snapshot["deployments"]] == ["web", "coredns"]
    assert snapshot["deployments"][0] == {"namespace": "demo", "name": "web", "ready": 0, "desired": 2}
    assert [p["name"] for p in snapshot["pods"]] == ["web-1", "dns"]
    assert snapshot["pods"][0] == {"namespace": "demo", "name": "web-1", "phase": "Pending", "ready": False, "restarts": 3}
    assert snapshot["pods_total"] == 2
    assert "password" not in json.dumps(snapshot)


def test_reduce_cluster_caps_pods_and_rejects_garbage():
    many = json.dumps({"items": [pod("d", f"p{i}") for i in range(kube.MAX_PODS + 20)]})
    snapshot = kube.reduce_cluster(many)
    assert len(snapshot["pods"]) == kube.MAX_PODS and snapshot["pods_total"] == kube.MAX_PODS + 20
    for bad in ("", "nope", "[]", "{}", '{"items": 3}'):
        assert kube.reduce_cluster(bad) is None
