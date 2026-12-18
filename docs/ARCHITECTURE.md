# Architecture

## Overview

```
                    host (127.0.0.1 only)
                         |
   :8080 ----------+     |     +---------- :9001 (MinIO console)
                   |     |     |
            +------v-----v-----v-------------------------------+
            |  network "web"                                   |
            |   frontend (nginx + React)  --/api-->  backend   |
            +--------------------------------------+-----------+
                                                   |
            +--------------------------------------v-----------+
            |  network "data" (internal: no internet, no host) |
            |   postgres        redis        minio             |
            +--------------------------------------------------+
```

- The browser only talks to nginx. nginx serves the React build and proxies `/api`, `/docs` and `/openapi.json` to the backend.
- The backend is the only component that talks to PostgreSQL, Redis and MinIO.
- PostgreSQL and Redis publish no host port at all. MinIO publishes only its console, on localhost.
- The `data` network is `internal`, so these services cannot reach the internet and nothing outside Docker can reach them.

## Components and responsibilities

| Component | Responsibility | Why this choice |
|---|---|---|
| `frontend` | UI. Phase 0: a status page that shows real health data. | React, TypeScript, Vite, Tailwind as specified |
| `backend` | REST API, business logic, migrations, integrations (later phases) | FastAPI gives validation and OpenAPI docs for free |
| `postgres` | System of record: users, projects, deployments, audit log (later) | Transactions and relational integrity |
| `redis` | Login throttling and the worker heartbeat. (The job queue is PostgreSQL, so jobs survive restarts.) | Fast, ephemeral |
| `worker` (profile `ci`) | Runs queued builds, deployments and start/stop commands with git and the Docker CLI, and publishes the container list (every 5 s) to Redis. Off by default; uses the Docker socket. | Same backend code, separate image stage, see [CICD.md](CICD.md) |
| `minio` | Object storage for build artifacts and backups | S3 API, so cloud S3 can replace it later |
| `tools` (profile) | One-off backup/restore runs, using the backend image | One tested implementation for all operating systems |
| `backend-test`, `frontend-test` (profile) | Test runners | Tests run in the same images as production |

## Backend structure

```
backend/app/
  main.py            app factory, router registration
  models.py          SQLAlchemy models: users, projects, repositories, builds, deployments, ...
  worker.py          build worker entry point (Phase 3)
  core/              settings (env only), logging, security (argon2, JWT)
  api/               HTTP layer: routes, schemas (validation), deps (auth, roles)
  services/          clients, users, projects, ratelimit: business rules, no HTTP
  tools/             command-line entry points: init (migrate + bucket), backup
backend/alembic/     database migrations (0001 baseline, 0002 users and projects, 0003 GitHub, 0004 pipeline)
backend/tests/       unit (no services) and integration (real services)
```

## Authentication and access control (Phase 1)

- **Login** returns a signed JWT (HS256, 60 minutes by default). The browser sends it as a `Bearer` header.
- **Every request reloads the user** from PostgreSQL, so deactivating an account or changing a role takes effect immediately, even for tokens already issued.
- **Roles** are enforced on the server (`api/deps.py` and `services/projects.can_modify`). The UI hides what you cannot do, but hiding is only convenience.
- **First user** becomes admin. Creation is serialised with a PostgreSQL advisory lock, so two simultaneous first registrations cannot both become admin. The last active admin cannot be demoted or deactivated.
- **Login throttling** counts failures per email in Redis (5 in 15 minutes). If Redis is down, login is refused rather than left unthrottled.
- **Error messages** for a wrong password and an unknown email are identical, and both take the same time (a dummy hash is verified).

| Table | Columns of note |
|---|---|
| `users` | unique lower-case `email`, `password_hash` (argon2id), `role` (checked), `is_active`, `last_login_at` |
| `projects` | case-insensitive unique `name`, `owner_id` → users (restrict) |

Users are deactivated, never deleted, so project ownership stays intact.

Rules that keep modules decoupled:

