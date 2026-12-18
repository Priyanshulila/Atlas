import { useCallback, useEffect, useState } from "react";

import { api, type CloudInfo, type Cluster } from "../api";
import { Card, ErrorText, errorMessage } from "../ui";

export default function CloudPage() {
  const [data, setData] = useState<CloudInfo | null>(null);
  const [cluster, setCluster] = useState<Cluster | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setData(await api.cloud.get());
      setCluster(await api.cloud.cluster());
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

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Cloud</h1>
        <p className="text-sm text-slate-400">
          Local stand-ins for AWS, Google Cloud and Azure, running in Docker on this computer. Nothing here
          touches a real cloud account and no real credentials are used or stored.
        </p>
      </header>
      <ErrorText message={error} />
      {data && !data.available && (
        <Card>
          <p className="text-sm text-slate-400">
            The build worker reads Docker for ATLAS, and it is not running, so the state of the emulators is
            unknown. Start it with <code>scripts\worker.ps1 start</code>.
          </p>
        </Card>
      )}
      <ul className="space-y-3">
        {data?.emulators.map((e) => (
          <li key={e.cloud}>
            <Card>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="font-medium">
                  {e.name} <span className="text-sm text-slate-400">({e.software})</span>
                </h2>
                <span className={e.running ? "text-emerald-400" : "text-slate-500"}>
                  {data.available ? (e.running ? "running" : e.state ?? "not started") : "unknown"}
                </span>
              </div>
              <p className="mt-1 text-sm text-slate-400">{e.note}</p>
              {!e.terraform && (
                <p className="mt-1 text-sm text-amber-400">Cannot be used from Terraform targets.</p>
              )}
            </Card>
          </li>
        ))}
      </ul>
      <section className="space-y-3">
        <h2 className="text-lg font-medium">Kubernetes cluster</h2>
        {cluster && !cluster.running && (
          <p className="text-sm text-slate-400">
            Not running, or the worker is off. Start the cluster with <code>scripts\k8s.ps1 start</code> (it runs
            privileged, see docs/KUBERNETES.md). Deploy to it by adding a Kubernetes target on a project page.
          </p>
        )}
        {cluster?.running && (
          <Card>
            <p className="text-sm text-slate-300">
              {cluster.nodes.map((n) => `${n.name} ${n.ready ? "ready" : "not ready"} ${n.version ?? ""}`).join(", ")}
            </p>
            <h3 className="mt-3 text-sm font-medium text-slate-300">Deployments</h3>
            {cluster.deployments.length === 0 ? (
              <p className="text-sm text-slate-400">None.</p>
            ) : (
              <ul className="text-sm">
                {cluster.deployments.map((d) => (
                  <li key={`${d.namespace}/${d.name}`} className="flex justify-between border-b border-slate-800 py-1">
                    <span>
                      {d.namespace}/{d.name}
                    </span>
                    <span className={d.ready === d.desired ? "text-emerald-400" : "text-amber-400"}>
                      {d.ready}/{d.desired} ready
                    </span>
                  </li>
                ))}
              </ul>
            )}
            <h3 className="mt-3 text-sm font-medium text-slate-300">Pods ({cluster.pods_total})</h3>
            <ul className="text-sm">
              {cluster.pods.map((p) => (
                <li key={`${p.namespace}/${p.name}`} className="flex justify-between border-b border-slate-800 py-1">
                  <span>
                    {p.namespace}/{p.name}
                  </span>
                  <span className={p.ready ? "text-emerald-400" : "text-amber-400"}>
                    {p.phase}
                    {p.restarts > 0 ? ` · ${p.restarts} restarts` : ""}
                  </span>
                </li>
              ))}
            </ul>
          </Card>
        )}
      </section>
      <p className="text-sm text-slate-400">
        Start or stop them with <code>scripts\cloud.ps1 start</code> / <code>stop</code> (or{" "}
        <code>scripts/cloud.sh</code>). Their data lives in memory and is lost when they stop. Pick an emulator
        when you add a Terraform target on a project page.
      </p>
    </div>
  );
}
