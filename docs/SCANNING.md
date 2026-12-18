# Security scanning and the audit log (Phase 9)

## Scans

Each project page has a **Security** section with three scans. A scan is queued by the API and run by the worker (the same opt-in `ci` profile as builds), so scanning needs the worker running.

| Scan | Tool | What it checks | Cost |
|---|---|---|---|
| Secrets | [Gitleaks](https://github.com/gitleaks/gitleaks) | Passwords and keys in the code and the last 200 commits (`SCAN_HISTORY_DEPTH`) | seconds |
| Dependencies | [Trivy](https://github.com/aquasecurity/trivy) `fs` | Known vulnerabilities in lock files and manifests, plus risky Dockerfile/Terraform/Kubernetes settings | the first run downloads Trivy's vulnerability database (~60 MB) into the Docker volume `atlas-trivy-cache`; later runs reuse it |
| Image | Trivy `image` | Operating-system and library packages inside the newest successfully built image | same |

How a scan runs:

1. The worker fetches the repository the same way builds do (token only in an environment variable, never in a URL or log).
2. The code is copied into a **throw-away Docker volume**; the scanner container has no host mounts, no Docker socket, all capabilities dropped, `no-new-privileges`, and memory, CPU and process limits. Images to scan are exported with `docker save` and handed over as a file.
3. The report is copied out, reduced to a few fields, capped at 500 findings (worst first) and stored. The volume and container are removed, also after failures.

**What is stored.** For a secret: the rule, file, line and short commit id. Never the secret itself (Gitleaks runs with `--redact`, and the parser drops every other field, including author names and e-mails). For vulnerabilities: id, title, package, installed and fixed versions.

**The verdict is advice.** *Passed* means no critical or high vulnerability (for secrets: nothing found at all). Nothing is blocked automatically: ATLAS does not stop builds or deployments because of a scan.

Both scanner images are pinned by digest in `.env.example` (`GITLEAKS_IMAGE`, `TRIVY_IMAGE`) and pulled on first use.

### Limits

- Trivy needs internet access to download its database. Offline, a scan fails with a clear log; a cached database keeps working but ages.
- Trivy's `fs` scan reads dependency *files*; it does not install anything, so packages that are only resolved at build time are covered by the image scan instead.
- Secret scanning finds what its rules know. It cannot prove a repository is clean, and a secret removed from the latest commit remains in history (rotate it).
- One scan of each kind per project at a time; reports over 20 MB or images over 2 GB (`SCAN_MAX_IMAGE_BYTES`) are refused.
- Scan results are per project and kept; there is no trend chart or ticketing.

## Audit log

The **Audit log** page (administrators only) lists every change made through the API and every sign-in attempt: time, person, action, result code and IP address.

- **What is recorded.** Each `POST`, `PUT`, `PATCH` and `DELETE` to the API, by route (for example `POST /projects/{project_id}/iac/targets/{target_id}/apply`), with the ids from the path and the HTTP result, so refused and failed attempts appear too (`403`, `404`, `409`…). Sign-in and registration are recorded by e-mail address and result. GitHub webhook deliveries are not (they are not user actions).
- **What is not.** Request bodies, passwords, tokens, plan contents and query strings are never recorded; the log therefore says *that* a token was changed, not what it was. Reads (`GET`) are not recorded.
- **Tamper evidence.** Each entry stores the SHA-256 of its own content and the hash of the entry before it. The database refuses `UPDATE` and `DELETE` on the table by trigger, and **Verify integrity** (or `GET /api/v1/audit/verify`) re-computes the whole chain and names the first entry that does not match. A person with full database access can still disable the trigger and rewrite the whole chain; to detect that, note the *latest fingerprint* shown after verification somewhere outside ATLAS and compare later.
- **Failures never block work.** If an entry cannot be written, the request still succeeds and the error goes to the server log. (Strict mode would make an outage of the audit table an outage of ATLAS.)
- **Retention.** Entries are kept forever; there is no delete or export function. A backup (`scripts/backup`) contains them because it contains the database.
- **IP addresses** are those the API sees; in the default install this is a Docker-internal address, because the dashboard reaches the API through nginx and ports are published on this computer only. Do not read it as the person's real address.

API: `GET /api/v1/audit?before=&limit=&actor=&contains=&project_id=` (newest first, paged by `next_before`) and `GET /api/v1/audit/verify`.
