import { useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";

import { api, type CloudInfo, type Iac, type IacRun, type IacTarget } from "../api";
import { Button, Card, ErrorText, Field, errorMessage } from "../ui";

const STATUS_COLOR: Record<string, string> = {
  succeeded: "text-emerald-400",
  running: "text-amber-400",
  queued: "text-slate-400",
  failed: "text-rose-400",
};

const when = (value: string | null) => (value ? new Date(value).toLocaleString() : "");
const isActive = (status: string) => status === "queued" || status === "running";

function AddTarget({
  projectId,
  environments,
  onAdded,
}: {
  projectId: string;
  environments: CloudInfo["environments"];
  onAdded: (name: string) => void;
}) {
  const [environment, setEnvironment] = useState("none");
  const [name, setName] = useState("");
  const [tool, setTool] = useState<"terraform" | "ansible" | "kubernetes">("terraform");
  const [directory, setDirectory] = useState(".");
  const [playbook, setPlaybook] = useState("");
  const [inventory, setInventory] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.iac.createTarget(projectId, {
        name: name.trim(),
        tool,
        directory: directory.trim() || ".",
        playbook: tool === "ansible" ? playbook.trim() || null : null,
        inventory: tool === "ansible" ? inventory.trim() || null : null,
        environment: tool === "terraform" ? environment : tool === "kubernetes" ? "k8s-local" : "none",
      });
      onAdded(name.trim());
      setName("");
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="grid gap-3 sm:grid-cols-2">
      <Field label="Name (lowercase letters, digits, hyphens)" value={name} onChange={(e) => setName(e.target.value)} required />
      <label className="block text-sm">
        <span className="mb-1 block text-slate-300">Tool</span>
        <select
          value={tool}
          onChange={(e) => setTool(e.target.value as "terraform" | "ansible" | "kubernetes")}
          className="w-full rounded-md border border-slate-700 bg-slate-900 px-3 py-2"
        >
          <option value="terraform">Terraform</option>
          <option value="ansible">Ansible</option>
          <option value="kubernetes">Kubernetes (local K3s cluster)</option>
        </select>
      </label>
      <Field
        label={
          tool === "terraform"
            ? "Folder with the .tf files"
            : tool === "kubernetes"
              ? "Folder with the YAML manifests (searched recursively)"
              : "Folder with the playbook (becomes the root)"
        }
        value={directory}
        onChange={(e) => setDirectory(e.target.value)}
        placeholder="infra"
      />
      {tool === "terraform" && (
        <label className="block text-sm sm:col-span-2">
          <span className="mb-1 block text-slate-300">Where it runs</span>
          <select
            value={environment}
            onChange={(e) => setEnvironment(e.target.value)}
            className="w-full rounded-md border border-slate-700 bg-slate-900 px-3 py-2"
          >
            <option value="none">No cloud (providers that need no account)</option>
            {environments.filter((env) => env.tool === "terraform").map((env) => (
              <option key={env.key} value={env.key}>
                Local emulator: {env.label}
              </option>
            ))}
          </select>
        </label>
      )}
      {tool === "ansible" && (
        <>
          <Field label="Playbook (relative to that folder)" value={playbook} onChange={(e) => setPlaybook(e.target.value)} placeholder="site.yml" required />
          <Field label="Inventory file (optional)" value={inventory} onChange={(e) => setInventory(e.target.value)} placeholder="hosts.ini" />
        </>
      )}
      <div className="sm:col-span-2">
        <ErrorText message={error} />
        <Button type="submit" variant="primary" disabled={busy}>
          Add target
        </Button>
      </div>
    </form>
  );
}

