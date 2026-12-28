export type ActionName =
  | 'read_page'
  | 'find_text'
  | 'scroll'
  | 'click'
  | 'fill'
  | 'select_option'
  | 'press_key'
  | 'tab_list'
  | 'tab_switch'
  | 'tab_open'
  | 'tab_close'
  | 'finish';

export type RiskLevel = 'safe' | 'medium' | 'high';

export type ErrorCode =
  | 'INVALID_INPUT'
  | 'INVALID_URL'
  | 'RESTRICTED_PAGE'
  | 'SENSITIVE_FIELD_BLOCKED'
  | 'MALFORMED_LLM_OUTPUT'
  | 'ELEMENT_NOT_FOUND'
  | 'TARGET_CHANGED'
  | 'ACTION_FAILED'
  | 'LLM_NOT_CONFIGURED'
  | 'LLM_AUTH_ERROR'
  | 'LLM_TIMEOUT'
  | 'LLM_API_ERROR'
  | 'TAB_CLOSED'
  | 'PAYLOAD_TOO_LARGE'
  | 'RUN_BUSY'
  | 'INVALID_APPROVAL'
  | 'UNAUTHORIZED_SENDER'
  | 'STOPPED_BY_USER'
  | 'MAX_STEPS_EXCEEDED';

export interface AgentError {
  code: ErrorCode;
  message: string;
}

export type ReasoningEffort = 'none' | 'low' | 'medium' | 'high';

export interface AgentSettings {
  baseUrl: string;
  apiKey: string;
  model: string;
  reasoningEffort: ReasoningEffort;
  storageMode: 'session' | 'local';
  maxSteps: number;
  blockedDomains: string[];
  confirmMedium: boolean;
}

export interface RedactedSettings {
  baseUrl: string;
  hasApiKey: boolean;
  apiKeyPreview: string;
  model: string;
  reasoningEffort: ReasoningEffort;
  storageMode: 'session' | 'local';
  maxSteps: number;
  blockedDomains: string[];
  confirmMedium: boolean;
}

export interface SnapshotOption {
  value: string;
  text: string;
}

export interface SnapshotElement {
  id: string;
  tag: string;
  role?: string;
  type?: string;
  text: string;
  placeholder?: string;
  ariaLabel?: string;
  name?: string;
  value?: string;
  href?: string;
  formAction?: string;
  disabled?: boolean;
  checked?: boolean;
  selectedText?: string;
  options?: SnapshotOption[];
  inViewport: boolean;
  sensitive: boolean;
  isSubmitLike: boolean;
  inForm: boolean;
}

export interface PageSnapshot {
  url: string;
  title: string;
  hostname: string;
  documentId: string;
  scrollY: number;
  scrollHeight: number;
  viewportHeight: number;
  textSummary: string;
  elements: SnapshotElement[];
  totalInteractiveFound: number;
  redactedCount: number;
  capturedAt: number;
}

export interface TabInfoSummary {
  id: number;
  title: string;
  url: string;
  active: boolean;
  restricted: boolean;
}

export type AgentAction =
  | { type: 'read_page' }
  | { type: 'find_text'; query: string }
  | { type: 'scroll'; direction: 'up' | 'down' | 'top' | 'bottom'; amount?: number }
  | { type: 'click'; targetId: string }
  | { type: 'fill'; targetId: string; value: string }
  | { type: 'select_option'; targetId: string; value: string }
  | { type: 'press_key'; key: string; targetId?: string }
  | { type: 'tab_list' }
  | { type: 'tab_switch'; tabId: number }
  | { type: 'tab_open'; url: string }
  | { type: 'tab_close'; tabId: number }
  | { type: 'finish'; summary: string };

export interface PlannerResponse {
  thought: string;
  plan?: string[];
  action: AgentAction;
}

export interface PlanStep {
  index: number;
  description: string;
  status: 'pending' | 'running' | 'awaiting_approval' | 'done' | 'failed' | 'rejected';
}

export interface ExecutedStep {
  stepId: string;
  stepNumber: number;
  action: AgentAction;
  thought?: string;
  risk: RiskLevel;
  riskReason?: string;
  status: 'running' | 'awaiting_approval' | 'done' | 'failed' | 'rejected';
  targetSummary?: string;
  resultSummary?: string;
  errorCode?: ErrorCode;
  startedAt: number;
  finishedAt?: number;
  tabId?: number;
  url?: string;
}

export interface PendingApproval {
  token: string;
  runId: string;
  stepId: string;
  stepNumber: number;
  action: AgentAction;
  riskReason: string;
  targetSummary: string;
  targetUrl: string;
  targetHost: string;
  boundTabId: number | null;
  targetFingerprint?: TargetFingerprint;
  createdAt: number;
}

export interface TargetFingerprint {
  documentId: string;
  url: string;
  targetId: string;
  tag: string;
  type: string;
  text: string;
  ariaLabel: string;
  href: string;
  name: string;
  formAction: string;
}

export type RunStatus =
  | 'idle'
  | 'planning'
  | 'running'
  | 'awaiting_approval'
  | 'completed'
  | 'failed'
  | 'stopped';

export interface ActiveTabContext {
  tabId: number | null;
  title: string;
  url: string;
  hostname: string;
  allowed: boolean;
  reason?: string;
}

export interface RunState {
  runId: string | null;
  status: RunStatus;
  prompt: string;
  boundTabId: number | null;
  activeTab: ActiveTabContext;
  plan: PlanStep[];
  steps: ExecutedStep[];
  pendingApproval: PendingApproval | null;
  finalAnswer: string;
  error: AgentError | null;
  startedAt: number | null;
  finishedAt: number | null;
  maxSteps: number;
}

export interface ContentActionResult {
  ok: boolean;
  summary: string;
  errorCode?: ErrorCode;
  navigated?: boolean;
  elementSummary?: string;
  snapshot?: PageSnapshot;
}

export type PanelToBackgroundMessage =
  | { type: 'GET_STATE'; preferredTabId?: number }
  | { type: 'START_RUN'; prompt: string; preferredTabId?: number }
  | { type: 'STOP_RUN' }
  | { type: 'RESOLVE_APPROVAL'; runId: string; stepId: string; token: string; approved: boolean }
  | { type: 'RETRY_RUN'; preferredTabId?: number }
  | { type: 'RESET_RUN' }
  | { type: 'GET_SETTINGS' }
  | { type: 'SAVE_SETTINGS'; settings: Partial<AgentSettings> }
  | { type: 'TEST_CONNECTION'; baseUrl?: string; apiKey?: string; model?: string }
  | { type: 'CLEAR_API_KEY' };

export type BackgroundToContentMessage =
  | { type: 'PING' }
  | { type: 'CAPTURE_SNAPSHOT' }
  | { type: 'HIGHLIGHT_ELEMENT'; targetId: string; stepNumber: number; label: string }
  | { type: 'CLEAR_HIGHLIGHT' }
  | {
      type: 'EXECUTE_ACTION';
      action: AgentAction;
      stepNumber: number;
      approved?: boolean;
      expectedFingerprint?: TargetFingerprint;
    };
