import { useCallback, useEffect, useState } from "react";

import { api, type AuditEvent, type AuditVerification } from "../api";
import { Button, ErrorText, errorMessage, inputClass } from "../ui";

export default function AuditPage() {
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [next, setNext] = useState<number | null>(null);
  const [contains, setContains] = useState("");
  const [actor, setActor] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [check, setCheck] = useState<AuditVerification | null>(null);

  const load = useCallback(
    async (before: number | null) => {
      try {
        const page = await api.audit.list(before, contains, actor);
        setEvents((previous) => (before ? [...previous, ...page.events] : page.events));
        setNext(page.next_before);
        setError(null);
      } catch (e) {
        setError(errorMessage(e));
      }
    },
    [contains, actor],
  );

  useEffect(() => {
    void load(null);
  }, [load]);

  async function verify() {
    try {
      setCheck(await api.audit.verify());
      setError(null);
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-2xl font-semibold">Audit log</h1>
        <p className="text-sm text-slate-400">
          Every change made through ATLAS and every sign-in attempt: who, what and the result. Passwords, tokens and request contents
          are never recorded. Entries cannot be edited or deleted, and each one is chained to the one before it.
        </p>
      </div>
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-sm">
          <span className="mb-1 block text-slate-300">Action contains</span>
          <input value={contains} onChange={(e) => setContains(e.target.value)} className={inputClass} placeholder="e.g. /iac" />
        </label>
        <label className="text-sm">
          <span className="mb-1 block text-slate-300">Person (e-mail)</span>
          <input value={actor} onChange={(e) => setActor(e.target.value)} className={inputClass} />
        </label>
        <Button onClick={() => void load(null)}>Refresh</Button>
        <Button onClick={() => void verify()}>Verify integrity</Button>
      </div>
      <ErrorText message={error} />
      {check && (
        <p role="status" className={`text-sm ${check.ok ? "text-emerald-400" : "text-rose-400"}`}>
          {check.ok
            ? `The log is intact: ${check.checked} entries checked. Latest fingerprint ${check.head_hash.slice(0, 16)}…`
            : `The log was changed: entry ${check.first_bad_seq} does not match its fingerprint.`}
        </p>
      )}
      {events.length === 0 ? (
        <p className="text-sm text-slate-400">No entries found.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="text-slate-400">
              <tr>
                <th className="pr-4">When</th>
                <th className="pr-4">Who</th>
                <th className="pr-4">Action</th>
                <th className="pr-4">Result</th>
                <th>From</th>
              </tr>
            </thead>
            <tbody>
              {events.map((e) => (
                <tr key={e.seq} className="border-t border-slate-800">
                  <td className="py-1 pr-4 whitespace-nowrap">{new Date(e.at).toLocaleString()}</td>
                  <td className="pr-4">{e.actor_email ?? "unknown"}</td>
                  <td className="pr-4 font-mono text-xs">{e.action}</td>
                  <td className={`pr-4 ${e.status && e.status >= 400 ? "text-amber-400" : ""}`}>{e.status ?? ""}</td>
                  <td className="text-xs text-slate-400">{e.ip ?? ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {next && <Button onClick={() => void load(next)}>Load older entries</Button>}
    </div>
  );
}
