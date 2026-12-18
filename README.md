# ATLAS

A portable, self-hosted DevOps management platform: connect repositories, build and deploy,
manage containers, infrastructure and clouds, and watch it all from one place.

**Version 1.0.0.** It runs entirely on your own computer with Docker: no cloud account or paid service is needed.

| Area | What works | Details |
|---|---|---|
| Accounts | Registration, login, roles (admin / developer / viewer), projects, users | [below](#using-it) |
| GitHub | Connect repositories, commit and deployment tracking, signed webhooks | [GITHUB.md](docs/GITHUB.md) |
| CI/CD | Build, test, push to ghcr.io, deploy, rollback | [CICD.md](docs/CICD.md) |
| Containers | State and resource use; start and stop what ATLAS deployed | [CONTAINERS.md](docs/CONTAINERS.md) |
| Infrastructure | Terraform, Ansible and Kubernetes manifests with plan, approve, apply | [INFRASTRUCTURE.md](docs/INFRASTRUCTURE.md) |
| Clouds | Local AWS, Google Cloud and Azure Blob emulators (not real clouds) | [CLOUD.md](docs/CLOUD.md) |
| Kubernetes | A local K3s cluster | [KUBERNETES.md](docs/KUBERNETES.md) |
| Monitoring | Prometheus, Grafana, Loki, Alertmanager | [MONITORING.md](docs/MONITORING.md) |
| Security | Secret, dependency and image scans; tamper-evident audit log | [SCANNING.md](docs/SCANNING.md) |
| Portability | Backup and restore between computers | [PORTABILITY.md](docs/PORTABILITY.md) |

ATLAS is built for a single trusted computer or team. Read [the security notes](docs/SECURITY.md) before
exposing it to anyone else: it has no TLS of its own, and the build worker uses the Docker socket.

## Using it

1. Open http://localhost:8080 and choose **Register**. **The first account becomes the administrator**,
   so register yourself before sharing the address with anyone.
2. Later registrations are viewers. Administrators change roles and add or deactivate users on the **Users** page.
3. Set `REGISTRATION_ENABLED=false` in `.env` to stop self-registration; administrators can still add users.

| Role | Can do |
|---|---|
| admin | Everything: manage users and roles, edit or delete any project |
| developer | Create projects; edit or delete the ones they own; read all |
| viewer | Read projects only |

Passwords need 12+ characters and are stored as argon2id hashes. Five failed logins for one email
lock that email for 15 minutes. The full API is documented at http://localhost:8000/docs.

```
Browser -> nginx + React (8080) -> FastAPI (8000) -> PostgreSQL / Redis / MinIO
```

More detail: [architecture](docs/ARCHITECTURE.md) · [moving to another computer](docs/PORTABILITY.md) · [security notes](docs/SECURITY.md) · [development](docs/DEVELOPMENT.md) · [releasing](docs/RELEASING.md) · [changelog](CHANGELOG.md)

## Requirements

| | Minimum |
|---|---|
| Docker | Docker Desktop (Windows/macOS) or Docker Engine + Compose v2 (Linux) |
| RAM given to Docker | 3 GB for the core stack; 6 GB if you also run monitoring and Kubernetes |
| Disk | 5 GB for the core stack; about 10 GB with every optional part |
| Free ports | 8080, 8000, 9001 on localhost (change them in `.env`) |

Nothing else needs installing: Python, Node and every tool run inside containers.

## Quick start

Windows (PowerShell):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
```

Linux / macOS / Git Bash:

```bash
bash scripts/setup.sh
```

Setup creates `.env` with random secrets (only the first time), builds the images and starts everything.
Then open:

| URL | What |
|---|---|
| http://localhost:8080 | The dashboard |
| http://localhost:8000/docs | Interactive API documentation |
| http://localhost:9001 | MinIO console (user and password are in `.env`) |

## Commands

Replace `.ps1` with `.sh` on Linux/macOS (`-Yes` becomes `--yes`).

| Task | Windows | Linux / macOS |
|---|---|---|
| Start / rebuild | `scripts\setup.ps1` | `bash scripts/setup.sh` |
| Run all tests | `scripts\test.ps1` | `bash scripts/test.sh` |
| Back up | `scripts\backup.ps1` | `bash scripts/backup.sh` |
| Restore | `scripts\restore.ps1 backups\FILE.tar.gz -Yes` | `bash scripts/restore.sh backups/FILE.tar.gz --yes` |
| Build worker (off by default) | `scripts\worker.ps1 start` / `stop` / `logs` | `bash scripts/worker.sh start` |
| Monitoring (off by default) | `scripts\monitoring.ps1 start` | `bash scripts/monitoring.sh start` |
| Cloud emulators (off by default) | `scripts\cloud.ps1 start` | `bash scripts/cloud.sh start` |
| Kubernetes (off by default) | `scripts\k8s.ps1 start` | `bash scripts/k8s.sh start` |
| Stop (keeps data) | `scripts\cleanup.ps1` | `bash scripts/cleanup.sh` |
| Delete all data | `scripts\cleanup.ps1 -Volumes -Yes` | `bash scripts/cleanup.sh --volumes --yes` |
| Also remove images | add `-Images` | add `--images` |

Everyday Docker Compose commands work too: `docker compose ps`, `docker compose logs -f backend`.

The tests run in a separate disposable Compose project (`atlas-test`), so they never touch your data.

## Project layout

```
atlas/
  docker-compose.yml   service definitions, health checks, networks, volumes
  .env.example         configuration template (.env is generated, never committed)
  backend/             FastAPI app, Alembic migrations, backup tool, tests
  frontend/            React + TypeScript + Vite + Tailwind, nginx image, tests
  monitoring/          Prometheus, Grafana, Loki, Alloy and Alertmanager configuration
  k8s/                 K3s admission settings
  scripts/             setup, test, backup, restore, cleanup and the optional parts (.ps1 and .sh)
  docs/                architecture, portability, security, GitHub, CI/CD, containers, infrastructure, cloud emulators, scanning and audit
  .github/workflows/   tests and scans on GitHub; publishes images for version tags
  backups/             backup archives (git-ignored)
```

## Roadmap

| Phase | Scope | State |
|---|---|---|
| 0 | Foundation, health checks, portability | **done** |
| 1 | Authentication, dashboard, projects, RBAC | **done** |
| 2 | GitHub integration | **done** |
| 3 | CI/CD engine and rollback | **done** |
| 4 | Container management | **done** |
| 5 | Terraform and Ansible | **done** |
| 6 | AWS, Azure, GCP (local emulators) | **done** |
| 7 | Kubernetes (local K3s) | **done** |
| 8 | Monitoring and logs | **done** |
| 9 | Security scanning and audit logs | **done** |
| 10 | Documentation and release | **done** |

## Troubleshooting

- **Port already in use**: change `FRONTEND_PORT`, `BACKEND_PORT` or `MINIO_CONSOLE_PORT` in `.env`, then run setup again.
- **`.env` is missing but the data volume exists**: setup refuses to continue, since new passwords cannot open the old database. Restore your `.env`, or run `cleanup -Volumes -Yes` to start empty.
- **Script blocked on Windows**: run it as shown above with `-ExecutionPolicy Bypass`.
- **Docker is not running**: start Docker Desktop and wait until it says it is running.
