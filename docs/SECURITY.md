# Security and portability risks

Known risks in Phase 0, what is done about them, and what is left.

## Secrets

| Risk | Handling | Left to do |
|---|---|---|
| Secrets committed to Git | `.env` is git-ignored; `.env.example` holds placeholders only; setup generates 192-bit random secrets | Gitleaks in CI (Phase 9) |
| Secrets in backups | Settings are copied through an allow-list; a test asserts the database password is not in the manifest | Encrypt archives (Phase 9) |
| Secrets in logs or API errors | Settings use `SecretStr`; health errors are logged, never returned | Structured log redaction |
| `.env` readable by others | Created `0600` on Linux/macOS | Windows relies on the user profile ACL |
| Reusing this machine | Everything lives in `atlas/`; no global config is changed | Use a personal Git identity (`git config user.email` inside the repo) before committing |

## Authentication (Phase 1)

| Risk | Handling | Left to do |
|---|---|---|
| Stolen password database | argon2id hashes, unique salt per password | |
| Password guessing | 12-character minimum; 5 failures per email lock it for 15 minutes; identical errors and timing for unknown emails | Per-IP limits and CAPTCHA-free alerting (Phase 9 audit log) |
| Lock-out abuse | Someone who knows an email can lock that account for 15 minutes. Accepted trade-off: per-IP limits are unreliable behind a proxy. | Per-IP limit once TLS and a trusted proxy exist |
| Token theft | Short lifetime, held in `sessionStorage` (cleared when the tab closes), strict CSP so injected scripts cannot load | Move to an httpOnly cookie plus CSRF protection if XSS risk grows |
| Token reuse after logout | **Logout only deletes the browser copy.** A copied token stays valid until it expires (60 min) unless the account is deactivated. | Token revocation list in Redis |
| Privilege escalation | Roles enforced on the server on every request; users cannot edit their own role through any endpoint but the admin one; last admin protected | Audit log of role changes (Phase 9) |
| Open registration | The first account is admin, so register before exposing the port. `REGISTRATION_ENABLED=false` closes it. | |
| Forged tokens | HS256 with a 192-bit secret; `alg: none`, expired, unsigned and wrongly-signed tokens are rejected (tested) | Secret rotation procedure |
| Secret handling | `JWT_SECRET` lives in `.env`, is not in backups. After a restore elsewhere, everyone signs in again. | |

## GitHub integration (Phase 2)

| Risk | Handling | Left to do |
|---|---|---|
| Token theft from the database or a backup | Encrypted with Fernet (AES-128-CBC + HMAC); key is in `.env`, not in the database or backups. A stolen backup alone does not reveal tokens. | Key rotation procedure; moving to a secrets manager (Phase 9) |
| Token exposure through the API or logs | Never returned; error messages come from a fixed list and a test asserts the token is absent from them | |
| Over-privileged token | Docs ask for a fine-grained, single-repository, read-only token with an expiry. ATLAS cannot enforce this; it is the user's choice. | Warn if a classic token (`ghp_`) with broad scopes is used |
| Forged webhooks | HMAC-SHA256 per repository, constant-time compare, identical 401 for all failures, 5 MB limit | Replay protection using `X-GitHub-Delivery` ids |
| Replay of a captured webhook | Possible within what the payload allows; effects are idempotent (no duplicates, older statuses cannot override newer) | As above |
| SSRF / URL injection | Only `api.github.com` is contacted; the repository name is validated by a strict pattern; redirects are not followed | |
| Webhook endpoint exposed through a tunnel | Documented: use a tunnel only while needed | |
| Lost key after restore | Detected: the UI shows a warning and refuses to use unreadable tokens. Nothing is silently sent as garbage. | |

## CI/CD engine (Phase 3)