1. `api` calls `services`; `services` never import from `api`.
2. Connections to PostgreSQL, Redis and MinIO come only from `services/clients.py`.
3. Dependencies are injected (see `get_checks` in the health route), so tests replace them without patching.
4. Each external integration (GitHub, Docker, AWS, Azure, GCP, Kubernetes) will be its own package under `services/integrations/` behind a small interface, and nothing outside it imports a vendor SDK.

## GitHub integration (Phase 2)

```
services/integrations/github.py   the only code that talks to api.github.com (httpx), plus payload normalisation
services/repositories.py          connect, sync, store commits/deployments, verify and handle webhooks
api/repositories.py               /projects/{id}/repository/...   (login + project permissions)
api/webhooks.py                   /webhooks/github/{repository_id} (HMAC signature, no login)
core/crypto.py                    Fernet encryption for tokens and webhook secrets
```

- The API layer receives the client through a dependency (`get_github`), so tests substitute a fake GitHub and no test touches the network.
- Sync (pull) and webhooks (push) feed the same storage functions, using `INSERT ... ON CONFLICT`, so retries and overlaps are harmless.
- Tables: `repositories` (one per project, cascade-deleted with it), `commits` (unique per repository and SHA), `github_deployments` (unique per repository and GitHub deployment id).
- Only `https://api.github.com` is contacted, and the repository name in the URL is validated first (no SSRF, no path tricks).

## Scanning and audit log (Phase 9)

Scans are a fifth job kind in the worker's PostgreSQL queue (`scan_runs`): the worker runs Gitleaks or Trivy in a hardened throw-away container (same pattern as IaC runs) and stores counts and a capped, secret-free findings list. The audit log is `audit_events`, written by a middleware after every mutating API call plus explicit sign-in events; rows are chained by SHA-256 and protected by a trigger against UPDATE/DELETE. See [SCANNING.md](SCANNING.md).

## Monitoring (Phase 8)

Optional Compose profile `monitoring` on an internal network: Prometheus scrapes the API's token-protected `/metrics`; Alloy tails Docker's log files into Loki; Alertmanager groups alerts; Grafana (the only published port, loopback) shows a provisioned dashboard. The API reads Prometheus and Loki for the Monitoring page. See [MONITORING.md](MONITORING.md).

## Kubernetes (Phase 7)

Optional Compose profile `k8s`: one K3s container (privileged, own network, API unpublished, baseline Pod Security enforced). Kubernetes is a third IaC target tool: the worker copies the manifests into the K3s container and runs `kubectl diff` / `apply` / `delete` with `docker exec`. The worker also publishes a reduced cluster snapshot (`atlas:cluster` in Redis) that the Cloud page reads. See [KUBERNETES.md](KUBERNETES.md).

## Multi-cloud emulation (Phase 6)

Optional Compose profile `cloud`: Moto (AWS), fake-gcs-server (Google Cloud Storage) and Azurite (Azure blobs) on a separate `atlas-cloud` network. A Terraform target with an environment runs its containers on that network with fixed dummy settings, after the worker confirms the emulator is running (label `atlas.cloud`). The API reads emulator state from the worker's container snapshot. See [CLOUD.md](CLOUD.md).

## Infrastructure as code (Phase 5)

`iac_targets`, `iac_runs` and `iac_states` (encrypted Terraform state) live in PostgreSQL. The worker's `IacRunner` takes queued runs, checks out the code, creates a throw-away volume, copies files in with `docker cp`, and runs Terraform or Ansible in a hardened container. Plans are stored encrypted; an apply must reference a plan and its digest. Details: [INFRASTRUCTURE.md](INFRASTRUCTURE.md).

## Container management (Phase 4)

The API has no Docker access. The worker writes a snapshot of `docker ps` and `docker stats` to Redis (key `atlas:containers`, 30 s expiry) and executes `container_commands` rows (start/stop) from PostgreSQL after re-checking the container's labels. Details and the reasoning against a socket proxy: [CONTAINERS.md](CONTAINERS.md).

## CI/CD engine (Phase 3)

