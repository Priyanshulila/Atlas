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
6. **Docker socket (Phase 4).** Managing containers means giving ATLAS access to the Docker socket, which is root-equivalent on the host. Phase 4 will restrict it to containers labelled as project-owned, through a socket proxy.
7. **Terraform and cloud credentials (Phases 5-6)** must only ever be your personal accounts, and are never stored in plain text.
