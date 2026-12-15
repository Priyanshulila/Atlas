import { useCallback, useEffect, useState } from "react";

import { api, type Overview, type Readiness } from "../api";
import { useAuth } from "../auth";
import { Button, Card } from "../ui";

const LABELS: Record<string, string> = { postgres: "PostgreSQL", redis: "Redis", minio: "MinIO" };
const REFRESH_MS = 10_000;

type Health =
  | { kind: "loading" }
  | { kind: "unreachable" }
  | { kind: "loaded"; report: Readiness; checkedAt: Date };

export function ServiceStatus() {
  const [health, setHealth] = useState<Health>({ kind: "loading" });

  const refresh = useCallback(async (signal?: AbortSignal) => {
    try {
      const report = await api.readiness(signal);
      setHealth({ kind: "loaded", report, checkedAt: new Date() });
    } catch {
      if (!signal?.aborted) setHealth({ kind: "unreachable" });
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void refresh(controller.signal);
    const timer = setInterval(() => void refresh(controller.signal), REFRESH_MS);
    return () => {
      controller.abort();
      clearInterval(timer);
    };
  }, [refresh]);

  return (
    <section>
      <div className="flex items-center justify-between">
        <h2 className="text-lg font-medium">Platform services</h2>
        <Button onClick={() => void refresh()}>Refresh</Button>
      </div>
      <p role="status" className="mt-2 text-sm text-slate-300">
        {health.kind === "loading" && "Checking services…"}
        {health.kind === "unreachable" && "The API is not reachable."}
        {health.kind === "loaded" &&
          (health.report.status === "ok"
            ? "All services are operational."
            : "One or more services are down.")}
      </p>
      {health.kind === "loaded" && (
        <>
          <ul className="mt-3 grid gap-4 sm:grid-cols-3">
            {Object.entries(health.report.services).map(([name, service]) => (
              <li key={name}>
                <Card>
                  <h3 className="text-sm text-slate-400">{LABELS[name] ?? name}</h3>
                  <p
                    className={`mt-2 text-lg font-medium ${
                      service.status === "up" ? "text-emerald-400" : "text-rose-400"
                    }`}
                  >
                    {service.status === "up" ? "Up" : "Down"}
                  </p>
                  <p className="text-xs text-slate-500">{service.latency_ms} ms</p>
                </Card>
              </li>
            ))}
          </ul>
          <p className="mt-2 text-xs text-slate-500">
            Last checked {health.checkedAt.toLocaleTimeString()}
          </p>
        </>
      )}
    </section>
  );
}

export default function OverviewPage() {
  const { user } = useAuth();
  const [overview, setOverview] = useState<Overview | null>(null);

  useEffect(() => {
    api.overview().then(setOverview).catch(() => setOverview(null));
  }, []);

  return (
    <div className="space-y-8">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Overview</h1>
        <p className="text-sm text-slate-400">Welcome back, {user?.full_name}.</p>
      </header>
      <ul className="grid gap-4 sm:grid-cols-3">
        <li>
          <Card>
            <h2 className="text-sm text-slate-400">Projects</h2>
            <p className="mt-2 text-3xl font-semibold">{overview?.projects ?? "–"}</p>
          </Card>
        </li>
        {overview?.users != null && (
          <li>
            <Card>
              <h2 className="text-sm text-slate-400">Users</h2>
              <p className="mt-2 text-3xl font-semibold">{overview.users}</p>
            </Card>
          </li>
        )}
        <li>
          <Card>
            <h2 className="text-sm text-slate-400">Your role</h2>
            <p className="mt-2 text-3xl font-semibold capitalize">{user?.role}</p>
          </Card>
        </li>
      </ul>
      <ServiceStatus />
    </div>
  );
}
