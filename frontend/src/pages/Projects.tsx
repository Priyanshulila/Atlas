import { useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";

import { api, type Project } from "../api";
import { useAuth } from "../auth";
import { Button, Card, ErrorText, Field, errorMessage } from "../ui";

function ProjectForm({
  initial,
  submitLabel,
  onSubmit,
  onCancel,
}: {
  initial: { name: string; description: string };
  submitLabel: string;
  onSubmit: (name: string, description: string) => Promise<void>;
  onCancel?: () => void;
}) {
  const [name, setName] = useState(initial.name);
  const [description, setDescription] = useState(initial.description);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await onSubmit(name, description);
      if (!onCancel) {
        setName("");
        setDescription("");
      }
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-3">
      <Field
        label="Name"
        value={name}
        onChange={(e) => setName(e.target.value)}
        required
        minLength={3}
        maxLength={64}
      />
      <Field
        label="Description"
        value={description}
        onChange={(e) => setDescription(e.target.value)}
        maxLength={500}
      />
      <ErrorText message={error} />
      <div className="flex gap-2">
        <Button type="submit" variant="primary" disabled={busy}>
          {submitLabel}
        </Button>
        {onCancel && <Button onClick={onCancel}>Cancel</Button>}
      </div>
    </form>
  );
}

export default function ProjectsPage() {
  const { user } = useAuth();
  const [projects, setProjects] = useState<Project[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setProjects(await api.projects.list());
      setError(null);
    } catch (e) {
      setError(errorMessage(e));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function remove(project: Project) {
    if (!window.confirm(`Delete project "${project.name}"? This cannot be undone.`)) return;
    try {
      await api.projects.remove(project.id);
      await load();
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  const canCreate = user?.role === "admin" || user?.role === "developer";
  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Projects</h1>
        <p className="text-sm text-slate-400">
          {canCreate
            ? "Developers edit their own projects; administrators edit all."
            : "You have read-only access."}
        </p>
      </header>

      {canCreate && (
        <Card>
          <h2 className="mb-3 text-sm font-medium text-slate-300">New project</h2>
          <ProjectForm
            initial={{ name: "", description: "" }}
            submitLabel="Create project"
            onSubmit={async (name, description) => {
              await api.projects.create(name, description);
              await load();
            }}
          />
        </Card>
      )}

      <ErrorText message={error} />
      {projects === null && !error && <p className="text-sm text-slate-400">Loading…</p>}
      {projects?.length === 0 && <p className="text-sm text-slate-400">No projects yet.</p>}

      <ul className="space-y-3">
        {projects?.map((project) => (
          <li key={project.id}>
            <Card>
              {editing === project.id ? (
                <ProjectForm
                  initial={project}
                  submitLabel="Save"
                  onCancel={() => setEditing(null)}
                  onSubmit={async (name, description) => {
                    await api.projects.update(project.id, name, description);
                    setEditing(null);
                    await load();
                  }}
                />
              ) : (
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <h2 className="font-medium">
                      <a href={`#/projects/${project.id}`} className="hover:text-sky-400 hover:underline">
                        {project.name}
                      </a>
                    </h2>
                    {project.description && (
                      <p className="text-sm text-slate-400">{project.description}</p>
                    )}
                    <p className="mt-1 text-xs text-slate-500">
                      Owner {project.owner_name} · created{" "}
                      {new Date(project.created_at).toLocaleDateString()}
                    </p>
                  </div>
                  {project.can_modify && (
                    <div className="flex gap-2">
                      <Button onClick={() => setEditing(project.id)}>Edit</Button>
                      <Button variant="danger" onClick={() => void remove(project)}>
                        Delete
                      </Button>
                    </div>
                  )}
                </div>
              )}
            </Card>
          </li>
        ))}
      </ul>
    </div>
  );
}