```
api/pipeline.py        /projects/{id}/pipeline/...  settings, builds, deployments, rollback (login + project permissions)
services/pipeline.py   validation, enqueueing, cancelling, "which version is current" (no Docker here)
services/runner.py     the steps: clone, build, test, push, deploy, restore. Every command goes through one Executor function
worker.py              `python -m app.worker`: claims queued jobs from PostgreSQL, heartbeat to Redis
```

- **The queue is PostgreSQL.** The worker claims a row with `SELECT ... FOR UPDATE SKIP LOCKED`, so several workers would be safe. Deployments are taken before builds so a rollback never waits behind a long build.
- **Invariants live in the database**, not only in code: a partial unique index allows one queued or running build per project and one queued or running deployment per project; check constraints limit statuses; a unique index on `host_port` stops two projects claiming the same port.
- **The one running version** is the latest `succeeded` deployment whose `superseded_at` is empty. A successful deployment marks the previous one superseded; a failed one that restored the old version changes nothing.
- **Testability:** the runner takes the executor as a parameter. Tests use a fake git/Docker that records every command, so the commands, their order, their flags and the absence of secrets in them are asserted without running Docker.
- Tables: `pipeline_settings` (one per project), `builds`, `deployments`, all cascade-deleted with the project.

## Planned layout by phase

Only the folders marked "now" exist. The rest are created in the phase that needs them.

```
backend/app/services/integrations/   docker, aws, azure, gcp, kubernetes  (github exists since phase 2)
infra/terraform/                     phase 5
infra/ansible/                       phase 5
deploy/kubernetes/                   phase 7
monitoring/                          Prometheus, Grafana, Loki, Alertmanager config (phase 8)
.github/workflows/                   CI, GHCR publishing, Trivy, Gitleaks (phases 3, 9)
```

## Health checks

| Check | Meaning |
|---|---|
| `GET /api/v1/health/live` | The API process is running. Never touches dependencies. |
| `GET /api/v1/health/ready` | PostgreSQL, Redis and MinIO answer. Returns 503 if any does not. |
| Compose `healthcheck` per service | Drives start order (`depends_on: service_healthy`) and `up --wait`. |

Error details are logged, never returned to the caller.

## Start-up sequence

1. postgres, redis, minio become healthy.
2. The backend container runs `python -m app.tools.init`: applies Alembic migrations, creates the bucket.
3. uvicorn starts; Compose waits for `/health/ready`.
4. The frontend starts after the backend is healthy.

## Where data lives

| Store | Holds | Volume | Backed up? |
|---|---|---|---|
| PostgreSQL | All application records: `users`, `projects`, `repositories` (tokens and webhook secrets **encrypted**), `commits`, `github_deployments`, `pipeline_settings` (registry token **encrypted**), `builds` and `deployments` (with logs), `app_metadata`, `alembic_version`. Redis holds only login-failure counters and the worker heartbeat. Docker images and deployed containers live in Docker, not here. | `postgres-data` | **Yes**, `pg_dump` |
| MinIO | Uploaded and generated files in bucket `atlas-artifacts` | `minio-data` | **Yes**, every object |
| Redis | Cache and queue state. Persistence (AOF) is on only so a restart is quick. | `redis-data` | **No**. Nothing in it needs keeping: the job queue is in PostgreSQL, and the heartbeat reappears when the worker runs. |
| Prometheus (Phase 8) | Metric time series | own volume | No. Disposable history. |
| Loki (Phase 8) | Centralised logs | own volume | No. Disposable history. |
| `.env` | Passwords | file | **No**, by design; see [PORTABILITY.md](PORTABILITY.md) |

## Decisions worth knowing

- **Synchronous SQLAlchemy.** The workload is I/O to a local database; sync code is simpler to test and FastAPI runs it in a thread pool.
- **Migrations are written by hand** (no autogenerate), so each one is reviewed and the history is readable.
- **Frontend routing is a hash (`#/projects`)**, not a router library: three pages do not justify a dependency. Revisit if the dashboard grows past ~8 pages.
- **Backups use plain Python + `pg_dump`.** The `postgresql-client-17` version matches the server image, so dumps are always compatible.
- **Image names include the project name**, so `atlas` and `atlas-test` never overwrite each other.
