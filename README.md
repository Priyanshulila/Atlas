# ATLAS

A portable, self-hosted DevOps management platform: connect repositories, build and deploy,
manage containers, infrastructure and clouds, and watch it all from one place.

**Status: Phase 9 done (see the roadmap).** Working today: the container stack
(PostgreSQL, Redis, MinIO), a FastAPI backend with migrations, registration and login, role-based
access (admin / developer / viewer), project and user management, a dark dashboard, GitHub
repositories with commit and deployment tracking and signed webhooks, a build worker that builds
Docker images, runs tests, pushes to ghcr.io and deploys with rollback, tests, and
backup/restore between computers. Nothing else is built yet; see the [roadmap](#roadmap).

GitHub setup, tokens and webhooks: [docs/GITHUB.md](docs/GITHUB.md).
Build, push, deploy and rollback (and the Docker-socket risk): [docs/CICD.md](docs/CICD.md).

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

More detail: [architecture](docs/ARCHITECTURE.md) · [moving to another computer](docs/PORTABILITY.md) · [security notes](docs/SECURITY.md)

## Requirements

| | Minimum |
|---|---|
| Docker | Docker Desktop (Windows/macOS) or Docker Engine + Compose v2 (Linux) |
| RAM given to Docker | 3 GB (Phase 0 idles around 200 MB) |
| Disk | 5 GB for images and volumes |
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
  scripts/             setup, test, backup, restore, cleanup, worker (.ps1 and .sh)
  docs/                architecture, portability, security, GitHub, CI/CD, containers, infrastructure, cloud emulators, scanning and audit
  .github/workflows/   runs ATLAS's own tests on GitHub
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
| 10 | Documentation and release | |

## Troubleshooting

- **Port already in use**: change `FRONTEND_PORT`, `BACKEND_PORT` or `MINIO_CONSOLE_PORT` in `.env`, then run setup again.
- **`.env` is missing but the data volume exists**: setup refuses to continue, since new passwords cannot open the old database. Restore your `.env`, or run `cleanup -Volumes -Yes` to start empty.
- **Script blocked on Windows**: run it as shown above with `-ExecutionPolicy Bypass`.
- **Docker is not running**: start Docker Desktop and wait until it says it is running.
