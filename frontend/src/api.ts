export type Role = "admin" | "developer" | "viewer";

export type User = {
  id: string;
  email: string;
  full_name: string;
  role: Role;
  is_active: boolean;
  created_at: string;
  last_login_at: string | null;
};

export type Project = {
  id: string;
  name: string;
  description: string;
  owner_id: string;
  owner_name: string;
  can_modify: boolean;
  created_at: string;
  updated_at: string;
};

export type Repository = {
  id: string;
  project_id: string;
  full_name: string;
  html_url: string;
  description: string | null;
  default_branch: string;
  language: string | null;
  is_private: boolean;
  stars: number;
  open_issues: number;
  has_token: boolean;
  credentials_ok: boolean;
  last_synced_at: string | null;
  webhook_path: string;
};
export type RepositoryCreated = Repository & { webhook_secret: string };

export type Commit = {
  sha: string;
  message: string;
  author_name: string;
  author_login: string | null;
  branch: string | null;
  committed_at: string;
  url: string | null;
};

export type GitHubDeployment = {
  github_id: number;
  environment: string;
  ref: string;
  sha: string;
  state: string;
  creator: string | null;
  created_at: string;
  updated_at: string;
};

export type PipelineSettings = {
  image_repo: string;
  dockerfile: string;
  context_dir: string;
  test_command: string | null;
  auto_build_branch: string | null;
  container_port: number | null;
  host_port: number | null;
  registry_username: string | null;
  pushes_to_registry: boolean;
  has_registry_token: boolean;
  credentials_ok: boolean;
};
export type PipelineSettingsInput = Omit<
  PipelineSettings,
  "pushes_to_registry" | "has_registry_token" | "credentials_ok"
>;

export type Build = {
  id: string;
  ref: string;
  commit_sha: string | null;
  trigger: string;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  stage: string | null;
  tests_ran: boolean;
  pushed: boolean;
  image_tag: string | null;
  image_digest: string | null;
  error: string | null;
  queued_at: string;
  started_at: string | null;
  finished_at: string | null;
  log: string | null;
};

export type Deployment = {
  id: string;
  build_id: string;
  kind: "deploy" | "rollback";
  status: "queued" | "running" | "succeeded" | "failed";
  is_current: boolean;
  image: string | null;
  commit_sha: string | null;
  ref: string;
  error: string | null;
  queued_at: string;
  started_at: string | null;
  finished_at: string | null;
  log: string | null;
};

export type Pipeline = {
  settings: PipelineSettings | null;
  worker_online: boolean;
  current_deployment: Deployment | null;
};

export type ContainerInfo = {
  id: string;
  name: string;
  image: string;
  state: string;
  status: string;
  ports: string;
  created: string;
  managed: boolean;
  project_id: string | null;
  compose_project: string | null;
  cpu_percent: number | null;
  memory_bytes: number | null;
  memory_limit_bytes: number | null;
};
export type ContainerList = {
  available: boolean;
  age_seconds: number | null;
  containers: ContainerInfo[];
};
export type ContainerCommand = {
  id: string;
  action: "start" | "stop";
  status: "queued" | "running" | "succeeded" | "failed";
  error: string | null;
  queued_at: string;
  finished_at: string | null;
};
export type ProjectContainer = {
  available: boolean;
  container: ContainerInfo | null;
  pending: ContainerCommand | null;
  last: ContainerCommand | null;
};

export type Overview = { projects: number; users: number | null };

export type ServiceHealth = { status: "up" | "down"; latency_ms: number };
export type Readiness = {
  status: "ok" | "degraded";
  services: Record<string, ServiceHealth>;
};

const BASE = "/api/v1";
// sessionStorage: the token disappears when the tab closes. It is readable by scripts on this
// page, which is why the server sends a strict Content-Security-Policy.
const TOKEN_KEY = "atlas.token";

export const tokenStore = {
  get: () => sessionStorage.getItem(TOKEN_KEY),
  set: (token: string) => sessionStorage.setItem(TOKEN_KEY, token),
  clear: () => sessionStorage.removeItem(TOKEN_KEY),
};

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

let onUnauthorized: () => void = () => {};
export function setUnauthorizedHandler(handler: () => void) {
  onUnauthorized = handler;
}

function describe(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0] as { loc?: unknown[]; msg?: string };
    const field = first.loc?.[first.loc.length - 1];
    return field ? `${String(field)}: ${first.msg ?? "invalid"}` : (first.msg ?? "Invalid input");
  }
  return "Something went wrong";
}

async function request<T>(path: string, init: RequestInit = {}, signal?: AbortSignal): Promise<T> {
  const headers = new Headers(init.headers);
  const token = tokenStore.get();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body) headers.set("Content-Type", "application/json");

  let response: Response;
  try {
    response = await fetch(BASE + path, { ...init, headers, signal });
  } catch {
    throw new ApiError("Cannot reach the server", 0);
  }
  if (response.status === 204) return undefined as T;

  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    // A 401 on /auth/login just means wrong credentials, not an expired session.
    if (response.status === 401 && path !== "/auth/login") onUnauthorized();
    throw new ApiError(describe((body as { detail?: unknown }).detail), response.status);
  }
  return body as T;
}

