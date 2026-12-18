"""The local Kubernetes cluster (Phase 7): what the worker sees in it, reduced for the UI.

The cluster is K3s in one container (docker compose profile ``k8s``). Only the worker talks to it,
by running ``kubectl`` inside that container; nothing here has credentials for it.
"""

import json
import re
from datetime import UTC, datetime
from typing import Any

from app.services import clients

SNAPSHOT_KEY = "atlas:cluster"
SNAPSHOT_TTL_SECONDS = 30
MAX_PODS = 300
LABEL = "atlas.cloud=k8s"
ENVIRONMENT = "k8s-local"

# kubectl apply prints "<kind>/<name> created|configured|unchanged"; kubectl delete prints
# '<kind> "<name>" deleted'. A "(server dry run)" suffix may follow.
_APPLIED = re.compile(r"^\S+/\S+ (created|configured|unchanged)\b")
_DELETED = re.compile(r'^\S+ "[^"]+" deleted\b')
_MISSING_NAMESPACE = re.compile(r'namespaces? "[^"]+" not found')


def count_changes(lines: list[str]) -> int:
    """Objects that an apply created, changed or deleted (unchanged ones do not count)."""
    total = 0
    for line in lines:
        line = line.strip()
        applied = _APPLIED.match(line)
        if _DELETED.match(line) or (applied and applied.group(1) != "unchanged"):
            total += 1
    return total


def count_diffed(lines: list[str]) -> int:
    """Objects in a ``kubectl diff`` output: one ``+++`` header each."""
    return sum(1 for line in lines if line.startswith("+++ "))


def count_listed(lines: list[str]) -> int:
    """Objects listed by ``kubectl ... -o name``."""
    return sum(1 for line in lines if re.fullmatch(r"\S+/\S+", line.strip()))


def missing_namespace(lines: list[str]) -> bool:
    return any(_MISSING_NAMESPACE.search(line) for line in lines)


def reduce_cluster(raw: str, now: datetime | None = None) -> dict[str, Any] | None:
    """Turns ``kubectl get nodes,deployments,pods -A -o json`` into the small shape the UI needs."""
    try:
        items = json.loads(raw)["items"]
    except (ValueError, KeyError, TypeError):
        return None
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        return None
    nodes, deployments, pods = [], [], []
    for item in items:
        kind = item.get("kind")
        meta = item.get("metadata") or {}
        status = item.get("status") or {}
        spec = item.get("spec") or {}
        if kind == "Node":
            ready = any(c.get("type") == "Ready" and c.get("status") == "True" for c in status.get("conditions", []))
            nodes.append({"name": meta.get("name", ""), "ready": ready,
                          "version": (status.get("nodeInfo") or {}).get("kubeletVersion")})
        elif kind == "Deployment":
            deployments.append({
                "namespace": meta.get("namespace", ""),
                "name": meta.get("name", ""),
                "ready": int(status.get("readyReplicas") or 0),
                "desired": int(spec.get("replicas") or 0),
            })
        elif kind == "Pod":
            containers = status.get("containerStatuses") or []
            pods.append({
                "namespace": meta.get("namespace", ""),
                "name": meta.get("name", ""),
                "phase": status.get("phase", "Unknown"),
                "ready": bool(containers) and all(c.get("ready") for c in containers),
                "restarts": sum(int(c.get("restartCount") or 0) for c in containers),
            })
    pods.sort(key=lambda p: (p["namespace"] == "kube-system", p["namespace"], p["name"]))
    return {
        "taken_at": (now or datetime.now(UTC)).isoformat(),
        "nodes": nodes,
        "deployments": sorted(deployments, key=lambda d: (d["namespace"] == "kube-system", d["namespace"], d["name"])),
        "pods": pods[:MAX_PODS],
        "pods_total": len(pods),
    }


def publish(snapshot: dict[str, Any]) -> None:
    clients.get_redis().set(SNAPSHOT_KEY, json.dumps(snapshot), ex=SNAPSHOT_TTL_SECONDS)


def read() -> dict[str, Any] | None:
    """The latest snapshot, or None if there is none (cluster stopped, worker off or Redis down)."""
    try:
        raw = clients.get_redis().get(SNAPSHOT_KEY)
    except Exception:  # noqa: BLE001
        return None
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None
