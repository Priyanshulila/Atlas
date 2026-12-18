# Changelog

## 1.0.0

First complete release.

- **Foundation:** Docker Compose stack (PostgreSQL, Redis, MinIO, FastAPI, React), health checks, setup, backup, restore and cleanup scripts for Windows, Linux and macOS.
- **Access:** registration, login with throttling, admin / developer / viewer roles, projects and users.
- **GitHub:** repository connection, commit and deployment tracking, signed webhooks; tokens encrypted at rest.
- **CI/CD:** opt-in build worker that builds, tests, pushes to ghcr.io, deploys and rolls back.
- **Containers:** state and resource view; start and stop for containers ATLAS deployed.
- **Infrastructure as code:** Terraform, Ansible and Kubernetes manifests with plan, approve, apply and encrypted Terraform state.
- **Local clouds and Kubernetes:** Moto, fake-gcs-server, Azurite and K3s, all optional.
- **Monitoring:** optional Prometheus, Alertmanager, Loki, Alloy and Grafana; a Monitoring page.
- **Security:** Gitleaks and Trivy scans; an append-only, hash-chained audit log.
- **Release:** tests and scans in GitHub Actions; images published to ghcr.io for version tags.

Known limits are listed in [docs/SECURITY.md](docs/SECURITY.md#known-limitations).