| Risk | Handling | Left to do |
|---|---|---|
| **Docker socket is root on the host** | The worker is opt-in (`scripts/worker`), has all capabilities dropped, `no-new-privileges` and a read-only filesystem. The API container has no Docker access at all. Only the worker holds the socket. | Rootless Docker for anything less trusted. A socket proxy was considered in Phase 4 and rejected (see Container management) |
| Building a malicious repository | **Not preventable.** A Dockerfile's `RUN` lines run on your Docker daemon. Docs say: only build code you trust. Building needs admin or project-owner rights. | Rootless Docker / a dedicated build VM for anything less trusted |
| Tests escaping or calling out | Test containers: no network, `--cap-drop ALL`, `no-new-privileges`, memory/CPU/process limits, removed after the run and on timeout | A seccomp profile |
| ATLAS secrets reaching build or test code | Child processes get only `PATH`, `LANG`, `TZ` and `DOCKER_HOST` plus what a step needs. Not the database password, JWT secret or encryption key (asserted in tests: no secret in any command). | |
| Registry and GitHub tokens | Encrypted at rest. Git token passed by environment variable, registry token by `--password-stdin` into a throw-away `DOCKER_CONFIG`. Never on a command line. Removed from logs, including the base64 form of the git header (tested with a step that prints the token). | Short-lived tokens or GitHub App credentials |
| Argument injection through settings | Commands are argument lists, never shell strings. Branch/commit names must start with a letter or digit (so `--upload-pack=...` is refused); paths must be relative, free of `..`, and a symlink pointing out of the checkout is refused (tested). Image names are a strict pattern with only `ghcr.io` as a registry. | |
| Secrets in logs shown to others | Logs are only returned to people who can change the project; viewers get status only. Redaction covers ATLAS's own tokens, **not** secrets that your code prints. | |
| A deployed app attacking the host or ATLAS | Deployed containers: no privileged mode, no mounts, all capabilities dropped, `no-new-privileges`, 512 MB / 1 CPU / 256 processes, published on `127.0.0.1` only, and not attached to ATLAS's networks | Network policy between deployed apps |
| Port hijacking | ATLAS's own ports and ports below 1024 are refused; one port per project (unique index) | |
| Runaway builds | Time limits per step (20/10/15 minutes), log cap (300 KB), one unfinished build per project (database-enforced) | Disk quotas for images and build cache |
| Forged "build now" via webhook | Only a correctly signed push to the exact configured branch queues a build, of exactly the pushed commit. Deleted branches (all-zero commit) and tags are ignored. | |
| Rollback to an image that changed | Pushed images are deployed by digest, not by tag | Signing images (Phase 9) |

## Container management (Phase 4)

| Risk | Handling | Left to do |
|---|---|---|
| Stopping or starting something that is not ATLAS's | Only the container named `atlas-app-<project id>` can be targeted, and only if it carries `atlas.managed=true` and `atlas.project=<that id>`. Checked when the request is made **and again** by the worker right before acting (tested: unlabelled, unmanaged and other-project containers are never touched) | |
| A request that does more than start or stop | The action is a closed list (`start`, `stop`); anything else is a 422. The worker runs only `docker inspect`, `docker start` and `docker stop` for these commands (asserted in tests) | |
| The API reaching Docker | It does not. The worker publishes a read-only snapshot to Redis; commands go through PostgreSQL | |
| Leaking secrets through the container list | Environment variables and command lines are never requested from Docker | |
| Who can see and act | Host-wide list: admins only (it shows containers ATLAS does not own). A project's own container: any signed-in user can read it; only admins and the owning developer can start or stop | |
| Showing stale data as live | A snapshot older than 20 s is reported as "not available" | |
| Races with deployments | No start/stop while a deployment is queued or running; one command per project at a time (database-enforced) | |

## Infrastructure as code (Phase 5)

| Risk | Handling | Left to do |
|---|---|---|
| Applying something nobody reviewed | An apply is only queued from a succeeded plan with changes that is still the newest run of its target and under 24 h old, with the plan's digest sent back. Destroys also need the target name typed. Tested for each refusal | Second-reviewer approval |
| Applying different code than was reviewed | The apply fetches the planned commit and fails if the checkout differs; the stored plan's digest is re-checked; Terraform applies the saved plan file with no `-auto-approve`, and rejects it if the state changed | |
| IaC code attacking the host | Tool runs in a throw-away container: no capabilities, `no-new-privileges`, memory/CPU/process limits, 30 min limit, no Docker socket, only its own volume. Code can still use the network. **Only run trusted repositories** | Network policy, rootless Docker |
| ATLAS secrets reaching the tool | The tool container gets no ATLAS environment and no tokens (asserted in tests) | |
| State exposure | Terraform state (may contain secrets) is stored encrypted in PostgreSQL, restored only into the run's volume, never logged. A committed `terraform.tfstate` is ignored | State encryption is tied to `ENCRYPTION_KEY` |
| Losing track of created resources | State is saved even after a failed apply; an unreadable state after success fails the run and keeps the old one | |
| Concurrent runs corrupting state | One unfinished run per target (database-enforced) | |
| Argument injection | Commands are argument lists. Folder/playbook/inventory are validated relative paths (no `..`, no leading `-`, symlinks out of the repository refused). The Ansible playbook name is passed as an argument, never inside the shell text | |
| Cloud credentials | None are accepted or stored in Phase 5 | Phase 6 |

## Scanning and audit log (Phase 9)

