# GitHub integration

Each ATLAS project can have **one** GitHub repository. ATLAS then shows the repository's details,
recent commits and the deployments GitHub reports.

## Connect a repository

Open a project (Projects → click its name) and fill in the form. You must be an admin, or a developer who owns the project.

| Repository type | Token |
|---|---|
| Public | Not needed |
| Private | Required: a **fine-grained personal access token** from your own GitHub account (Settings → Developer settings → Fine-grained tokens), limited to that one repository, with read-only **Contents**, **Metadata** and **Deployments** |

ATLAS asks GitHub whether the repository is reachable before saving anything. The token is
**encrypted** (Fernet, key `ENCRYPTION_KEY` in `.env`) and is never returned by the API or shown again.
Use a token with the least access possible and an expiry date. Replace or remove it any time on the project page.

## Getting data in

| How | What it does |
|---|---|
| **Sync now** | Pulls repository details, the last 30 commits of the default branch and the 10 latest deployments. Safe to repeat; nothing is duplicated. |
| **Webhook** | GitHub pushes events to ATLAS as they happen: `push` (new commits, any branch), `deployment` and `deployment_status` (deployment history). Tags are ignored. |

## Set up the webhook

GitHub has to be able to reach ATLAS. **`localhost` is not reachable from GitHub**, so for a laptop you need either a public server or a tunnel:

1. Start a tunnel that forwards to ATLAS's frontend port, for example Cloudflare Tunnel (`cloudflared tunnel --url http://localhost:8088`). That gives you an address like `https://something.trycloudflare.com`. Use your own account and your own tools; ATLAS does not install or run a tunnel.
2. In GitHub: repository → Settings → Webhooks → Add webhook.
   - **Payload URL**: your public address + the path shown on the project page (`/api/v1/webhooks/github/<id>`)
   - **Content type**: `application/json`
   - **Secret**: the secret ATLAS showed when you connected (or create a new one on the project page)
   - **Events**: "Let me select individual events" → Pushes, Deployment statuses
3. GitHub sends a `ping` immediately; it should show a green tick.

Turn the tunnel off when you are not using it: while it is on, anyone who knows the URL can *attempt* deliveries, though every one without a valid signature is rejected.

## Security of the webhook endpoint

- It requires no login but is protected by an HMAC-SHA256 signature (`X-Hub-Signature-256`) computed with the per-repository secret, compared in constant time.
- Unknown repository, missing signature, wrong signature and unreadable secret all return the same `401`.
- Bodies over 5 MB are refused. Repeated deliveries (GitHub retries) never create duplicate commits. Older deployment statuses never overwrite newer ones.
- Webhook secrets are stored encrypted. The secret is displayed only when created.

## After moving to another computer

Backups contain the database, **not** `.env`. The restored tokens and webhook secrets are encrypted with the old `ENCRYPTION_KEY`, so on a new computer:

- **Easy way**: copy the `ENCRYPTION_KEY` line from the old `.env` into the new one *before* restoring. Everything keeps working.
- **Otherwise**: the project page shows a warning, "Stored secrets cannot be read". Enter the token again and create a new webhook secret (then update it in GitHub).

Send the key by a private channel, never through Git.

## Limits

- One repository per project; GitHub.com only (no Enterprise Server).
- ATLAS does not create webhooks on GitHub for you; the steps above are manual on purpose, because that needs a public address and a token with admin rights.
- Deployments shown here are the ones GitHub knows about (for example from GitHub Actions environments). ATLAS's own build-and-deploy history is separate: see [CICD.md](CICD.md). A push webhook can also start a build there.
- Sync reads one page of results (30 commits, 10 deployments).
