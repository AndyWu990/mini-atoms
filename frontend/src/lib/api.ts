export interface Run {
  id: string;
  project_id: string;
  kind: "create" | "iterate" | "fix";
  status: "queued" | "running" | "succeeded" | "failed";
  error: string | null;
  tokens_in: number;
  tokens_out: number;
  created_at: string;
  finished_at: string | null;
}

export interface ProjectSummary {
  id: string;
  title: string;
  published_slug: string | null;
  published_version_id: string | null;
  current_version_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface Message {
  id: number;
  run_id: string | null;
  role: "user" | "assistant" | "system";
  content: string;
  created_at: string;
}

export interface VersionSummary {
  id: string;
  run_id: string | null;
  number: number;
  summary: string;
  created_at: string;
}

export interface Version extends VersionSummary {
  files: Record<string, string>;
}

export interface ProjectDetail {
  project: ProjectSummary;
  messages: Message[];
  versions: VersionSummary[];
  current_version: Version | null;
  runs: Run[];
  active_run: Run | null;
}

export interface FixResult {
  triggered: boolean;
  reason: string | null;
  run: Run | null;
}

export interface PublishResult {
  slug: string;
  version_id: string;
  version_number: number;
}

export interface PublicApp {
  slug: string;
  title: string;
  version_number: number;
  summary: string;
  files: Record<string, string>;
  published_at: string;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: { "content-type": "application/json", ...init?.headers },
  });
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const body = await res.json();
      msg = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail ?? body);
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(res.status, msg);
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

const post = <T>(path: string, body?: unknown) =>
  request<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });

export const api = {
  listProjects: () => request<ProjectSummary[]>("/api/projects"),
  getProject: (id: string) => request<ProjectDetail>(`/api/projects/${id}`),
  createProject: (prompt: string) =>
    post<{ project: ProjectSummary; run: Run }>("/api/projects", { prompt }),
  sendMessage: (id: string, content: string) =>
    post<{ run: Run }>(`/api/projects/${id}/messages`, { content }),
  getVersion: (projectId: string, versionId: string) =>
    request<Version>(`/api/projects/${projectId}/versions/${versionId}`),
  restoreVersion: (projectId: string, versionId: string) =>
    post<VersionSummary>(`/api/projects/${projectId}/versions/${versionId}/restore`),
  retryRun: (runId: string) => post<Run>(`/api/runs/${runId}/retry`),
  publish: (id: string) => post<PublishResult>(`/api/projects/${id}/publish`),
  unpublish: (id: string) => request<void>(`/api/projects/${id}/publish`, { method: "DELETE" }),
  getPublic: (slug: string) => request<PublicApp>(`/api/p/${encodeURIComponent(slug)}`),
  exportUrl: (id: string) => `/api/projects/${id}/export`,
  reportRuntimeErrors: (runId: string, errors: RuntimeErrorItem[]) =>
    post<FixResult>(`/api/runs/${runId}/runtime-errors`, { errors }),
};

export interface RuntimeErrorItem {
  message: string;
  file?: string;
  line?: number;
  column?: number;
}
