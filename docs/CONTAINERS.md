# Container management (Phase 4)

ATLAS can show what is running in this computer's Docker and start or stop the apps it deployed.

| You can | Who | Where |
|---|---|---|
| See every container on this computer's Docker: state, image, ports, CPU, memory | Administrators | **Containers** in the sidebar |
| See the state and usage of a project's deployed app | Everyone signed in | The project page, "Running now" |
| **Start** or **Stop** the app ATLAS deployed for a project | Admins, and the developer who owns the project | The project page, or the Containers page |
| Start, stop or change anything else (the ATLAS stack, other people's containers) | **Nobody, from ATLAS** | Use Docker directly |

The **build worker must be running** (`scripts\worker.ps1 start`). Without it the pages say there is no container data and Start/Stop are refused with an explanation.

## How it works

```
Docker  ◄─ socket ─  worker  ── every 5 s ──►  Redis (snapshot, expires after 30 s)  ◄──  API  ◄──  browser
                       ▲                                                                  │
                       └────────── queued start/stop commands (PostgreSQL) ◄──────────────┘
```

- **The API container has no Docker access.** Only the worker (already the one place that holds the Docker socket, for builds) reads Docker. It publishes a snapshot with `docker ps` and `docker stats --no-stream`; the API serves that snapshot. Data older than 20 seconds is treated as unavailable rather than shown as current.
- **Start and stop are commands in PostgreSQL.** The worker takes them like any other job. Before acting it **checks again** that the container named `atlas-app-<project id>` carries the labels `atlas.managed=true` and `atlas.project=<this project's id>`. If not (renamed, replaced, or somebody else's container with that name), it refuses and does nothing.
- The only Docker verbs the worker ever runs for these commands are `inspect`, `start` and `stop --time 10` (asserted in tests). There is no restart, remove, exec or create from this feature.
- Only one action per project at a time, and none while a deployment is running (database-enforced).
- The list shows no environment variables and no command lines, because both can contain secrets. They are never requested from Docker.

## Why not a Docker socket proxy

Earlier plans named a socket proxy (a small service that filters Docker API calls). I chose not to use one:

- Popular proxies filter by endpoint family, not by container. Allowing "start and stop" also allows "create", and creating a privileged container is root on the host. A proxy would have looked safe without being safe.
- The worker already exists, is opt-in, and runs a fixed list of commands written in this repository, so the API (the part exposed to browsers) never gets the socket at all.

The cost: container data is up to 5 seconds old, and a start or stop takes a few seconds to happen (the worker polls every 2 seconds).

## Limits

- Only containers started by ATLAS deployments are controllable. The ATLAS services themselves (`postgres`, `backend`, ...) appear in the list as read-only, marked with their Compose project, so you cannot stop your own database from the UI.
- No logs viewer, no shell, no restart button, no per-container history of usage. Resource figures are a snapshot, not a time series (charts and alerts arrive with monitoring in Phase 8).
- A stopped app stays stopped across Docker restarts (it has `--restart unless-stopped`). Deploying again starts it.
- A viewer cannot see the host-wide list because it shows containers ATLAS does not own.
