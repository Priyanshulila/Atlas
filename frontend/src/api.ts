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

export type IacTarget = {
  id: string;
  name: string;
  tool: "terraform" | "ansible" | "kubernetes";
  directory: string;
  playbook: string | null;
  inventory: string | null;
  environment: string;
  has_state: boolean;
  busy: boolean;
};
export type IacTargetInput = {
  name: string;
  tool: "terraform" | "ansible" | "kubernetes";
  directory: string;
  playbook: string | null;
  inventory: string | null;
  environment: string;
};
export type CloudInfo = {
  available: boolean;
  emulators: {
    cloud: string;
    name: string;
    software: string;
    terraform: boolean;
    note: string;
    running: boolean;
    state: string | null;
  }[];
  environments: { key: string; label: string; tool: string }[];
};
export type Monitoring = {
  components: { name: string; up: boolean }[];
  running: boolean;
  grafana_port: number;
  alerts: { name: string; severity: string | null; state: string; summary: string | null; active_since: string | null }[];
};
export type MonitoringLogs = { services: string[]; lines: { time: string; line: string }[] };
export type Cluster = {
  running: boolean;
  taken_at: string | null;
  nodes: { name: string; ready: boolean; version: string | null }[];
  deployments: { namespace: string; name: string; ready: number; desired: number }[];
  pods: { namespace: string; name: string; phase: string; ready: boolean; restarts: number }[];
  pods_total: number;
};
export type IacRun = {
  id: string;
  target_id: string;
  action: "plan" | "apply";
  destroy: boolean;
  ref: string;
  commit_sha: string | null;
  plan_run_id: string | null;
  status: "queued" | "running" | "succeeded" | "failed";
  has_changes: boolean | null;
  summary: string | null;
  plan_digest: string | null;
  approvable: boolean;
  error: string | null;
  queued_at: string;
  started_at: string | null;
  finished_at: string | null;
  log: string | null;
};
export type Finding = {
  kind: string;
  severity: string;
  id: string | null;
  title: string | null;
  target: string | null;
  line?: number | null;
  commit?: string | null;
  package?: string | null;
  installed?: string | null;
  fixed?: string | null;
};
export type Scan = {
  id: string;
  kind: "secrets" | "dependencies" | "image";
  ref: string | null;
  commit_sha: string | null;
  status: string;
  summary: string | null;
  counts: Record<string, number> | null;
  passed: boolean | null;
  error: string | null;
  queued_at: string;
  started_at: string | null;
  finished_at: string | null;
  findings: Finding[] | null;
  log: string | null;
};
export type Scans = { worker_online: boolean; has_repository: boolean; has_image: boolean; scans: Scan[] };
export type AuditEvent = {
  seq: number;
  at: string;
  actor_email: string | null;
  action: string;
  project_id: string | null;
  status: number | null;
  ip: string | null;
  detail: Record<string, unknown>;
};
export type AuditPage = { events: AuditEvent[]; next_before: number | null };
export type AuditVerification = { ok: boolean; checked: number; first_bad_seq: number | null; head_hash: string };

export type Iac = {
  worker_online: boolean;
  has_repository: boolean;
  targets: IacTarget[];
  runs: IacRun[];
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
  monitoring: {
    get: () => request<Monitoring>("/monitoring"),
    logs: (service: string, contains: string) => {
      const query = new URLSearchParams({ limit: "200" });
      if (service) query.set("service", service);
      if (contains.trim()) query.set("contains", contains.trim());
      return request<MonitoringLogs>(`/monitoring/logs?${query}`);
    },
  },
  cloud: {
    get: () => request<CloudInfo>("/cloud"),
    cluster: () => request<Cluster>("/cloud/kubernetes"),
  },
  scans: {
    get: (id: string) => request<Scans>(`/projects/${id}/scans`),
    start: (id: string, kind: Scan["kind"]) => request<Scan>(`/projects/${id}/scans`, json("POST", { kind })),
    detail: (id: string, scanId: string) => request<Scan>(`/projects/${id}/scans/${scanId}`),
  },
  audit: {
    list: (before: number | null, contains: string, actor: string) => {
      const query = new URLSearchParams({ limit: "50" });
      if (before) query.set("before", String(before));
      if (contains.trim()) query.set("contains", contains.trim());
      if (actor.trim()) query.set("actor", actor.trim());
      return request<AuditPage>(`/audit?${query}`);
    },
    verify: () => request<AuditVerification>("/audit/verify"),
  },
  iac: {
    get: (id: string) => request<Iac>(`/projects/${id}/iac`),
    createTarget: (id: string, target: IacTargetInput) =>
      request<IacTarget>(`/projects/${id}/iac/targets`, json("POST", target)),
    deleteTarget: (id: string, targetId: string, discardState = false) =>
      request<void>(`/projects/${id}/iac/targets/${targetId}${discardState ? "?discard_state=true" : ""}`, {
        method: "DELETE",
      }),
    plan: (id: string, targetId: string, ref: string, destroy: boolean) =>
      request<IacRun>(
        `/projects/${id}/iac/targets/${targetId}/plan`,
        json("POST", { ref: ref || null, destroy }),
      ),
    apply: (id: string, targetId: string, planId: string, planDigest: string, confirmName: string | null) =>
      request<IacRun>(
        `/projects/${id}/iac/targets/${targetId}/apply`,
        json("POST", { plan_id: planId, plan_digest: planDigest, confirm_name: confirmName }),
      ),
    run: (id: string, runId: string) => request<IacRun>(`/projects/${id}/iac/runs/${runId}`),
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
