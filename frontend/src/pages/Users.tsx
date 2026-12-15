import { useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";

import { api, type Role, type User } from "../api";
import { useAuth } from "../auth";
import { Button, Card, ErrorText, Field, errorMessage, inputClass } from "../ui";

const ROLES: Role[] = ["admin", "developer", "viewer"];

function CreateUser({ onCreated }: { onCreated: () => Promise<void> }) {
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState<Role>("viewer");
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    try {
      await api.users.create(email, name, password, role);
      setEmail("");
      setName("");
      setPassword("");
      await onCreated();
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  return (
    <Card>
      <h2 className="mb-3 text-sm font-medium text-slate-300">Add a user</h2>
      <form onSubmit={submit} className="grid gap-3 sm:grid-cols-2">
        <Field label="Full name" value={name} onChange={(e) => setName(e.target.value)} required />
        <Field
          label="Email"
          type="email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          required
        />
        <Field
          label="Temporary password (12+ characters)"
          type="password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          autoComplete="new-password"
          required
          minLength={12}
        />
        <label className="block text-sm">
          <span className="mb-1 block text-slate-400">Role</span>
          <select
            className={inputClass}
            value={role}
            onChange={(e) => setRole(e.target.value as Role)}
          >
            {ROLES.map((r) => (
              <option key={r}>{r}</option>
            ))}
          </select>
        </label>
        <div className="sm:col-span-2">
          <ErrorText message={error} />
          <Button type="submit" variant="primary" className="mt-2">
            Add user
          </Button>
        </div>
      </form>
    </Card>
  );
}

export default function UsersPage() {
  const { user: me } = useAuth();
  const [users, setUsers] = useState<User[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setUsers(await api.users.list());
    } catch (e) {
      setError(errorMessage(e));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function change(target: User, change: { role?: Role; is_active?: boolean }) {
    setError(null);
    try {
      await api.users.update(target.id, change);
    } catch (e) {
      setError(errorMessage(e));
    }
    await load();
  }

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Users</h1>
        <p className="text-sm text-slate-400">
          Admins manage everything. Developers create and edit their own projects. Viewers have
          read-only access.
        </p>
      </header>
      <CreateUser onCreated={load} />
      <ErrorText message={error} />
      <div className="overflow-x-auto rounded-lg border border-slate-800">
        <table className="w-full text-left text-sm">
          <thead className="bg-slate-900 text-slate-400">
            <tr>
              <th className="px-4 py-2 font-normal">Name</th>
              <th className="px-4 py-2 font-normal">Role</th>
              <th className="px-4 py-2 font-normal">Last sign-in</th>
              <th className="px-4 py-2 font-normal">Status</th>
            </tr>
          </thead>
          <tbody>
            {users?.map((u) => (
              <tr key={u.id} className="border-t border-slate-800">
                <td className="px-4 py-2">
                  {u.full_name}
                  {u.id === me?.id && <span className="text-slate-500"> (you)</span>}
                  <div className="text-xs text-slate-500">{u.email}</div>
                </td>
                <td className="px-4 py-2">
                  <select
                    aria-label={`Role for ${u.email}`}
                    className={`${inputClass} w-auto`}
                    value={u.role}
                    onChange={(e) => void change(u, { role: e.target.value as Role })}
                  >
                    {ROLES.map((r) => (
                      <option key={r}>{r}</option>
                    ))}
                  </select>
                </td>
                <td className="px-4 py-2 text-slate-400">
                  {u.last_login_at ? new Date(u.last_login_at).toLocaleString() : "Never"}
                </td>
                <td className="px-4 py-2">
                  <Button
                    onClick={() => void change(u, { is_active: !u.is_active })}
                    aria-label={`${u.is_active ? "Deactivate" : "Activate"} ${u.email}`}
                  >
                    {u.is_active ? "Active" : "Inactive"}
                  </Button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