function Approval({
  run,
  target,
  reviewed,
  busy,
  onApprove,
}: {
  run: IacRun;
  target: IacTarget;
  reviewed: boolean;
  busy: boolean;
  onApprove: (confirmName: string | null) => void;
}) {
  const [confirm, setConfirm] = useState("");
  const needsName = run.destroy;
  const ready = reviewed && (!needsName || confirm.trim() === target.name);
  return (
    <div className="mt-2 rounded-md border border-amber-700 bg-amber-950/30 p-3 text-sm">
      <p className="font-medium text-amber-300">
        {run.destroy ? "This plan DESTROYS infrastructure." : "Waiting for your approval."}
      </p>
      <p className="text-slate-300">
        {run.summary} · commit <span className="font-mono">{run.commit_sha?.slice(0, 7)}</span> · plan{" "}
        <span className="font-mono">{run.plan_digest?.slice(0, 12)}</span>
      </p>
      <p className="mb-2 text-xs text-slate-400">
        Read the log first. Applying runs exactly this plan on exactly this commit, and nothing else.
      </p>
      {needsName && (
        <Field
          label={`Type ${target.name} to confirm`}
          value={confirm}
          onChange={(e) => setConfirm(e.target.value)}
        />
      )}
      <Button
        variant={run.destroy ? "danger" : "primary"}
        disabled={busy || !ready}
        onClick={() => {
          if (window.confirm(`Apply this plan to ${target.name}?`)) onApprove(needsName ? confirm.trim() : null);
        }}
      >
        {run.destroy ? "Approve and destroy" : "Approve and apply"}
      </Button>
      {!reviewed && <span className="ml-2 text-xs text-slate-400">Open the log to enable this.</span>}
    </div>
  );
}

