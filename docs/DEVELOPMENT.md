# Developing ATLAS

Only Docker is needed; Python and Node run inside containers.

## The loop

1. Change code.
2. `scripts\test.ps1` (or `bash scripts/test.sh`) runs the frontend and backend tests in the throw-away Compose project `atlas-test`. Integration tests empty tables, so they refuse to run anywhere else.
3. `scripts\setup.ps1` (or `bash scripts/setup.sh`) rebuilds and restarts your copy. It also type-checks the frontend, which the tests do not.
4. The worker has its own image: after backend changes restart it with `scripts\worker.ps1 start`.

## Where things go

| Change | Place |
|---|---|
| API endpoint | `backend/app/api/`, with logic in `backend/app/services/`; register the router in `app/main.py` |
| Table or column | `backend/app/models.py` **and** a new migration in `backend/alembic/versions/` (hand-written, never edit a released one) |
| Background job | a model with `queued/running/succeeded/failed`, claimed in `app/worker.py` |
| Page | `frontend/src/pages/`, listed in `PAGES` in `App.tsx`; API calls in `api.ts` |
| Setting | `app/core/config.py`, `.env.example` and `docker-compose.yml` (the container only sees what Compose passes) |

## Rules

- Check permissions on the server in every endpoint; hiding a button is not access control.
- Commands are argument lists, never shell strings built from input.
- No secrets in code, logs, URLs or the audit log.
- Only show what works: no placeholder buttons or invented data.
- `.sh`, `.py` and `.yml` files keep LF line endings (`.gitattributes`).

Dependencies are pinned in `backend/requirements*.txt` and `frontend/package-lock.json`; tool images are pinned by digest. Update them deliberately and run the tests and the security scans afterwards.
