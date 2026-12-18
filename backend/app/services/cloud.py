"""Local stand-ins for cloud providers (Phase 6).

Nothing here talks to a real cloud. Each environment points Terraform at an emulator that runs in
Docker on this computer. The values below are dummies that the emulators accept; they are not
secrets and no real credentials are ever stored or passed.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Environment:
    key: str
    label: str
    cloud: str  # matches the atlas.cloud label on the emulator's container
    env: dict[str, str]
    tool: str = "terraform"  # the only tool that may use this environment


@dataclass(frozen=True)
class Emulator:
    cloud: str
    name: str
    software: str
    terraform: bool  # can a Terraform provider use it?
    note: str


ENVIRONMENTS: dict[str, Environment] = {
    "aws-local": Environment(
        "aws-local",
        "AWS (Moto)",
        "aws",
        {
            "AWS_ENDPOINT_URL": "http://moto:5000",
            "AWS_ACCESS_KEY_ID": "test",
            "AWS_SECRET_ACCESS_KEY": "test",
            "AWS_DEFAULT_REGION": "us-east-1",
        },
    ),
    "gcp-local": Environment(
        "gcp-local",
        "Google Cloud Storage (fake-gcs-server)",
        "gcp",
        {
            "GOOGLE_STORAGE_CUSTOM_ENDPOINT": "http://fake-gcs:4443/storage/v1/",
            "GOOGLE_OAUTH_ACCESS_TOKEN": "fake-local-token",
            "GOOGLE_PROJECT": "local-project",
        },
    ),
    "k8s-local": Environment("k8s-local", "Kubernetes (K3s)", "k8s", {}, "kubernetes"),
}

EMULATORS: list[Emulator] = [
    Emulator(
        "aws", "AWS", "Moto", True,
        "S3, IAM, SQS, DynamoDB, EC2 and many more services, in memory. The Terraform aws provider block "
        "needs s3_use_path_style, skip_credentials_validation and skip_requesting_account_id (docs/CLOUD.md).",
    ),
    Emulator(
        "gcp", "Google Cloud", "fake-gcs-server", True,
        "Cloud Storage only (buckets and objects). Other Google services are not emulated.",
    ),
    Emulator(
        "k8s", "Kubernetes", "K3s", False,
        "A single-node Kubernetes cluster in a privileged container. Used by Kubernetes targets, not by Terraform.",
    ),
    Emulator(
        "azure", "Azure", "Azurite", False,
        "Blob storage data API only. Terraform's azurerm provider needs Azure's management API, "
        "which no free emulator provides, so Azure cannot be used from Terraform here.",
    ),
]

NONE = "none"


def environment_keys() -> list[str]:
    return [NONE, *ENVIRONMENTS]


def get(key: str) -> Environment | None:
    return ENVIRONMENTS.get(key)
