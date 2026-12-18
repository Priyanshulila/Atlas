# Infrastructure as code (Phase 5)

ATLAS runs Terraform and Ansible from a project's repository with a **plan, review, approve, apply** workflow. Nothing changes infrastructure until a person has read the plan and approved that exact plan.

| You can | Who |
|---|---|
| See targets, runs and their status | Everyone signed in |
| Add or remove targets, run plans, read logs, approve and apply | Admins, and the developer who owns the project |

Needs the worker (`scripts\worker.ps1 start`) and a connected repository. Pages say so when either is missing.

## Targets

A target is one Terraform folder, one Ansible playbook or one folder of Kubernetes manifests in the repository. Kubernetes targets work differently in a few ways (no plan file; `kubectl diff`; local K3s cluster): see [KUBERNETES.md](KUBERNETES.md).

| Field | Terraform | Ansible |
|---|---|---|
| Name | lowercase letters, digits, hyphens. Fixed after creation (approvals for destroys are typed against it) | same |
| Folder | where the `.tf` files are | where the playbook is. **Only this folder is copied into the run**, so roles and files must be inside it |
| Playbook | n/a | `.yml`/`.yaml`, relative to the folder |
| Inventory | n/a | optional file, relative to the folder. Without one, only `localhost` is available |

## The workflow

1. **Plan.** The worker checks out the branch (or commit) you chose, runs the tool, and records the result. `terraform plan -out=tfplan` produces a plan file; Ansible runs `--check --diff`. Nothing is changed. The full output is in the run's log.
2. **Review.** A plan that shows changes becomes "waiting for your approval". The Approve button stays disabled until you have opened the log. For a destroy plan you must also type the target's name.
3. **Approve.** The approval sends back the plan's **digest** (a SHA-256 of the plan file; for Ansible, of the commit and what will run). The server only accepts it if:
   - the plan succeeded and shows changes;
   - it is still the **newest run of that target** (a newer plan, or an apply, makes older plans unusable);
   - it is less than 24 hours old (`iac_plan_max_age_hours`);
   - the digest matches, and for destroys the name matches.
4. **Apply.** The worker checks out **the planned commit** (and refuses if the code differs), restores the stored plan and checks its digest again, then runs `terraform apply tfplan`. There is no `-auto-approve` and no re-planning: Terraform applies exactly the reviewed plan, and refuses it if the state has changed meanwhile. Ansible re-runs the same playbook at the same commit.

One run per target at a time (database-enforced), which also serialises access to the state.

## Terraform state

State is stored **in ATLAS's PostgreSQL, encrypted** with the same key as GitHub tokens (`ENCRYPTION_KEY`). It is restored into each run and saved after each apply, including a **failed** apply (so half-created resources are not forgotten). If the new state cannot be read back after a successful apply, the run is marked failed and the previous state is kept, with a message saying resources may exist that ATLAS does not know about.

- The backup script includes it (it is in the database). **Losing `ENCRYPTION_KEY` loses the state**, as with the GitHub tokens: keep `.env` safe.
- Only Terraform's default local backend is supported. A `backend` block in your code that stores state elsewhere will not work, because ATLAS has no credentials for it.
- A `terraform.tfstate` committed in the repository is ignored (not copied into runs).
- Removing a target that has state is refused unless you confirm the state may be discarded.

## How runs are isolated

- Each run uses a throw-away Docker **volume**. The checkout is copied in with `docker cp`; no folder from your computer or from the worker is mounted.
- The tool runs in a container with all capabilities dropped, `no-new-privileges`, 1 GB memory, 2 CPUs and 512 processes, a 30-minute limit, and **no Docker socket**.
- The container gets no ATLAS secrets: not the database password, JWT secret, encryption key, or GitHub token.
- Containers are named `atlas-iac-<run>-…` and removed afterwards, together with the volume, even when a run fails.
- Images: `hashicorp/terraform:1.13` and `python:3.13-slim-trixie` (Ansible is installed with pip into the throw-away container). Change them with `TERRAFORM_IMAGE` / `ANSIBLE_IMAGE` in `.env`.

## What it does not do (yet)

- **No real cloud credentials.** Nothing real is passed to the tool, so providers that need a login (AWS, Azure, GCP) cannot authenticate to a real cloud. Targets can instead run against local emulators ([CLOUD.md](CLOUD.md)). Without an emulator, what works is providers that need no account (for example `random`, `local`, `null`, `tls`).
- **Ansible cannot reach other machines by SSH**, because ATLAS holds no SSH keys. It works for `localhost` (inside the throw-away container) and for hosts that need no secret from ATLAS. Real remote hosts need credential handling, which is part of the same later work.
- **Variables and secrets.** `terraform.tfvars` files in the repository are used; there is no field for entering variables or secrets in the UI.
- **Check mode is not perfect.** Ansible's `--check` cannot predict tasks that depend on earlier tasks' results; the real run can differ from the preview. Terraform's plan does not have this problem.
- **Approval is not four-eyes.** The person who ran the plan can approve it. Add a second reviewer later if the team needs it.
- **Providers and modules are downloaded on every run** (no cache).

## Trust

Terraform and Ansible code can run arbitrary commands (`local-exec`, `external` data sources, provider code, playbook tasks). **Only run repositories you trust.** The containers have network access (needed to download providers), including to services on your computer and local network. ATLAS limits what the code can do to the host, not what it can reach over the network.
