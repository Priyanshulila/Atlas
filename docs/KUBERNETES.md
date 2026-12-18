# Kubernetes (Phase 7)

ATLAS can deploy plain Kubernetes manifests from a connected repository to a **local one-node K3s cluster** that runs in Docker on your computer. It uses the same flow as Terraform and Ansible: **plan, review, approve, apply**. No real cluster and no credentials are involved.

## Using it

```powershell
scripts\worker.ps1 start    # the worker does all the work
scripts\k8s.ps1 start       # about 30 seconds until ready; the first start pulls ~325 MB
```

(`scripts/k8s.sh` on Linux/macOS; `stop`, `reset`, `logs` and `status` also exist.)

1. On a project page, **Add target**, tool **Kubernetes**, and the folder that holds your YAML manifests (searched recursively; plain YAML only, no Helm or Kustomize).
2. **Plan**: ATLAS runs `kubectl diff` against the cluster and shows what would change.
3. Read the log, then **Approve and apply**. Apply runs `kubectl apply` on exactly the commit that was planned.
4. **Plan destroy** shows what `kubectl delete` would remove; applying it needs the target name typed in.
5. The **Cloud** page lists the cluster's nodes, deployments and pods (read only, refreshed every few seconds).

A Service of type `NodePort` with `nodePort: 30080` is reachable at `http://127.0.0.1:8480` (change the port with `K8S_NODEPORT_PORT` in `.env`). It is bound to this computer only. Other NodePorts are not published.

## How it works

- The cluster is the `k3s` service (Compose profile `k8s`, image pinned by digest). Nothing publishes its API; **only the worker reaches it**, by running `kubectl` inside the K3s container with `docker exec`. ATLAS never holds a kubeconfig.
- The manifests are copied into the container with `docker cp` for the run and deleted afterwards.
- **Plan** is `kubectl diff`. If the manifests create a namespace *and* things in it, no diff can be computed for the missing namespace, so the plan lists what would be created instead and says there is no detailed diff.
- The approval covers the **commit** and the action (apply or destroy), like Ansible. Unlike Terraform there is no saved plan file: Kubernetes has none. If someone changes the cluster between plan and apply, apply acts on the cluster as it is *then* (`kubectl apply` is a three-way merge). Plans expire after 24 hours and a newer run invalidates them.
- Failed applies are reported as "some changes may have been made". `kubectl apply` is not transactional.

## Security: read this

**The cluster container must run privileged.** K3s starts containers itself, which needs that. This is the one privileged container in ATLAS (the worker has the Docker socket, but is not privileged). A pod that escaped the cluster could reach the Docker Desktop VM. To make that hard:

| Risk | Handling |
|---|---|
| A manifest asks for a privileged pod, hostPath, host network or PID namespace | The cluster enforces the **Pod Security "baseline"** policy in every namespace except `kube-system` (`k8s/admission.yaml`). Tested: a privileged pod is rejected with "violates PodSecurity baseline". Plan shows the error, so you see it before approving |
| Reaching the cluster API | Not published; no kubeconfig leaves the container; only the worker execs into it |
| Reaching ATLAS from a pod | The cluster is on its own Docker network (`k8s`), separate from PostgreSQL, Redis and the API |
| Exposure on the LAN | Only `127.0.0.1:8480` (NodePort 30080) is published |
| Who can deploy | Admins and the project's developer owner, as for IaC; a human approves every apply |

What baseline does **not** stop: pods running as root, pods reading each other's traffic (no NetworkPolicy enforcement is configured), resource hogs (no quotas; the container is limited to 2 GB). It is a development cluster for your own code. **Do not deploy code you do not trust.**

## Limits

- One node, K3s defaults except: Traefik, metrics-server and the service load balancer are disabled. `local-path` storage is available.
- The cluster's data lives in the container. `scripts/k8s stop` keeps it, `reset` deletes it. It is never part of a backup.
- Images must be pullable by the cluster itself (public registries). Images built by ATLAS exist in the Docker engine, not in K3s's own image store, so they are **not** visible to the cluster. Pushing to a registry the cluster can reach is not built.
- No Helm, Kustomize, secrets management, rollout waiting or rollback in this phase.
