from fastapi import APIRouter
from pydantic import BaseModel

from app.api.deps import CurrentUser
from app.services import cloud, containers, kube

router = APIRouter(tags=["cloud"])


class EmulatorOut(BaseModel):
    cloud: str
    name: str
    software: str
    terraform: bool
    note: str
    running: bool
    state: str | None


class EnvironmentOut(BaseModel):
    key: str
    label: str
    tool: str  # the one tool that can use it


class CloudOut(BaseModel):
    available: bool  # false when the worker is not running, so nothing can be said about the emulators
    emulators: list[EmulatorOut]
    environments: list[EnvironmentOut]


@router.get("/cloud", response_model=CloudOut)
def get_cloud(_: CurrentUser):
    """Which local cloud emulators are running. Read from the worker's container snapshot."""
    try:
        snapshot = containers.read_snapshot()
        available = True
    except containers.Unavailable:
        snapshot, available = {"containers": []}, False
    by_cloud = {c["cloud"]: c for c in snapshot["containers"] if c.get("cloud")}
    emulators = []
    for emulator in cloud.EMULATORS:
        found = by_cloud.get(emulator.cloud)
        emulators.append(
            EmulatorOut(
                cloud=emulator.cloud,
                name=emulator.name,
                software=emulator.software,
                terraform=emulator.terraform,
                note=emulator.note,
                running=bool(found and found["state"] == "running"),
                state=found["state"] if found else None,
            )
        )
    return CloudOut(
        available=available,
        emulators=emulators,
        environments=[EnvironmentOut(key=e.key, label=e.label, tool=e.tool) for e in cloud.ENVIRONMENTS.values()],
    )


class NodeOut(BaseModel):
    name: str
    ready: bool
    version: str | None


class DeploymentOut(BaseModel):
    namespace: str
    name: str
    ready: int
    desired: int


class PodOut(BaseModel):
    namespace: str
    name: str
    phase: str
    ready: bool
    restarts: int


class ClusterOut(BaseModel):
    running: bool  # false when there is no fresh snapshot: stopped cluster or no worker
    taken_at: str | None = None
    nodes: list[NodeOut] = []
    deployments: list[DeploymentOut] = []
    pods: list[PodOut] = []
    pods_total: int = 0


@router.get("/cloud/kubernetes", response_model=ClusterOut)
def get_cluster(_: CurrentUser):
    """What is in the local K3s cluster, as last seen by the worker. Read only."""
    snapshot = kube.read()
    return ClusterOut(running=snapshot is not None, **(snapshot or {}))