| Risk | Handling | Left to do |
|---|---|---|
| Scanner runs untrusted code or reads the host | Scanners only read files: throw-away volume, no host mounts, no Docker socket, capabilities dropped, `no-new-privileges`, memory/CPU/process limits, images pinned by digest | Gitleaks/Trivy are parsers of untrusted input; keep the pins current |
| Scan results leaking secrets | Gitleaks `--redact`; only rule, file, line and commit are kept; findings and logs are passed through the token redactor | |
| Unauthorised scans or reading of results | Starting needs developer/admin on the project; any signed-in user can read results (as with builds) | Per-project read restrictions |
| Silent tampering with the record of who did what | Append-only table (database trigger refuses UPDATE/DELETE), SHA-256 hash chain, advisory-lock serialised writes, admin-only verify endpoint | Off-box anchoring of the head hash; a database superuser can still rewrite everything |
| Secrets ending up in the audit log | Bodies, queries and headers are never recorded; details are short plain values; sign-ins record the e-mail only | |
| Audit write failing | The request continues and the failure is logged (availability over completeness) | Optional strict mode |
| Scan verdict mistaken for a gate | The UI says it is advice; nothing is blocked | Policy gates on deployments |

See [SCANNING.md](SCANNING.md). Rows marked "Phase 9" in the tables above are now covered by the audit log (role changes, sign-in attempts) and Gitleaks scans; Gitleaks in CI, encrypted backups, key rotation and image signing are still open.

## Monitoring (Phase 8)

Token-protected `/metrics`, internal-only Prometheus/Loki/Alertmanager, Grafana on loopback with a generated password, admin-only log viewer. Table and limits: [MONITORING.md](MONITORING.md#security). Known gap: alerts notify nobody until you configure a receiver; logs can contain whatever services print.

## Kubernetes (Phase 7)

The K3s container is **privileged**, the only one in ATLAS. Mitigations (baseline Pod Security, unpublished API, separate network, loopback-only NodePort, human approval) and what they do not cover are listed in [KUBERNETES.md](KUBERNETES.md#security-read-this). Known gap: no NetworkPolicy enforcement, quotas or image provenance checks for what is deployed.

## Cloud emulators (Phase 6)

| Risk | Handling | Left to do |
|---|---|---|
| Real cloud credentials | None are accepted, stored or passed. Emulator settings are fixed dummies (`test`, `fake-local-token`) | Encrypted per-project credentials, personal accounts only, if real clouds are wanted |
| Terraform reaching ATLAS through the emulator network | Emulators have their own network; PostgreSQL, Redis and the API are not on it | |
| Emulators exposed to the LAN | No ports published, all capabilities dropped, `no-new-privileges`, memory limits, images pinned by digest | |
| Running against the wrong place | An environment is fixed at creation; a run fails if its emulator is not running | |
| False confidence from emulators | Documented: they approximate the real services | Testing against a real account |

## Network exposure

| Risk | Handling |
|---|---|
| Databases reachable from the LAN | PostgreSQL and Redis publish no ports; the `data` network is `internal` |
| Frontend/API reachable from the LAN | All published ports bind to `127.0.0.1` |
| Redis without password | `--requirepass` is set |
| Clickjacking / sniffing on the UI | nginx sends CSP, `X-Frame-Options`, `nosniff`, `no-referrer` |

Left: TLS (needed before anything leaves localhost), rate limiting and CORS (Phase 1 with authentication).

## Containers

- Backend runs as UID 10001, frontend as nginx-unprivileged, MinIO as UID 65532. `no-new-privileges` is set on the app containers.
- Log rotation (10 MB x 3) stops logs filling the disk.
- Images are pinned to major versions or, for MinIO, a digest. Dependency versions are locked in `requirements.txt` and `package-lock.json`.

## Known limitations

1. **MinIO image supply.** The official `minio/minio` images are no longer available on Docker Hub or Quay, and the upstream community project is no longer actively released. ATLAS uses Chainguard's build, pinned by digest, which is the best maintained free option found on 2026-12-15. If that digest is ever removed, set `MINIO_IMAGE` in `.env` to another S3-compatible image. The backend only uses the S3 API through the `minio` Python SDK, so Garage, SeaweedFS or real S3 are drop-in replacements by changing one client factory. Decide before Phase 3 whether to keep MinIO.
2. **Admin credentials everywhere.** The backend connects as the PostgreSQL owner and as the MinIO root user. Phase 1 should add a least-privilege database role and a scoped MinIO service account.
3. **No TLS.** Localhost only.
4. **Backups are unencrypted** (see above).
5. **LocalStack.** The Phase 6 plan named LocalStack. Its free edition was announced to require an account token (verify the current terms), which would conflict with "no mandatory paid or account-bound services". Phase 6 will use Moto (AWS), Azurite (Azure) and fake-gcs-server (GCP) instead, unless you decide otherwise.
6. **Docker socket.** The worker holds it (see the tables above), so it remains root-equivalent on the host. Phase 4 did not add a socket proxy: proxies filter by API endpoint, not by container, so allowing start/stop would also allow creating privileged containers. Instead the API has no socket and the worker runs a fixed set of commands, restricted to labelled containers. The worker stays opt-in.
7. **Terraform and cloud credentials (Phases 5-6)** must only ever be your personal accounts, and are never stored in plain text.
