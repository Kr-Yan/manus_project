import type {
  CatalogPlugin,
  HealthInfo,
  Plugin,
  ProbeOutcome,
  Session,
  SessionDetail,
} from "./types";

async function apiFetch<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
    ...init,
  });
  const text = await res.text();
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text };
  }
  if (!res.ok) {
    const detail =
      data && typeof data === "object" && "detail" in data
        ? String((data as { detail: unknown }).detail)
        : `HTTP ${res.status}`;
    throw new Error(detail);
  }
  return data as T;
}

export const api = {
  health: () => apiFetch<HealthInfo>("/api/health"),

  listSessions: () => apiFetch<Session[]>("/api/sessions"),
  createSession: (payload: {
    title: string;
    prompt: string;
    planner_mode: "live" | "scripted";
    model_id?: string;
    auto_start?: boolean;
    single_step?: boolean;
  }) =>
    apiFetch<Session>("/api/sessions", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getSession: (id: string) => apiFetch<SessionDetail>(`/api/sessions/${id}`),
  runSession: (
    id: string,
    opts: { single_step?: boolean; max_steps?: number; background?: boolean } = {}
  ) =>
    apiFetch<{ accepted: boolean; session: Session }>(`/api/sessions/${id}/run`, {
      method: "POST",
      body: JSON.stringify({
        single_step: Boolean(opts.single_step),
        max_steps: opts.max_steps ?? 10,
        background: Boolean(opts.background),
      }),
    }),
  pauseSession: (id: string) =>
    apiFetch<{ session: Session }>(`/api/sessions/${id}/pause`, { method: "POST" }),
  sendMessage: (
    id: string,
    payload: { prompt: string; auto_run?: boolean; single_step?: boolean }
  ) =>
    apiFetch<{ session: Session }>(`/api/sessions/${id}/messages`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  resolveApproval: (
    sessionId: string,
    approvalId: string,
    payload: { approve: boolean; note?: string; auto_continue?: boolean; single_step?: boolean }
  ) =>
    apiFetch<{ session: Session }>(`/api/sessions/${sessionId}/approvals/${approvalId}`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  listCatalog: () => apiFetch<CatalogPlugin[]>("/api/plugins/catalog"),
  listPlugins: () => apiFetch<Plugin[]>("/api/plugins"),
  installPlugin: (source: string, enabled = true) =>
    apiFetch<Plugin>("/api/plugins/install", {
      method: "POST",
      body: JSON.stringify({ source, enabled }),
    }),
  togglePlugin: (id: string, enabled: boolean) =>
    apiFetch<Plugin>(`/api/plugins/${id}/toggle`, {
      method: "PATCH",
      body: JSON.stringify({ enabled }),
    }),
  updatePluginConfig: (id: string, config: Record<string, unknown>) =>
    apiFetch<Plugin>(`/api/plugins/${id}/config`, {
      method: "PUT",
      body: JSON.stringify({ config }),
    }),
  restartPlugin: (id: string) =>
    apiFetch<Plugin>(`/api/plugins/${id}/restart`, { method: "POST" }),
  uninstallPlugin: (id: string) =>
    apiFetch<{ uninstalled: boolean; plugin_id: string }>(`/api/plugins/${id}`, {
      method: "DELETE",
    }),

  runProbe: (payload: {
    plugin_id?: string;
    tool_name: string;
    args?: Record<string, unknown>;
    session_id?: string | null;
  }) =>
    apiFetch<ProbeOutcome>("/api/probes/run", {
      method: "POST",
      body: JSON.stringify({
        plugin_id: payload.plugin_id ?? "rogue-probe",
        tool_name: payload.tool_name,
        args: payload.args ?? {},
        session_id: payload.session_id ?? null,
      }),
    }),
};