export default function InfrastructureSection({ projectId, canEdit }: { projectId: string; canEdit: boolean }) {
  const [data, setData] = useState<Iac | null>(null);
  const [environments, setEnvironments] = useState<CloudInfo["environments"]>([]);
  const [ref, setRef] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [reviewed, setReviewed] = useState<Set<string>>(new Set());
  const [log, setLog] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setData(await api.iac.get(projectId));
    } catch (e) {
      setError(errorMessage(e));
    }
  }, [projectId]);

  const loadLog = useCallback(async () => {
    if (!open) return;
    try {
      setLog((await api.iac.run(projectId, open)).log ?? "");
    } catch (e) {
      setError(errorMessage(e));
    }
  }, [open, projectId]);

  useEffect(() => {
    void load();
  }, [load]);
  useEffect(() => {
    api.cloud
      .get()
      .then((info) => setEnvironments(info.environments))
      .catch(() => setEnvironments([]));
  }, []);
  useEffect(() => {
    void loadLog();
  }, [loadLog]);

  const working = data?.runs.some((r) => isActive(r.status)) ?? false;
  useEffect(() => {
    if (!working) return;
    const timer = window.setInterval(() => {
      void load();
      void loadLog();
    }, 3000);
    return () => window.clearInterval(timer);
  }, [working, load, loadLog]);

  async function run(action: () => Promise<string | void>) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const message = await action();
      if (message) setNotice(message);
      await load();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  function toggleLog(id: string) {
    if (open === id) {
      setOpen(null);
    } else {
      setLog(null);
      setOpen(id);
      setReviewed((previous) => new Set(previous).add(id));
    }
  }

  if (!data) return <ErrorText message={error} />;
  const names = new Map(data.targets.map((t) => [t.id, t]));

  return (
    <section className="space-y-4">
      <div>
        <h2 className="text-lg font-medium">Infrastructure</h2>
        <p className="text-sm text-slate-400">
          Terraform, Ansible and Kubernetes manifests from this repository. Every change is planned first, shown to you, and only
          applied after you approve that exact plan. Only run code you trust: it runs with network access.
        </p>
      </div>
      <ErrorText message={error} />
      {notice && (
        <p role="status" className="text-sm text-emerald-400">
          {notice}
        </p>
      )}
      {!data.worker_online && (
        <p className="rounded-md border border-amber-700 bg-amber-950/30 p-3 text-sm text-amber-300">
          The worker is not running, so plans and applies will wait. Start it with scripts\worker.ps1 start.
        </p>
      )}

      <Card>
        <h3 className="mb-2 font-medium">Targets</h3>
        {data.targets.length === 0 ? (
          <p className="text-sm text-slate-400">No targets yet. Add a Terraform folder, an Ansible playbook or a folder of Kubernetes manifests.</p>
        ) : (
          <ul className="divide-y divide-slate-800">
            {data.targets.map((t) => (
              <li key={t.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
                <span>
                  <span className="font-mono">{t.name}</span>{" "}
                  <span className="text-slate-400">
                    {t.tool} · {t.directory}
                    {t.playbook ? ` · ${t.playbook}` : ""}
                    {t.inventory ? ` · ${t.inventory}` : ""}
                  </span>
                  {t.environment !== "none" && (
                    <span className="ml-2 rounded border border-amber-800 px-1.5 py-0.5 text-xs text-amber-400">
                      {environments.find((e) => e.key === t.environment)?.label ?? t.environment} (local)
                    </span>
                  )}
                  {t.has_state && (
                    <span className="ml-2 rounded border border-sky-800 px-1.5 py-0.5 text-xs text-sky-400">has state</span>
                  )}
                </span>
                {canEdit && (
                  <span className="flex gap-2">
                    <Button
                      disabled={busy || t.busy || !data.has_repository}
                      onClick={() =>
                        void run(async () => {
                          await api.iac.plan(projectId, t.id, ref.trim(), false);
                          return `Plan queued for ${t.name}.`;
                        })
                      }
                    >
                      Plan
                    </Button>
                    {(t.tool === "kubernetes" || (t.tool === "terraform" && t.has_state)) && (
                      <Button
                        variant="danger"
                        disabled={busy || t.busy}
                        onClick={() =>
                          void run(async () => {
                            await api.iac.plan(projectId, t.id, ref.trim(), true);
                            return `Destroy plan queued for ${t.name}. Nothing is destroyed until you approve it.`;
                          })
                        }
                      >
                        Plan destroy
                      </Button>
                    )}
                    <Button
                      disabled={busy || t.busy}
                      onClick={() => {
                        const discard = t.has_state;
                        const message = discard
                          ? `Remove ${t.name} and DISCARD its Terraform state? Resources it created will no longer be tracked.`
                          : `Remove ${t.name}?`;
                        if (!window.confirm(message)) return;
                        void run(async () => {
                          await api.iac.deleteTarget(projectId, t.id, discard);
                          return `${t.name} removed.`;
                        });
                      }}
                    >
                      Remove
                    </Button>
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
        {canEdit && data.targets.length > 0 && (
          <div className="mt-3 max-w-sm">
            <Field
              label="Branch or commit to plan (default branch if empty)"
              value={ref}
              onChange={(e) => setRef(e.target.value)}
              placeholder="main"
            />
          </div>
        )}
      </Card>

      {canEdit && (
        <Card>
          <h3 className="mb-2 font-medium">Add a target</h3>
          <AddTarget
            projectId={projectId}
            environments={environments}
            onAdded={(name) => {
              setNotice(`${name} added.`);
              void load();
            }}
          />
        </Card>
      )}

      <div>
        <h3 className="mb-2 font-medium">Runs</h3>
        {data.runs.length === 0 ? (
          <p className="text-sm text-slate-400">Nothing has been planned yet.</p>
        ) : (
          <ul className="divide-y divide-slate-800 rounded-lg border border-slate-800">
            {data.runs.map((r) => {
              const target = names.get(r.target_id);
              return (
                <li key={r.id} className="px-4 py-2 text-sm">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span>
                      <span className="font-mono">{target?.name ?? "removed target"}</span> ·{" "}
                      {r.action === "plan" ? (r.destroy ? "destroy plan" : "plan") : r.destroy ? "destroy" : "apply"}
                      {r.commit_sha && <span className="font-mono text-slate-400"> · {r.commit_sha.slice(0, 7)}</span>}
                      {r.summary && <span className="text-slate-400"> · {r.summary}</span>}
                    </span>
                    <span className="flex items-center gap-3">
                      <span className={STATUS_COLOR[r.status]}>{r.status}</span>
                      <span className="text-xs text-slate-500">{when(r.queued_at)}</span>
                      {canEdit && (
                        <Button onClick={() => toggleLog(r.id)}>{open === r.id ? "Hide log" : "Log"}</Button>
                      )}
                    </span>
                  </div>
                  {r.error && <p className="text-xs text-rose-400">{r.error}</p>}
                  {canEdit && r.approvable && target && (
                    <Approval
                      run={r}
                      target={target}
                      reviewed={reviewed.has(r.id)}
                      busy={busy}
                      onApprove={(confirmName) =>
                        void run(async () => {
                          await api.iac.apply(projectId, target.id, r.id, r.plan_digest ?? "", confirmName);
                          return "Approved. The apply is queued.";
                        })
                      }
                    />
                  )}
                  {open === r.id && (
                    <pre className="mt-2 max-h-96 overflow-auto rounded-md bg-slate-950 p-3 text-xs text-slate-300">
                      {log ?? "Loading…"}
                    </pre>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </section>
  );
}
