import { useCallback, useEffect, useState } from "react";

import { api, type ContainerList } from "../api";
import { formatMemory, formatPercent } from "../format";
import { Button, Card, ErrorText, errorMessage } from "../ui";

export const STATE_COLOR: Record<string, string> = {
  running: "text-emerald-400",
  restarting: "text-amber-400",
  paused: "text-amber-400",
  created: "text-slate-400",
  exited: "text-slate-500",
  dead: "text-rose-400",
};

export default function ContainersPage() {
  const [data, setData] = useState<ContainerList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setData(await api.containers.list());
      setError(null);
    } catch (e) {
      setError(errorMessage(e));
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(), 5000);
    return () => window.clearInterval(timer);
  }, [load]);

  async function control(projectId: string, action: "start" | "stop", name: string) {
    if (action === "stop" && !window.confirm(`Stop ${name}?`)) return;
    setBusy(true);
    setNotice(null);
    try {
      await api.containers.control(projectId, action);
      setNotice(`${action === "stop" ? "Stop" : "Start"} requested for ${name}.`);
      setError(null);
      await load();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Containers</h1>
        <p className="text-sm text-slate-400">
          Everything running in this computer&apos;s Docker. You can start and stop only the apps ATLAS
          deployed; the rest is read-only here.
        </p>
      </header>

      <ErrorText message={error} />
      {notice && (
        <p role="status" className="text-sm text-emerald-400">
          {notice}
        </p>
      )}

      {data && !data.available && (
        <Card>
          <h2 className="font-medium">No container data</h2>
          <p className="mt-1 text-sm text-slate-400">
            The build worker reads Docker for ATLAS, and it is not running. Start it with{" "}
            <code>scripts\worker.ps1 start</code> (or <code>scripts/worker.sh start</code>) and read
            docs/CICD.md for what that allows.
          </p>
        </Card>
      )}

      {data?.available && data.containers.length === 0 && (
        <p className="text-sm text-slate-400">Docker reports no containers.</p>
      )}

      {data?.available && data.containers.length > 0 && (
        <div className="overflow-x-auto rounded-lg border border-slate-800">
          <table className="w-full text-left text-sm">
            <thead className="bg-slate-900 text-xs uppercase text-slate-400">
              <tr>
                <th className="px-3 py-2">Name</th>
                <th className="px-3 py-2">State</th>
                <th className="px-3 py-2">CPU</th>
                <th className="px-3 py-2">Memory</th>
                <th className="px-3 py-2">Ports</th>
                <th className="px-3 py-2" />
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800">
              {data.containers.map((c) => (
                <tr key={c.id}>
                  <td className="px-3 py-2">
                    <p className="font-mono">{c.name}</p>
                    <p className="text-xs text-slate-500">
                      {c.image}
                      {c.managed && (
                        <span className="ml-2 rounded border border-sky-800 px-1.5 py-0.5 text-sky-400">
                          deployed by ATLAS
                        </span>
                      )}
                      {c.compose_project && (
                        <span className="ml-2 rounded border border-slate-700 px-1.5 py-0.5">
                          compose: {c.compose_project}
                        </span>
                      )}
                    </p>
                  </td>
                  <td className="px-3 py-2">
                    <span className={STATE_COLOR[c.state] ?? "text-slate-300"}>{c.state}</span>
                    <p className="text-xs text-slate-500">{c.status}</p>
                  </td>
                  <td className="px-3 py-2">{formatPercent(c.cpu_percent)}</td>
                  <td className="px-3 py-2">{formatMemory(c.memory_bytes, c.memory_limit_bytes)}</td>
                  <td className="px-3 py-2 font-mono text-xs">{c.ports || "–"}</td>
                  <td className="px-3 py-2 text-right">
                    {c.managed && c.project_id && (
                      <Button
                        disabled={busy}
                        variant={c.state === "running" ? "danger" : "primary"}
                        onClick={() =>
                          void control(c.project_id as string, c.state === "running" ? "stop" : "start", c.name)
                        }
                      >
                        {c.state === "running" ? "Stop" : "Start"}
                      </Button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {data?.available && (
        <p className="text-xs text-slate-500">
          Refreshes every 5 seconds. Data is {data.age_seconds ?? 0}s old.
        </p>
      )}
    </div>
  );
}