const json = (method: string, body: unknown): RequestInit => ({
  method,
  body: JSON.stringify(body),
});

export const api = {
  register: (email: string, full_name: string, password: string) =>
    request<User>("/auth/register", json("POST", { email, full_name, password })),
  login: (email: string, password: string) =>
    request<{ access_token: string }>("/auth/login", json("POST", { email, password })),
  me: () => request<User>("/auth/me"),
  overview: () => request<Overview>("/overview"),
  readiness: async (signal?: AbortSignal): Promise<Readiness> => {
    const response = await fetch(`${BASE}/health/ready`, { signal });
    // 503 still carries a full report; any other failure means the API is not answering.
    if (!response.ok && response.status !== 503) throw new ApiError("API unreachable", response.status);
    return (await response.json()) as Readiness;
  },
  projects: {
    list: () => request<Project[]>("/projects"),
    create: (name: string, description: string) =>
      request<Project>("/projects", json("POST", { name, description })),
    update: (id: string, name: string, description: string) =>
      request<Project>(`/projects/${id}`, json("PATCH", { name, description })),
    remove: (id: string) => request<void>(`/projects/${id}`, { method: "DELETE" }),
  },
  repository: {
    get: (projectId: string) => request<Repository>(`/projects/${projectId}/repository`),
    connect: (projectId: string, repository: string, token: string) =>
      request<RepositoryCreated>(
        `/projects/${projectId}/repository`,
        json("POST", { repository, token: token || null }),
      ),
    setToken: (projectId: string, token: string | null) =>
      request<Repository>(`/projects/${projectId}/repository/token`, json("PUT", { token })),
    rotateSecret: (projectId: string) =>
      request<{ webhook_secret: string }>(
        `/projects/${projectId}/repository/webhook-secret`,
        { method: "POST" },
      ),
    sync: (projectId: string) =>
      request<{ commits_added: number; deployments_seen: number }>(
        `/projects/${projectId}/repository/sync`,
        { method: "POST" },
      ),
    disconnect: (projectId: string) =>
      request<void>(`/projects/${projectId}/repository`, { method: "DELETE" }),
    commits: (projectId: string) => request<Commit[]>(`/projects/${projectId}/repository/commits`),
    deployments: (projectId: string) =>
      request<GitHubDeployment[]>(`/projects/${projectId}/repository/deployments`),
  },
  pipeline: {
    get: (id: string) => request<Pipeline>(`/projects/${id}/pipeline`),
    saveSettings: (id: string, settings: PipelineSettingsInput) =>
      request<PipelineSettings>(`/projects/${id}/pipeline/settings`, json("PUT", settings)),
    setRegistryToken: (id: string, token: string | null) =>
      request<PipelineSettings>(`/projects/${id}/pipeline/registry-token`, json("PUT", { token })),
    builds: (id: string) => request<Build[]>(`/projects/${id}/pipeline/builds`),
    build: (id: string, buildId: string) =>
      request<Build>(`/projects/${id}/pipeline/builds/${buildId}`),
    startBuild: (id: string, ref: string) =>
      request<Build>(`/projects/${id}/pipeline/builds`, json("POST", ref ? { ref } : {})),
    cancelBuild: (id: string, buildId: string) =>
      request<Build>(`/projects/${id}/pipeline/builds/${buildId}/cancel`, { method: "POST" }),
    deployments: (id: string) => request<Deployment[]>(`/projects/${id}/pipeline/deployments`),
    deployment: (id: string, deploymentId: string) =>
      request<Deployment>(`/projects/${id}/pipeline/deployments/${deploymentId}`),
    deploy: (id: string, buildId: string) =>
      request<Deployment>(`/projects/${id}/pipeline/deployments`, json("POST", { build_id: buildId })),
    rollback: (id: string, deploymentId: string) =>
      request<Deployment>(`/projects/${id}/pipeline/deployments/${deploymentId}/rollback`, {
        method: "POST",
      }),
  },
  containers: {
    list: () => request<ContainerList>("/containers"),
    forProject: (id: string) => request<ProjectContainer>(`/projects/${id}/container`),
    control: (id: string, action: "start" | "stop") =>
      request<ContainerCommand>(`/projects/${id}/container/${action}`, { method: "POST" }),
  },
  project: (id: string) => request<Project>(`/projects/${id}`),
  users: {
    list: () => request<User[]>("/users"),
    create: (email: string, full_name: string, password: string, role: Role) =>
      request<User>("/users", json("POST", { email, full_name, password, role })),
    update: (id: string, change: { role?: Role; is_active?: boolean }) =>
      request<User>(`/users/${id}`, json("PATCH", change)),
  },
};
