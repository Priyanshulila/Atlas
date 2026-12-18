import { useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";

import {
  api,
  ApiError,
  type Commit,
  type GitHubDeployment,
  type Project,
  type Repository,
} from "../api";
import { Button, Card, ErrorText, Field, errorMessage } from "../ui";
import InfrastructureSection from "./Infrastructure";
import SecuritySection from "./Security";
import PipelineSection from "./Pipeline";

const STATE_COLOR: Record<string, string> = {
  success: "text-emerald-400",
  failure: "text-rose-400",
  error: "text-rose-400",
  in_progress: "text-amber-400",
  pending: "text-slate-400",
  queued: "text-slate-400",
  inactive: "text-slate-500",
};

function ConnectForm({ projectId, onDone }: { projectId: string; onDone: (secret: string) => void }) {
  const [reference, setReference] = useState("");
  const [token, setToken] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const created = await api.repository.connect(projectId, reference, token);
      onDone(created.webhook_secret);
    } catch (e) {
      setError(errorMessage(e));
      setBusy(false);
    }
  }

  return (
    <Card>
      <h2 className="mb-1 font-medium">Connect a GitHub repository</h2>
      <p className="mb-4 text-sm text-slate-400">
        Public repositories need no token. For a private one, create a fine-grained personal access
        token on your own GitHub account with read-only access to that repository (Contents,
        Metadata, Deployments). The token is encrypted before it is stored and is never shown again.
      </p>
      <form onSubmit={submit} className="space-y-3">
        <Field
          label="Repository (owner/name or GitHub link)"
          value={reference}
          onChange={(e) => setReference(e.target.value)}
          placeholder="Priyanshulila/Atlas"
          required
        />
        <Field
          label="Token (optional for public repositories)"
          type="password"
          value={token}
          onChange={(e) => setToken(e.target.value)}
          autoComplete="off"
        />
        <ErrorText message={error} />
        <Button type="submit" variant="primary" disabled={busy}>
          Connect
        </Button>
      </form>
    </Card>
  );
}

