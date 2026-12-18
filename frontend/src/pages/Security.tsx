import { useCallback, useEffect, useState } from "react";

import { api, type Scan, type Scans } from "../api";
import { Button, ErrorText, errorMessage } from "../ui";

const KINDS: { kind: Scan["kind"]; label: string; help: string }[] = [
  { kind: "secrets", label: "Secrets", help: "Gitleaks looks for passwords and keys in the code and its recent history." },
  { kind: "dependencies", label: "Dependencies", help: "Trivy looks for known vulnerabilities and risky configuration in the code." },
  { kind: "image", label: "Image", help: "Trivy checks the packages inside the latest successfully built image." },
];
const SEVERITY_COLOR: Record<string, string> = {
  critical: "text-rose-400",
  high: "text-orange-400",
  medium: "text-amber-400",
  low: "text-slate-300",
  unknown: "text-slate-400",
};
const active = (s: string) => s === "queued" || s === "running";

function Detail({ projectId, scan }: { projectId: string; scan: Scan }) {
  const [full, setFull] = useState<Scan | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.scans
      .detail(projectId, scan.id)
      .then(setFull)
      .catch((e) => setError(errorMessage(e)));
  }, [projectId, scan.id]);
  if (!full) return <ErrorText message={error} />;
  return (
    <div className="mt-2 space-y-2">
      {full.findings && full.findings.length > 0 && (
        <table className="w-full text-left text-xs">
          <thead className="text-slate-400">
            <tr>
              <th className="pr-3">Severity</th>
              <th className="pr-3">Finding</th>
              <th className="pr-3">Where</th>
              <th>Fix</th>
            </tr>
          </thead>
          <tbody>
            {full.findings.map((f, i) => (
              <tr key={i} className="border-t border-slate-800 align-top">
                <td className={`pr-3 ${SEVERITY_COLOR[f.severity] ?? ""}`}>{f.severity}</td>
                <td className="pr-3">
                  {f.id}
                  {f.title ? ` – ${f.title}` : ""}
                  {f.package ? ` (${f.package} ${f.installed ?? ""})` : ""}
                </td>
                <td className="min-w-32 pr-3 wrap-anywhere">
                  {f.target}
                  {f.line ? `:${f.line}` : ""}
                  {f.commit ? ` @${f.commit}` : ""}
                </td>
                <td>{f.fixed ? `upgrade to ${f.fixed}` : ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {full.findings && full.findings.length === 0 && full.status === "succeeded" && (
        <p className="text-xs text-slate-400">Nothing to show.</p>
      )}
      {full.log && <pre className="max-h-60 overflow-auto rounded-md border border-slate-800 bg-slate-950 p-2 text-xs">{full.log}</pre>}
    </div>
  );
}

export default function SecuritySection({ projectId, canEdit }: { projectId: string; canEdit: boolean }) {
  const [data, setData] = useState<Scans | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setData(await api.scans.get(projectId));
    } catch (e) {
      setError(errorMessage(e));
    }
  }, [projectId]);

  useEffect(() => {
    void load();
  }, [load]);

  const working = data?.scans.some((s) => active(s.status)) ?? false;
  useEffect(() => {
    if (!working) return;
    const timer = window.setInterval(() => void load(), 3000);
    return () => window.clearInterval(timer);
  }, [working, load]);

  async function start(kind: Scan["kind"]) {
    setBusy(true);
    setError(null);
    try {
      await api.scans.start(projectId, kind);
      await load();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  if (!data) return <ErrorText message={error} />;
  const running = (kind: string) => data.scans.some((s) => s.kind === kind && active(s.status));
  const latest = (kind: string) => data.scans.find((s) => s.kind === kind && !active(s.status));

  return (
    <section className="space-y-3">
      <div>
        <h2 className="text-lg font-medium">Security</h2>
        <p className="text-sm text-slate-400">
          Scans run on this computer in throw-away containers. Secret values are never stored, only where they are. The result is
          advice: nothing is blocked automatically.
        </p>
      </div>
      <ErrorText message={error} />
      {!data.worker_online && (
        <p className="text-sm text-amber-400">The worker is not running, so scans will wait. Start it with scripts/worker (see docs/CICD.md).</p>
      )}
      <ul className="space-y-2">
        {KINDS.map(({ kind, label, help }) => {
          const last = latest(kind);
          const unavailable = kind === "image" ? !data.has_image : !data.has_repository;
          return (
            <li key={kind} className="rounded-md border border-slate-800 p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <span className="font-medium">{label}</span>
                  <span className="ml-2 text-xs text-slate-400">{help}</span>
                </div>
                {canEdit && (
                  <Button disabled={busy || running(kind) || unavailable} onClick={() => void start(kind)}>
                    {running(kind) ? "Scanning…" : `Scan ${label.toLowerCase()}`}
                  </Button>
                )}
              </div>
              {unavailable && (
                <p className="mt-1 text-xs text-slate-400">
                  {kind === "image" ? "Build an image first." : "Connect a repository first."}
                </p>
              )}
              {last && (
                <div className="mt-2 text-sm">
                  <span className={last.status === "failed" ? "text-rose-400" : last.passed ? "text-emerald-400" : "text-amber-400"}>
                    {last.status === "failed" ? `Failed: ${last.error}` : last.passed ? "Passed" : "Needs attention"}
                  </span>
                  {last.summary && <span className="ml-2 text-slate-300">{last.summary}</span>}
                  <span className="ml-2 text-xs text-slate-500">
                    {last.ref}
                    {last.commit_sha ? ` @${last.commit_sha.slice(0, 7)}` : ""}
                  </span>
                  <Button className="ml-3" onClick={() => setOpen(open === last.id ? null : last.id)}>
                    {open === last.id ? "Hide details" : "Details"}
                  </Button>
                  {open === last.id && <Detail projectId={projectId} scan={last} />}
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
