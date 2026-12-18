import { useCallback, useEffect, useState } from "react";

import { api, type Monitoring, type MonitoringLogs } from "../api";
import { useAuth } from "../auth";
import { Button, Card, ErrorText, errorMessage, inputClass } from "../ui";

const SEVERITY_COLOR: Record<string, string> = { critical: "text-rose-400", warning: "text-amber-400" };

function Logs() {
  const [service, setService] = useState("");
  const [contains, setContains] = useState("");
  const [data, setData] = useState<MonitoringLogs | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setData(await api.monitoring.logs(service, contains));
      setError(null);
    } catch (e) {
      setError(errorMessage(e));
    }
  }, [service, contains]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <section className="space-y-3">
      <h2 className="text-lg font-medium">Logs</h2>
      <p className="text-sm text-slate-400">The last hour of what ATLAS's own services printed, newest first.</p>
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-sm">
          <span className="mb-1 block text-slate-300">Service</span>
          <select value={service} onChange={(e) => setService(e.target.value)} className={inputClass}>
            <option value="">All services</option>
            {data?.services.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </label>
        <label className="text-sm">
          <span className="mb-1 block text-slate-300">Contains</span>
          <input value={contains} onChange={(e) => setContains(e.target.value)} className={inputClass} placeholder="text to find" />
        </label>
        <Button onClick={() => void load()}>Refresh</Button>
      </div>
      <ErrorText message={error} />
      {data && data.lines.length === 0 && <p className="text-sm text-slate-400">No log lines found.</p>}
      {data && data.lines.length > 0 && (
        <pre className="max-h-96 overflow-auto rounded-md border border-slate-800 bg-slate-950 p-3 text-xs">
          {data.lines.map((l) => `${new Date(Number(l.time.slice(0, -6))).toLocaleTimeString()}  ${l.line}`).join("\n")}
        </pre>
      )}
    </section>
  );
}

export default function MonitoringPage() {
  const { user } = useAuth();
  const [data, setData] = useState<Monitoring | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setData(await api.monitoring.get());
      setError(null);
    } catch (e) {
      setError(errorMessage(e));
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(), 10000);
    return () => window.clearInterval(timer);
  }, [load]);

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Monitoring</h1>
        <p className="text-sm text-slate-400">Metrics, alerts and logs from Prometheus, Alertmanager, Loki and Grafana.</p>
      </header>
      <ErrorText message={error} />
      {!data && !error && <p className="text-sm text-slate-400">Checking the monitoring services…</p>}
      {data && !data.running && (
        <Card>
          <p className="text-sm text-slate-400">
            Monitoring is not running. Start it with <code>scripts\monitoring.ps1 start</code> (see docs/MONITORING.md).
          </p>
        </Card>
      )}
      {data && (
        <>
          <ul className="flex flex-wrap gap-3">
            {data.components.map((c) => (
              <li key={c.name} className="rounded-md border border-slate-800 px-3 py-2 text-sm">
                {c.name}: <span className={c.up ? "text-emerald-400" : "text-slate-500"}>{c.up ? "up" : "down"}</span>
              </li>
            ))}
          </ul>
          {data.running && (
            <p className="text-sm">
              <a
                className="text-sky-400 underline"
                href={`http://127.0.0.1:${data.grafana_port}/d/atlas-overview`}
                target="_blank"
                rel="noopener noreferrer"
              >
                Open the ATLAS dashboard in Grafana
              </a>{" "}
              <span className="text-slate-400">(log in as admin; the password is GRAFANA_ADMIN_PASSWORD in .env)</span>
            </p>
          )}
          {data.running && (
            <section className="space-y-2">
              <h2 className="text-lg font-medium">Alerts</h2>
              {data.alerts.length === 0 ? (
                <p className="text-sm text-emerald-400">No alerts are firing.</p>
              ) : (
                <ul className="space-y-2">
                  {data.alerts.map((a) => (
                    <li key={`${a.name}${a.active_since}`}>
                      <Card>
                        <p className="font-medium">
                          <span className={SEVERITY_COLOR[a.severity ?? ""] ?? "text-slate-300"}>{a.name}</span>{" "}
                          <span className="text-sm text-slate-400">{a.state}</span>
                        </p>
                        {a.summary && <p className="text-sm text-slate-400">{a.summary}</p>}
                      </Card>
                    </li>
                  ))}
                </ul>
              )}
              <p className="text-xs text-slate-500">Alerts are shown here and in Grafana. No notification is sent anywhere.</p>
            </section>
          )}
        </>
      )}
      {data?.running && user?.role === "admin" && <Logs />}
    </div>
  );
}
