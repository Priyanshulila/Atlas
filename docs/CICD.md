# Build, test, push and deploy (Phase 3)

ATLAS has its own small CI/CD engine. For a project with a connected GitHub repository it can:

1. **Clone** the repository at a branch or commit.
2. **Build** its Dockerfile into an image.
3. **Test** the image by running a command you choose inside it.
4. **Push** the image to GitHub's container registry (`ghcr.io`), if you ask for that.
5. **Deploy** a successful build as a container on this computer, and **roll back** to an earlier one.

Every build and deployment is kept in PostgreSQL with its log, so you have a history.

```
Project page ──► API (queues a row in PostgreSQL) ◄── worker polls every 2 s
                                                        │ git clone ─► docker build ─► docker run (tests) ─► docker push
                                                        └ deploy: docker run the image, check it stays up, or restore the old one
```

## Turning it on

The worker is **off by default**, because it needs the Docker socket (see [the risk](#the-risk-you-are-accepting)).

```powershell
scripts\worker.ps1 start      # Linux/macOS: bash scripts/worker.sh start
scripts\worker.ps1 logs
scripts\worker.ps1 stop
```

Until it runs, the project page says so and jobs wait in the queue. Then, on a project that has a
repository: fill in **Pipeline settings**, press **Build now**, and when a build succeeds press **Deploy**.

| Setting | Meaning |
|---|---|
| Image name | `my-app` stays on this computer. `ghcr.io/owner/name` is pushed to GitHub's registry (lowercase). Other registries are not supported. |
| GitHub username + token | Only for `ghcr.io`. The token is encrypted like the repository token and never shown again. GitHub has so far required a **classic** token with `write:packages` for pushing to `ghcr.io`; check GitHub's current documentation. Use a throw-away token of your own. |
| Dockerfile path, build context | Relative paths inside the repository. |
| Test command | Runs as `sh -c "<command>"` inside the built image. Empty means tests are skipped, and the build says "no tests run". The image needs `sh`. |
| Build automatically on push | A signed push webhook to this branch queues a build of exactly the pushed commit. Needs the webhook from [GITHUB.md](GITHUB.md). |
| Ports | App port inside the container and a port on this computer. The container is published on `127.0.0.1` only. Leave empty to publish nothing. Two projects cannot use the same port, and ATLAS's own ports are refused. |

## How a deployment and a rollback work

- Each project has at most one container, named `atlas-app-<first 12 characters of the project id>`, labelled `atlas.managed=true`.
- Deploying renames the running container, stops it, starts the new one, and requires it to stay in the `running` state with **zero restarts for about 6 seconds**. If it does not, the new container is removed and the old one is renamed back and started. The deployment is marked failed and says whether the previous version is running again.
- A **rollback is a deployment** of an earlier successful deployment's image, with its own history entry. Nothing is rebuilt.
- Pushed images are deployed by digest (`ghcr.io/owner/name@sha256:...`), so what runs is exactly what was tested. If the image is gone from this computer it is pulled again.
- **Local images** exist only on this computer's Docker. If you run `docker image prune`, rolling back to that version fails with "build it again".
- If the worker dies mid-deployment, the next deployment puts a half-renamed container back in order. Jobs left "running" are marked failed when the worker restarts; queued jobs still run.

## The risk you are accepting

The worker talks to the Docker daemon through `/var/run/docker.sock`. **Access to that socket is equivalent to root on this computer.** What ATLAS does about it:

- Off by default; only you start it. It runs as root inside its container only so it can open the socket, with every Linux capability dropped, `no-new-privileges`, and a read-only filesystem.
- Only admins and the project's owning developer can build, deploy or change settings. Viewers cannot, and cannot read logs.
- **Only build repositories you trust.** A Dockerfile's `RUN` lines execute on your Docker daemon. This is how every Docker build works, and ATLAS cannot make it safe. It is meant for your own code.
- Test containers run with **no network**, all capabilities dropped, `no-new-privileges`, 1 GB of memory, 2 CPUs and 512 processes. Deployed containers get 512 MB, 1 CPU, 256 processes, the same hardening, and no volumes, no extra mounts and no privileged mode.
- Build and test commands receive an allow-list of environment variables. The database password, JWT secret and encryption key are **not** passed to them.
- The GitHub token reaches `git` through an environment variable and the registry token through `docker login --password-stdin` into a throw-away config folder. Neither appears on a command line, and both are removed from logs.
- Starting and stopping the deployed app, and the container list, are described in [CONTAINERS.md](CONTAINERS.md). They also run through the worker.

## What it does not do (yet)

- **Environment variables, secrets and volumes for deployed apps.** An app that needs a database URL or a data folder cannot be configured from ATLAS yet. This belongs with secrets management.
- **Zero-downtime deploys, health checks of your own endpoint, several environments (staging/production), approvals.** There is one running version per project and a short gap while it is replaced.
- **Build arguments, build secrets, caching rules, multi-architecture images.**
- **Cleaning up.** Old images accumulate; run `docker image prune` yourself. Logs are kept in the database, capped at 300 KB each.
- **Parallel builds.** One worker handles one job at a time; a project can have only one unfinished build and one unfinished deployment.
- **Limits:** a build may take 20 minutes, tests 10, a push or pull 15 (settings `BUILD_TIMEOUT_SECONDS`, `TEST_TIMEOUT_SECONDS`, `PUSH_TIMEOUT_SECONDS`).
- **It is not GitHub Actions.** The repository's own workflows are untouched. This repository has one workflow, `.github/workflows/ci.yml`, that runs ATLAS's own tests on GitHub.

## Where the data lives

Pipeline settings, builds, deployments and logs are in PostgreSQL, so they are in every backup. The registry token is encrypted with `ENCRYPTION_KEY`, which is not in backups (see [PORTABILITY.md](PORTABILITY.md)). **Images and running containers are not part of a backup**: they live in Docker. After moving to another computer, pushed images can be pulled again; local-only ones must be rebuilt.
