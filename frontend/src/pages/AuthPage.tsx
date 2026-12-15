import { useState } from "react";
import type { FormEvent } from "react";

import { useAuth } from "../auth";
import { Button, Card, ErrorText, Field, errorMessage } from "../ui";

export default function AuthPage() {
  const { login, register } = useAuth();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (mode === "login") await login(email, password);
      else await register(email, fullName, password);
    } catch (e) {
      setError(errorMessage(e));
      setBusy(false);
    }
  }

  const registering = mode === "register";
  return (
    <main className="mx-auto flex min-h-screen max-w-sm flex-col justify-center px-6">
      <h1 className="text-2xl font-semibold tracking-tight">ATLAS</h1>
      <p className="mb-6 text-sm text-slate-400">
        {registering ? "Create an account" : "Sign in to continue"}
      </p>
      <Card>
        <form onSubmit={submit} className="space-y-4">
          {registering && (
            <Field
              label="Full name"
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
              autoComplete="name"
              required
              maxLength={100}
            />
          )}
          <Field
            label="Email"
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            autoComplete="email"
            required
          />
          <Field
            label={registering ? "Password (at least 12 characters)" : "Password"}
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete={registering ? "new-password" : "current-password"}
            required
            minLength={registering ? 12 : 1}
            maxLength={128}
          />
          <ErrorText message={error} />
          <Button type="submit" variant="primary" disabled={busy} className="w-full">
            {registering ? "Create account" : "Sign in"}
          </Button>
        </form>
      </Card>
      <button
        type="button"
        className="mt-4 text-left text-sm text-sky-400 hover:underline"
        onClick={() => {
          setMode(registering ? "login" : "register");
          setError(null);
        }}
      >
        {registering ? "Already have an account? Sign in" : "No account yet? Register"}
      </button>
    </main>
  );
}
