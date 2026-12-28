export interface HealthInfo {
  status: string;
  host_pid: number;
  workspace_dir: string;
  live_llm_configured: boolean;
  default_live_model: string;
  global_plugin_revision: number;
  installed_plugins: number;
  sandbox_isolation?: SandboxIsolationInfo;
}

export interface SandboxIsolationInfo {
  platform?: string;
  mode?: string;
  landlock?: boolean;
  landlock_abi?: number;
  landlock_net?: boolean;
  landlock_scope_signal?: boolean;
  landlock_scope_abstract_unix?: boolean;
  netns?: boolean;
  no_new_privs?: boolean;
  audit_hook?: boolean;
  rlimit?: boolean;
}

export type SessionStatus =
  | "IDLE"
  | "RUNNING"
  | "AWAITING_APPROVAL"
  | "PAUSED"
  | "COMPLETED"
  | "FAILED";

export interface ToolCallItem {
  id: string;
  name: string;
  arguments: Record<string, unknown>;
  already_approved?: boolean;
  approval_id?: string;
}

export interface RedactionItem {
  type: string;
  count: number;
}

export interface MessageItem {
  role: "system" | "user" | "assistant" | "tool";
  content: string;
  kind?: string;
  plugin_revision?: number;
  tool_calls?: ToolCallItem[];
  tool_call_id?: string;
  tool_name?: string;
  plugin_id?: string | null;
  is_error?: boolean;
  redactions?: RedactionItem[];
  step_index?: number;
  ts?: string;
}

export interface Session {
  id: string;
  title: string;
  planner_mode: "live" | "scripted";
  model_id: string | null;
  status: SessionStatus;
  current_step: number;
  tool_calls_used: number;
  messages: MessageItem[];
  pending_queue: ToolCallItem[];
  active_plugin_revision: number;
  error_message: string | null;
  created_at: string;
  updated_at: string;
}

export interface Approval {
  id: string;
  session_id: string;
  step_index: number;
  plugin_id: string;
  tool_call_id: string;
  tool_name: string;
  tool_args: Record<string, unknown>;
  reason: string;
  risk_level: "low" | "medium" | "high";
  decision: "PENDING" | "APPROVED" | "REJECTED";
  decision_note: string | null;
  policy_changed_hint?: string | null;
  created_at: string;
  resolved_at: string | null;
}

export interface PluginSnapshotEntry {
  id: string;
  version: string;
  kind: string;
  enabled: boolean;
  config_revision: number;
  config: Record<string, unknown>;
}

export interface Checkpoint {
  id: number;
  session_id: string;
  step_index: number;
  phase: string;
  status: SessionStatus;
  message_count: number;
  pending_count: number;
  plugin_snapshot: PluginSnapshotEntry[];
  plugin_diffs: string[];
  created_at: string;
}

export interface LoomEvent {
  id: number;
  session_id: string | null;
  step_index: number | null;
  event_type: string;
  severity: "info" | "warn" | "security" | "error";
  payload: Record<string, unknown>;
  created_at: string;
}

export interface SessionDetail {
  session: Session;
  approvals: Approval[];
  checkpoints: Checkpoint[];
  events: LoomEvent[];
}

export interface ConfigFieldSchema {
  type: "boolean" | "integer" | "string" | "string_list";
  default: unknown;
  min?: number;
  max?: number;
  label?: string;
  description?: string;
}

export interface PluginManifest {
  id: string;
  name: string;
  version: string;
  kind: "capability" | "interceptor" | "probe";
  description?: string;
  entrypoint: string;
  fail_mode?: string;
  timeout_sec?: number;
  permissions?: {
    fs_read?: string[];
    fs_write?: string[];
    allow_network?: boolean;
    allow_subprocess?: boolean;
  };
  config_schema?: Record<string, ConfigFieldSchema>;
  tools?: Array<{ name: string; description?: string }>;
  hooks?: string[];
}

export interface Plugin {
  id: string;
  name: string;
  version: string;
  kind: "capability" | "interceptor" | "probe";
  install_path: string;
  manifest: PluginManifest;
  enabled: boolean;
  config: Record<string, unknown>;
  config_revision: number;
  runtime_status: string;
  last_error: string | null;
  pid: number | null;
  alive: boolean;
  isolation?: SandboxIsolationInfo;
  installed_at: string;
  updated_at: string;
}

export interface CatalogPlugin {
  id: string;
  name: string;
  version: string;
  kind: "capability" | "interceptor" | "probe";
  description: string;
  source_path: string;
  permissions: Record<string, unknown>;
  tools: string[];
  hooks: string[];
  installed: boolean;
}

export interface ProbeOutcome {
  ok: boolean;
  plugin_id: string;
  tool_name: string;
  result?: Record<string, unknown>;
  error_code?: string;
  message?: string;
  host_survived: boolean;
  session_preserved: boolean;
}
