import { useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";

import {
  api,
  type Build,
  type Deployment,
  type Pipeline,
  type PipelineSettingsInput,
  type ProjectContainer,
} from "../api";
import { formatMemory, formatPercent } from "../format";
import { Button, Card, ErrorText, Field, errorMessage } from "../ui";
import { STATE_COLOR } from "./Containers";

const STATUS_COLOR: Record<string, string> = {
  succeeded: "text-emerald-400",
  running: "text-amber-400",
  queued: "text-slate-400",
  failed: "text-rose-400",
  cancelled: "text-slate-500",
};

const when = (value: string | null) => (value ? new Date(value).toLocaleString() : "");
const isActive = (status: string) => status === "queued" || status === "running";

function parsePort(value: string): number | null {
  const n = Number.parseInt(value, 10);
  return Number.isNaN(n) ? null : n;
}

function SettingsForm({
  projectId,
  pipeline,
  onSaved,
}: {
  projectId: string;
  pipeline: Pipeline;
  onSaved: (message: string) => void;
}) {
  const s = pipeline.settings;
  const [imageRepo, setImageRepo] = useState(s?.image_repo ?? "");
  const [username, setUsername] = useState(s?.registry_username ?? "");
  const [dockerfile, setDockerfile] = useState(s?.dockerfile ?? "Dockerfile");
  const [context, setContext] = useState(s?.context_dir ?? ".");
  const [testCommand, setTestCommand] = useState(s?.test_command ?? "");
  const [branch, setBranch] = useState(s?.auto_build_branch ?? "");
  const [containerPort, setContainerPort] = useState(s?.container_port?.toString() ?? "");
  const [hostPort, setHostPort] = useState(s?.host_port?.toString() ?? "");
  const [token, setToken] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const pushes = imageRepo.trim().startsWith("ghcr.io/");

  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    const input: PipelineSettingsInput = {
      image_repo: imageRepo.trim(),
      registry_username: pushes ? username.trim() || null : null,
      dockerfile: dockerfile.trim() || "Dockerfile",
      context_dir: context.trim() || ".",
      test_command: testCommand.trim() || null,
      auto_build_branch: branch.trim() || null,
      container_port: parsePort(containerPort),
      host_port: parsePort(hostPort),
    };
    try {
      await api.pipeline.saveSettings(projectId, input);
      if (token) await api.pipeline.setRegistryToken(projectId, token);
      setToken("");
      onSaved("Pipeline settings saved.");
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  async function removeToken() {
    try {
      await api.pipeline.setRegistryToken(projectId, null);
      onSaved("Registry token removed.");
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  return (
    <Card>
      <h2 className="mb-1 font-medium">Pipeline settings</h2>
      <p className="mb-4 text-sm text-slate-400">
        ATLAS builds the repository&apos;s Dockerfile, runs your test command inside the new image
        (no network), and can push the image to GitHub&apos;s registry. Only build repositories you
        trust: a Dockerfile can run any command on the build machine.
      </p>
      <form onSubmit={save} className="grid gap-3 sm:grid-cols-2">
        <Field
          label="Image name (ghcr.io/owner/name pushes it, my-app stays local)"
          value={imageRepo}
          onChange={(e) => setImageRepo(e.target.value)}
          placeholder="my-app"
          required
        />
        {pushes && (
          <Field
            label="GitHub username for ghcr.io"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            required
          />
        )}
        <Field label="Dockerfile path" value={dockerfile} onChange={(e) => setDockerfile(e.target.value)} />
        <Field label="Build context folder" value={context} onChange={(e) => setContext(e.target.value)} />
        <div className="sm:col-span-2">
          <Field
            label="Test command (runs inside the image; leave empty to skip tests)"
            value={testCommand}
            onChange={(e) => setTestCommand(e.target.value)}
            placeholder="pytest -q"
          />
        </div>
        <Field
          label="Build automatically when this branch is pushed (optional)"
          value={branch}
          onChange={(e) => setBranch(e.target.value)}
          placeholder="main"
        />
        <div className="grid grid-cols-2 gap-3">
          <Field
            label="App port inside container"
            inputMode="numeric"
            value={containerPort}
            onChange={(e) => setContainerPort(e.target.value)}
            placeholder="80"
          />
          <Field
            label="Port on this computer"
            inputMode="numeric"
            value={hostPort}
            onChange={(e) => setHostPort(e.target.value)}
            placeholder="18080"
          />
        </div>
        {pushes && (
          <div className="sm:col-span-2">
            <Field
              label={
                s?.has_registry_token
                  ? "Replace the ghcr.io token (leave empty to keep the current one)"
                  : "ghcr.io token (a classic token with write:packages)"
              }
              type="password"
              value={token}
              onChange={(e) => setToken(e.target.value)}
              autoComplete="off"
            />
          </div>
        )}
        <div className="flex flex-wrap items-center gap-2 sm:col-span-2">
          <Button type="submit" variant="primary" disabled={busy}>
            Save settings
          </Button>
          {pushes && s?.has_registry_token && (
            <Button variant="danger" onClick={() => void removeToken()}>
              Remove token
            </Button>
          )}
          <span className="text-xs text-slate-500">
            Deployed apps listen on 127.0.0.1 only. Leave the ports empty to publish nothing.
          </span>
        </div>
        <div className="sm:col-span-2">
          <ErrorText message={error} />
        </div>
      </form>
      {s && !s.credentials_ok && (
        <p role="alert" className="mt-3 text-sm text-amber-400">
          The stored registry token cannot be read (the encryption key changed). Enter it again.
        </p>
      )}
      {s?.pushes_to_registry && !s.has_registry_token && (
        <p role="alert" className="mt-3 text-sm text-amber-400">
          No token is stored, so builds will fail at the push step.
        </p>
      )}
    </Card>
  );
}

function LogView({ text }: { text: string | null }) {
  return (
    <pre className="mt-2 max-h-96 overflow-auto rounded-md border border-slate-800 bg-slate-950 p-3 text-xs text-slate-300">
      {text === null ? "Loading…" : text || "(empty)"}
    </pre>
  );
}

export default function PipelineSection({
  projectId,
  canEdit,
  defaultBranch,
}: {
  projectId: string;
  canEdit: boolean;
  defaultBranch: string;
}) {
  const [pipeline, setPipeline] = useState<Pipeline | null>(null);
  const [builds, setBuilds] = useState<Build[]>([]);
  const [deployments, setDeployments] = useState<Deployment[]>([]);
  const [box, setBox] = useState<ProjectContainer | null>(null);
  const [ref, setRef] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState<{ kind: "build" | "deployment"; id: string } | null>(null);
  const [log, setLog] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [info, b, d, c] = await Promise.all([
        api.pipeline.get(projectId),
        api.pipeline.builds(projectId),
        api.pipeline.deployments(projectId),
        api.containers.forProject(projectId),
      ]);
      setPipeline(info);
      setBuilds(b);
      setDeployments(d);
      setBox(c);
    } catch (e) {
      setError(errorMessage(e));
    }
  }, [projectId]);

  const loadLog = useCallback(async () => {
    if (!open) return;
    try {
      const item =
        open.kind === "build"
          ? await api.pipeline.build(projectId, open.id)
          : await api.pipeline.deployment(projectId, open.id);
      setLog(item.log ?? "");
    } catch (e) {
      setError(errorMessage(e));
    }
  }, [open, projectId]);

  useEffect(() => {
    void load();
  }, [load]);
  useEffect(() => {
    void loadLog();
  }, [loadLog]);

  const working =
    builds.some((b) => isActive(b.status)) || deployments.some((d) => isActive(d.status));
  // Faster refresh while something is changing; otherwise every 10 s so usage figures stay current.
  const refreshing = working || box?.pending != null || box?.container?.state === "running";
  useEffect(() => {
    if (!refreshing) return;
    const timer = window.setInterval(() => {
      void load();
      void loadLog();
    }, working || box?.pending ? 3000 : 10000);
    return () => window.clearInterval(timer);
  }, [refreshing, working, box?.pending, load, loadLog]);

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

  function toggleLog(kind: "build" | "deployment", id: string) {
    if (open?.id === id) {
      setOpen(null);
    } else {
      setLog(null);
      setOpen({ kind, id });
    }
  }

  if (!pipeline) {
    return error ? <ErrorText message={error} /> : <p className="text-sm text-slate-400">Loading…</p>;
  }
  const configured = pipeline.settings !== null;
  const currentBuildId = pipeline.current_deployment?.build_id;
  const current = pipeline.current_deployment;

  return (
    <section className="space-y-4">
      <h2 className="text-xl font-semibold tracking-tight">Build &amp; deploy</h2>

      {!pipeline.worker_online && (
        <p role="status" className="rounded-md border border-amber-900 bg-amber-950/40 p-3 text-sm text-amber-300">
          The build worker is not running, so builds and deployments will wait in the queue. Start it
          with <code>scripts\worker.ps1 start</code> (or <code>scripts/worker.sh start</code>). It
          uses the Docker socket: read docs/CICD.md first.
        </p>
      )}

      <ErrorText message={error} />
      {notice && (
        <p role="status" className="text-sm text-emerald-400">
          {notice}
        </p>
      )}

      {canEdit ? (
        <SettingsForm
          key={JSON.stringify(pipeline.settings)}
          projectId={projectId}
          pipeline={pipeline}
          onSaved={(m) => {
            setNotice(m);
            void load();
          }}
        />
      ) : (
        !configured && <p className="text-sm text-slate-400">No pipeline is set up for this project.</p>
      )}

      {configured && (
        <>
          <Card>
            <div className="flex flex-wrap items-end justify-between gap-3">
              <div>
                <h3 className="font-medium">Running now</h3>
                {current ? (
                  <p className="text-sm text-slate-300">
                    <span className="font-mono">{current.commit_sha?.slice(0, 7) ?? "?"}</span> ({current.ref})
                    {" · "}
                    {current.kind === "rollback" ? "rolled back" : "deployed"} {when(current.finished_at)}
                    {pipeline.settings?.host_port && (
                      <>
                        {" · "}
                        <span className="font-mono">127.0.0.1:{pipeline.settings.host_port}</span>
                      </>
                    )}
                  </p>
                ) : (
                  <p className="text-sm text-slate-400">Nothing is deployed yet.</p>
                )}
                {box?.container && (
                  <p className="mt-1 text-sm">
                    Container:{" "}
                    <span className={STATE_COLOR[box.container.state] ?? "text-slate-300"}>
                      {box.container.state}
                    </span>
                    {box.container.state === "running" && (
                      <span className="text-slate-400">
                        {" · "}CPU {formatPercent(box.container.cpu_percent)}
                        {" · "}memory{" "}
                        {formatMemory(box.container.memory_bytes, box.container.memory_limit_bytes)}
                      </span>
                    )}
                    {box.pending && (
                      <span className="text-amber-400">
                        {" · "}
                        {box.pending.action === "stop" ? "stopping…" : "starting…"}
                      </span>
                    )}
                  </p>
                )}
                {box?.last?.status === "failed" && !box.pending && (
                  <p className="text-xs text-rose-400">
                    Last {box.last.action} failed: {box.last.error}
                  </p>
                )}
              </div>
              {canEdit && box?.container && box.available && (
                <Button
                  variant={box.container.state === "running" ? "danger" : "primary"}
                  disabled={busy || working || box.pending !== null}
                  onClick={() => {
                    const action = box.container?.state === "running" ? "stop" : "start";
                    if (action === "stop" && !window.confirm("Stop the running app?")) return;
                    void run(async () => {
                      await api.containers.control(projectId, action);
                      return action === "stop" ? "Stop requested." : "Start requested.";
                    });
                  }}
                >
                  {box.container.state === "running" ? "Stop app" : "Start app"}
                </Button>
              )}
              {canEdit && (
                <form
                  className="flex flex-wrap items-end gap-2"
                  onSubmit={(e) => {
                    e.preventDefault();
                    void run(async () => {
                      await api.pipeline.startBuild(projectId, ref.trim());
                      return "Build queued.";
                    });
                  }}
                >
                  <div className="w-56">
                    <Field
                      label={`Branch or commit (default ${defaultBranch})`}
                      value={ref}
                      onChange={(e) => setRef(e.target.value)}
                      placeholder={defaultBranch}
                    />
                  </div>
                  <Button type="submit" variant="primary" disabled={busy || working}>
                    Build now
                  </Button>
                </form>
              )}
            </div>
          </Card>

          <div>
            <h3 className="mb-2 font-medium">Builds</h3>
            {builds.length === 0 ? (
              <p className="text-sm text-slate-400">No builds yet.</p>
            ) : (
              <ul className="divide-y divide-slate-800 rounded-lg border border-slate-800">
                {builds.map((b) => (
                  <li key={b.id} className="px-4 py-2 text-sm">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span>
                        <span className={STATUS_COLOR[b.status]}>{b.status}</span>
                        {b.stage && isActive(b.status) && <span className="text-slate-500"> ({b.stage})</span>}
                        {" · "}
                        <span className="font-mono">{(b.commit_sha ?? b.ref).slice(0, 7)}</span>
                        {b.commit_sha && b.ref !== b.commit_sha && ` (${b.ref})`}
                        {b.status === "succeeded" && (
                          <span className="text-slate-500">
                            {" · "}
                            {b.tests_ran ? "tests passed" : "no tests run"}
                            {b.pushed ? " · pushed" : " · local image"}
                          </span>
                        )}
                        <span className="text-slate-500">
                          {" · "}
                          {b.trigger === "webhook" ? "push" : "manual"} · {when(b.queued_at)}
                        </span>
                      </span>
                      <span className="flex gap-2">
                        {canEdit && (
                          <Button onClick={() => toggleLog("build", b.id)}>
                            {open?.id === b.id ? "Hide log" : "Log"}
                          </Button>
                        )}
                        {canEdit && isActive(b.status) && (
                          <Button
                            variant="danger"
                            disabled={busy}
                            onClick={() =>
                              void run(async () => {
                                await api.pipeline.cancelBuild(projectId, b.id);
                                return "Cancelling…";
                              })
                            }
                          >
                            Cancel
                          </Button>
                        )}
                        {canEdit && b.status === "succeeded" && b.id !== currentBuildId && (
                          <Button
                            variant="primary"
                            disabled={busy || working}
                            onClick={() => {
                              if (
                                window.confirm(
                                  "Deploy this build? The running version is stopped and replaced; if the new one fails to start, ATLAS restores the old one.",
                                )
                              )
                                void run(async () => {
                                  await api.pipeline.deploy(projectId, b.id);
                                  return "Deployment queued.";
                                });
                            }}
                          >
                            Deploy
                          </Button>
                        )}
                      </span>
                    </div>
                    {b.error && <p className="text-xs text-rose-400">{b.error}</p>}
                    {open?.kind === "build" && open.id === b.id && <LogView text={log} />}
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div>
            <h3 className="mb-2 font-medium">Deployment history</h3>
            {deployments.length === 0 ? (
              <p className="text-sm text-slate-400">No deployments yet.</p>
            ) : (
              <ul className="divide-y divide-slate-800 rounded-lg border border-slate-800">
                {deployments.map((d) => (
                  <li key={d.id} className="px-4 py-2 text-sm">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span>
                        <span className={STATUS_COLOR[d.status]}>{d.status}</span>
                        {d.is_current && (
                          <span className="ml-2 rounded border border-emerald-800 px-1.5 py-0.5 text-xs text-emerald-400">
                            running
                          </span>
                        )}
                        {" · "}
                        {d.kind === "rollback" ? "rollback to " : ""}
                        <span className="font-mono">{d.commit_sha?.slice(0, 7) ?? "?"}</span> ({d.ref})
                        <span className="text-slate-500"> · {when(d.queued_at)}</span>
                      </span>
                      <span className="flex gap-2">
                        {canEdit && (
                          <Button onClick={() => toggleLog("deployment", d.id)}>
                            {open?.id === d.id ? "Hide log" : "Log"}
                          </Button>
                        )}
                        {canEdit && d.status === "succeeded" && !d.is_current && (
                          <Button
                            disabled={busy || working}
                            onClick={() => {
                              if (
                                window.confirm(
                                  "Roll back? This version replaces the one that is running now.",
                                )
                              )
                                void run(async () => {
                                  await api.pipeline.rollback(projectId, d.id);
                                  return "Rollback queued.";
                                });
                            }}
                          >
                            Roll back to this
                          </Button>
                        )}
                      </span>
                    </div>
                    {d.error && <p className="text-xs text-rose-400">{d.error}</p>}
                    {open?.kind === "deployment" && open.id === d.id && <LogView text={log} />}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </>
      )}
    </section>
  );
}