function WebhookPanel({
  repository,
  projectId,
  secret,
  onSecret,
}: {
  repository: Repository;
  projectId: string;
  secret: string | null;
  onSecret: (secret: string) => void;
}) {
  const [error, setError] = useState<string | null>(null);
  const url = `${window.location.origin}${repository.webhook_path}`;

  async function rotate() {
    if (!window.confirm("Create a new secret? The old one stops working until you update GitHub."))
      return;
    try {
      onSecret((await api.repository.rotateSecret(projectId)).webhook_secret);
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  return (
    <Card>
      <h2 className="mb-1 font-medium">Webhook</h2>
      <p className="mb-3 text-sm text-slate-400">
        In GitHub: Settings → Webhooks → Add webhook. Content type <code>application/json</code>;
        events: Pushes and Deployment statuses. GitHub must be able to reach the URL, which
        <code> localhost</code> is not: use a public address or a tunnel (see docs/GITHUB.md).
      </p>
      <dl className="space-y-2 text-sm">
        <div>
          <dt className="text-slate-400">Payload URL (replace the host if you use a tunnel)</dt>
          <dd className="break-all font-mono text-slate-200">{url}</dd>
        </div>
        <div>
          <dt className="text-slate-400">Secret</dt>
          <dd className="break-all font-mono text-slate-200">
            {secret ?? "Hidden. It was shown once when the repository was connected."}
          </dd>
        </div>
      </dl>
      {secret && (
        <p role="alert" className="mt-2 text-sm text-amber-400">
          Copy this secret now. It will not be shown again.
        </p>
      )}
      <ErrorText message={error} />
      <Button className="mt-3" onClick={() => void rotate()}>
        Create a new secret
      </Button>
    </Card>
  );
}

export default function ProjectDetailPage({ projectId }: { projectId: string }) {
  const [project, setProject] = useState<Project | null>(null);
  const [repository, setRepository] = useState<Repository | null | undefined>(undefined);
  const [commits, setCommits] = useState<Commit[]>([]);
  const [deployments, setDeployments] = useState<GitHubDeployment[]>([]);
  const [secret, setSecret] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [newToken, setNewToken] = useState("");

  const load = useCallback(async () => {
    try {
      setProject(await api.project(projectId));
      try {
        const repo = await api.repository.get(projectId);
        setRepository(repo);
        setCommits(await api.repository.commits(projectId));
        setDeployments(await api.repository.deployments(projectId));
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) setRepository(null);
        else throw e;
      }
    } catch (e) {
      setError(errorMessage(e));
    }
  }, [projectId]);

  useEffect(() => {
    void load();
  }, [load]);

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

  if (!project) {
    return error ? <ErrorText message={error} /> : <p className="text-sm text-slate-400">Loading…</p>;
  }
  const canEdit = project.can_modify;

  return (
    <div className="space-y-6">
      <header>
        <a href="#/projects" className="text-sm text-sky-400 hover:underline">
          ← All projects
        </a>
        <h1 className="mt-2 text-2xl font-semibold tracking-tight">{project.name}</h1>
        {project.description && <p className="text-sm text-slate-400">{project.description}</p>}
      </header>

      <ErrorText message={error} />
      {notice && (
        <p role="status" className="text-sm text-emerald-400">
          {notice}
        </p>
      )}

      {repository === undefined && !error && <p className="text-sm text-slate-400">Loading…</p>}

      {repository === null &&
        (canEdit ? (
          <ConnectForm
            projectId={projectId}
            onDone={(s) => {
              setSecret(s);
              void load();
            }}
          />
        ) : (
          <p className="text-sm text-slate-400">No repository is connected to this project.</p>
        ))}

      {repository && (
        <>
          <Card>
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h2 className="font-medium">
                  <a href={repository.html_url} className="text-sky-400 hover:underline" rel="noreferrer noopener" target="_blank">
                    {repository.full_name}
                  </a>{" "}
                  <span className="rounded border border-slate-700 px-1.5 py-0.5 text-xs text-slate-400">
                    {repository.is_private ? "Private" : "Public"}
                  </span>
                </h2>
                {repository.description && (
                  <p className="text-sm text-slate-400">{repository.description}</p>
                )}
                <p className="mt-1 text-xs text-slate-500">
                  Branch {repository.default_branch}
                  {repository.language && ` · ${repository.language}`} · {repository.stars} stars ·{" "}
                  {repository.open_issues} open issues ·{" "}
                  {repository.last_synced_at
                    ? `synced ${new Date(repository.last_synced_at).toLocaleString()}`
                    : "not synced yet"}
                </p>
              </div>
              {canEdit && (
                <div className="flex gap-2">
                  <Button
                    variant="primary"
                    disabled={busy}
                    onClick={() =>
                      void run(async () => {
                        const r = await api.repository.sync(projectId);
                        return `Synced: ${r.commits_added} new commit(s), ${r.deployments_seen} deployment(s) checked.`;
                      })
                    }
                  >
                    Sync now
                  </Button>
                  <Button
                    variant="danger"
                    disabled={busy}
                    onClick={() => {
                      if (window.confirm("Disconnect this repository and delete its stored commits and token?"))
                        void run(async () => {
                          await api.repository.disconnect(projectId);
                          setSecret(null);
                        });
                    }}
                  >
                    Disconnect
                  </Button>
                </div>
              )}
            </div>
            {!repository.credentials_ok && (
              <p role="alert" className="mt-3 text-sm text-amber-400">
                Stored secrets cannot be read (the encryption key changed, for example after moving to a
                new computer). Enter the token again and create a new webhook secret.
              </p>
            )}
            {canEdit && (
              <form
                className="mt-4 flex flex-wrap items-end gap-2"
                onSubmit={(e) => {
                  e.preventDefault();
                  void run(async () => {
                    await api.repository.setToken(projectId, newToken || null);
                    setNewToken("");
                    return newToken ? "Token replaced." : "Token removed.";
                  });
                }}
              >
                <div className="min-w-60 flex-1">
                  <Field
                    label={repository.has_token ? "Replace token (leave empty to remove)" : "Add a token"}
                    type="password"
                    value={newToken}
                    onChange={(e) => setNewToken(e.target.value)}
                    autoComplete="off"
                  />
                </div>
                <Button type="submit" disabled={busy}>
                  Save token
                </Button>
              </form>
            )}
          </Card>

          {canEdit && (
            <WebhookPanel
              repository={repository}
              projectId={projectId}
              secret={secret}
              onSecret={(s) => {
                setSecret(s);
                void load();
              }}
            />
          )}

          <section>
            <h2 className="mb-2 text-lg font-medium">Recent commits</h2>
            {commits.length === 0 ? (
              <p className="text-sm text-slate-400">
                No commits yet. {canEdit ? "Use Sync now, or set up the webhook." : ""}
              </p>
            ) : (
              <ul className="divide-y divide-slate-800 rounded-lg border border-slate-800">
                {commits.map((c) => (
                  <li key={c.sha} className="px-4 py-2 text-sm">
                    <p className="truncate">{c.message.split("\n")[0]}</p>
                    <p className="text-xs text-slate-500">
                      {c.author_login ?? c.author_name} ·{" "}
                      {c.url ? (
                        <a href={c.url} className="font-mono text-sky-400 hover:underline" rel="noreferrer noopener" target="_blank">
                          {c.sha.slice(0, 7)}
                        </a>
                      ) : (
                        <span className="font-mono">{c.sha.slice(0, 7)}</span>
                      )}
                      {c.branch && ` · ${c.branch}`} · {new Date(c.committed_at).toLocaleString()}
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section>
            <h2 className="mb-2 text-lg font-medium">Deployments reported by GitHub</h2>
            {deployments.length === 0 ? (
              <p className="text-sm text-slate-400">No deployments reported.</p>
            ) : (
              <ul className="divide-y divide-slate-800 rounded-lg border border-slate-800">
                {deployments.map((d) => (
                  <li key={d.github_id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2 text-sm">
                    <span>
                      {d.environment} · <span className="font-mono">{d.sha.slice(0, 7)}</span> ({d.ref})
                    </span>
                    <span className={STATE_COLOR[d.state] ?? "text-slate-300"}>{d.state.replace("_", " ")}</span>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <PipelineSection
            projectId={projectId}
            canEdit={canEdit}
            defaultBranch={repository.default_branch}
          />

          <InfrastructureSection projectId={projectId} canEdit={canEdit} />

          <SecuritySection projectId={projectId} canEdit={canEdit} />
        </>
      )}
    </div>
  );
}
