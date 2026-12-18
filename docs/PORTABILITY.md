# Portability: moving ATLAS to another computer

ATLAS is a folder plus Docker. Code travels through Git; data travels in a backup archive; secrets are
generated fresh on the new machine. Nothing else is needed.

## What goes where

| Item | Travels by | Notes |
|---|---|---|
| Source code, scripts, docs | Git (GitHub) | `.gitignore` excludes everything below |
| PostgreSQL data | Backup archive | `pg_dump` custom format |
| MinIO objects | Backup archive | Every object, with content type and checksum |
| Non-secret settings (ports, bucket name) | Backup archive (`manifest.json`) | Allow-list in `backup.py`; secrets cannot be added by accident |
| Redis and Prometheus/Loki data | Not moved | Rebuildable, see [ARCHITECTURE.md](ARCHITECTURE.md#where-data-lives) |
| `.env` and passwords | **Not moved** | New random secrets are generated on the new machine. Optionally copy `ENCRYPTION_KEY` by hand (below). |
| Docker volumes | **Never copied or committed** | Rebuilt by restore |
| Build/deployment history, pipeline settings | Backup archive (PostgreSQL) | The ghcr.io token in it is encrypted with `ENCRYPTION_KEY` |
| Docker images and running deployed apps | **Not moved** | Pushed images can be pulled again by digest; local-only images must be rebuilt. Deployed apps are started again by pressing **Deploy** on the new computer ([CICD.md](CICD.md)). The build worker is off by default and must be started there with `scripts/worker`. Scan results and the audit log are in PostgreSQL, so backups carry them; the Trivy vulnerability database is a Docker volume (`atlas-trivy-cache`) that is downloaded again when missing ([SCANNING.md](SCANNING.md)). Monitoring ([MONITORING.md](MONITORING.md)) is off by default (`scripts/monitoring`); its metrics, logs and Grafana changes are Docker volumes and are not backed up. The local cloud emulators ([CLOUD.md](CLOUD.md)) are off by default too (`scripts/cloud`); their data is in memory and is never part of a backup. |

Why not move `.env`? Passwords are only needed to open the databases, and restore creates them anew
under the new passwords (`--no-owner --no-privileges`). The exception is **`ENCRYPTION_KEY`**: GitHub
tokens, registry tokens and webhook secrets in the backup are encrypted with it. To keep them working, copy that one
line from the old `.env` into the new `.env` **before** running `restore` (send it privately, never via Git).
If you do not, everything else is restored and the project page asks you to re-enter the token and
create a new webhook secret ([details](GITHUB.md#after-moving-to-another-computer)).

If you copy `ENCRYPTION_KEY`, also remember the webhook URL: it contains the repository id (unchanged by
a restore), but the public tunnel address will be different on the new computer, so update the
Payload URL in GitHub.

## Step 1: on the old computer

```powershell
scripts\backup.ps1
```
```bash
bash scripts/backup.sh
```

This briefly stops the frontend and API (so database and objects agree), writes
`backups/atlas-backup-<UTC timestamp>.tar.gz`, then starts everything again.

Check the archive with `tar -tzf backups/atlas-backup-*.tar.gz`: you should see `manifest.json`,
`postgres.dump` and `objects/…`.

**The archive contains all your data unencrypted** (later phases: user records, password hashes,
stored integration metadata). Copy it by USB stick or an encrypted channel and delete it afterwards.
Never put it in Git, which `.gitignore` also prevents.

Also push your code: `git push`.

## Step 2: on the new computer

Install Docker (Desktop on Windows/macOS, Engine + Compose v2 on Linux) and Git, then:

```bash
git clone <your repository URL> atlas
cd atlas
```

Copy the archive into the `backups/` folder, then start ATLAS and restore:

```powershell
scripts\setup.ps1
scripts\restore.ps1 backups\atlas-backup-<timestamp>.tar.gz -Yes
```
```bash
bash scripts/setup.sh
bash scripts/restore.sh backups/atlas-backup-<timestamp>.tar.gz --yes
```

`setup` creates a new `.env`, builds images from source and starts empty services.
`restore` then:

1. Verifies the SHA-256 of every file in the archive. A damaged archive changes nothing.
2. Refuses archives made by a newer version of ATLAS than the code on this machine (`git pull` first).
3. Replaces the database schema in one transaction: it fully applies or not at all.
4. Runs migrations, so an older backup is upgraded to the current schema.
5. Uploads every object back to MinIO. Objects already in the bucket that are not in the backup are left alone.

Open http://localhost:8080 and sign in with your **existing account**: user accounts and password hashes
travel in the backup, so the passwords still work even though `.env` is new. (Sessions do not
carry over; the new `JWT_SECRET` signs everyone out once.) The Overview page should show all services up.

## Verifying a move

```bash
docker compose ps                      # all services "healthy"
curl http://localhost:8000/api/v1/health/ready
```

These checks were run as part of Phase 0 using a fresh copy of the repository (see the Phase 0 report).

## Platform notes

- **Line endings.** `.gitattributes` forces LF for shell scripts and Python, so a Windows checkout still works in containers and Git Bash.
- **Paths with spaces** (such as `C:\Users\me\My Projects\atlas`) are supported.
- **Windows scripts** are pure PowerShell 5.1+, with no WSL needed. Add `-ExecutionPolicy Bypass` if scripts are blocked.
- **Linux file ownership.** Backup files are written as your own user, not root.
- **Apple Silicon / ARM.** All images are multi-architecture; the MinIO image should be verified on ARM (not yet tested).
- **Ports.** If 8080/8000/9001 are taken, edit `.env` and run setup again.
- **Different Compose project name.** Set `COMPOSE_PROJECT_NAME` to run a second copy side by side. Use different ports.

## Start over completely

```powershell
scripts\cleanup.ps1 -Volumes -Images -Yes   # deletes ATLAS data and images only
```

Then delete `.env` and run setup. Setup refuses to run while old volumes exist without a matching `.env`.
