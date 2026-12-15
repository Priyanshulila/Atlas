import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import App from "./App";

type Route = (url: string, init?: RequestInit) => { status?: number; body: unknown } | undefined;

function stubApi(route: Route) {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const hit = route(url, init) ?? { status: 404, body: { detail: "not found" } };
    return new Response(hit.status === 204 ? null : JSON.stringify(hit.body), {
      status: hit.status ?? 200,
    });
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

const user = (role: string) => ({
  id: "u1",
  email: "me@example.com",
  full_name: "Mia Admin",
  role,
  is_active: true,
  created_at: "2026-01-01T00:00:00Z",
  last_login_at: null,
});

const health = { status: "ok", services: { postgres: { status: "up", latency_ms: 1 } } };

beforeEach(() => {
  sessionStorage.clear();
  window.location.hash = "";
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

test("signed-out visitors see the sign-in form, not the dashboard", () => {
  stubApi(() => undefined);
  render(<App />);
  expect(screen.getByRole("button", { name: "Sign in" })).toBeDefined();
  expect(screen.queryByRole("navigation")).toBeNull();
});

test("a wrong password shows the server's message and stays signed out", async () => {
  stubApi((url) =>
    url.endsWith("/auth/login")
      ? { status: 401, body: { detail: "Incorrect email or password" } }
      : undefined,
  );
  render(<App />);
  fireEvent.change(screen.getByLabelText("Email"), { target: { value: "a@example.com" } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: "nope" } });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect((await screen.findByRole("alert")).textContent).toBe("Incorrect email or password");
  expect(sessionStorage.getItem("atlas.token")).toBeNull();
});

function signedInAs(role: string) {
  sessionStorage.setItem("atlas.token", "token");
  return stubApi((url) => {
    if (url.endsWith("/auth/me")) return { body: user(role) };
    if (url.endsWith("/overview")) return { body: { projects: 2, users: role === "admin" ? 3 : null } };
    if (url.endsWith("/health/ready")) return { body: health };
    if (url.endsWith("/projects"))
      return {
        body: [
          {
            id: "p1",
            name: "Payments",
            description: "",
            owner_id: "u1",
            owner_name: "Mia Admin",
            can_modify: role !== "viewer",
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
          },
        ],
      };
    return undefined;
  });
}

test("admins see the Users section", async () => {
  signedInAs("admin");
  render(<App />);
  expect(await screen.findByRole("link", { name: "Users" })).toBeDefined();
  expect(await screen.findByText("All services are operational.")).toBeDefined();
});

test("viewers do not see Users, and projects are read-only", async () => {
  signedInAs("viewer");
  window.location.hash = "#/projects";
  render(<App />);
  expect(await screen.findByText("Payments")).toBeDefined();
  expect(screen.queryByRole("link", { name: "Users" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Create project" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Delete" })).toBeNull();
});

test("a viewer who opens the admin URL directly gets the overview instead", async () => {
  signedInAs("viewer");
  window.location.hash = "#/users";
  render(<App />);
  expect(await screen.findByRole("heading", { name: "Overview" })).toBeDefined();
});

function repoApi(role: string, repo: object | null) {
  sessionStorage.setItem("atlas.token", "token");
  return stubApi((url, init) => {
    if (url.endsWith("/auth/me")) return { body: user(role) };
    if (url.endsWith("/projects/p1"))
      return {
        body: {
          id: "p1",
          name: "Payments",
          description: "",
          owner_id: "u1",
          owner_name: "Mia Admin",
          can_modify: role !== "viewer",
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:00:00Z",
        },
      };
    if (url.endsWith("/repository") && init?.method === "POST")
      return { status: 201, body: { ...(repo as object), webhook_secret: "s3cret-shown-once" } };
    if (url.endsWith("/repository"))
      return repo ? { body: repo } : { status: 404, body: { detail: "none" } };
    if (url.endsWith("/commits"))
      return {
        body: [
          {
            sha: "abcdef1234567890",
            message: "Fix login bug\n\nlonger text",
            author_name: "Ada",
            author_login: "ada",
            branch: "main",
            committed_at: "2026-12-01T10:00:00Z",
            url: null,
          },
        ],
      };
    if (url.endsWith("/deployments"))
      return {
        body: [
          {
            github_id: 1,
            environment: "production",
            ref: "main",
            sha: "abcdef1234567890",
            state: "success",
            creator: "ada",
            created_at: "2026-12-01T10:00:00Z",
            updated_at: "2026-12-01T10:05:00Z",
          },
        ],
      };
    return undefined;
  });
}

const connectedRepo = {
  id: "r1",
  project_id: "p1",
  full_name: "octo/app",
  html_url: "https://github.com/octo/app",
  description: "A demo",
  default_branch: "main",
  language: "Python",
  is_private: true,
  stars: 3,
  open_issues: 1,
  has_token: true,
  credentials_ok: true,
  last_synced_at: null,
  webhook_path: "/api/v1/webhooks/github/r1",
};

test("a connected repository shows its commits and deployments", async () => {
  repoApi("admin", connectedRepo);
  window.location.hash = "#/projects/p1";
  render(<App />);
  expect(await screen.findByText("octo/app")).toBeDefined();
  expect(await screen.findByText("Fix login bug")).toBeDefined();
  expect(screen.getByText("success")).toBeDefined();
  expect(screen.getByRole("button", { name: "Sync now" })).toBeDefined();
  expect(document.body.textContent).not.toContain("longer text");
});

test("connecting shows the webhook secret once", async () => {
  const fetchMock = repoApi("admin", null);
  window.location.hash = "#/projects/p1";
  render(<App />);
  fireEvent.change(await screen.findByLabelText(/Repository \(owner/), {
    target: { value: "octo/app" },
  });
  // After connecting, the repository exists on the next load.
  fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
    const ok = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
    if (url.endsWith("/auth/me")) return ok(user("admin"));
    if (url.endsWith("/projects/p1"))
      return ok({ id: "p1", name: "Payments", description: "", owner_id: "u1", owner_name: "x", can_modify: true, created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z" });
    if (url.endsWith("/repository") && init?.method === "POST")
      return ok({ ...connectedRepo, webhook_secret: "s3cret-shown-once" }, 201);
    if (url.endsWith("/repository")) return ok(connectedRepo);
    return ok([]);
  });
  fireEvent.click(screen.getByRole("button", { name: "Connect" }));
  expect(await screen.findByText("s3cret-shown-once")).toBeDefined();
  expect(screen.getByText(/will not be shown again/)).toBeDefined();
});

test("viewers see the repository but no controls or webhook details", async () => {
  repoApi("viewer", connectedRepo);
  window.location.hash = "#/projects/p1";
  render(<App />);
  expect(await screen.findByText("octo/app")).toBeDefined();
  expect(screen.queryByRole("button", { name: "Sync now" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Disconnect" })).toBeNull();
  expect(screen.queryByText("Webhook")).toBeNull();
});

test("viewers see a plain message when nothing is connected", async () => {
  repoApi("viewer", null);
  window.location.hash = "#/projects/p1";
  render(<App />);
  expect(await screen.findByText("No repository is connected to this project.")).toBeDefined();
  expect(screen.queryByRole("button", { name: "Connect" })).toBeNull();
});

test("a warning appears when stored secrets cannot be decrypted", async () => {
  repoApi("admin", { ...connectedRepo, credentials_ok: false });
  window.location.hash = "#/projects/p1";
  render(<App />);
  expect((await screen.findByText(/Stored secrets cannot be read/)).textContent).toContain("encryption key");
});

test("an expired session returns to the sign-in form", async () => {
  sessionStorage.setItem("atlas.token", "stale");
  stubApi(() => ({ status: 401, body: { detail: "Not authenticated" } }));
  render(<App />);
  await waitFor(() => expect(screen.getByRole("button", { name: "Sign in" })).toBeDefined());
  expect(sessionStorage.getItem("atlas.token")).toBeNull();
});
