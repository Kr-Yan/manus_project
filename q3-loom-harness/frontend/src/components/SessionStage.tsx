import React, { useState } from "react";
import {
  AlertTriangle,
  Check,
  ChevronDown,
  ChevronRight,
  Cpu,
  Filter,
  Pause,
  Play,
  RefreshCw,
  Send,
  Shield,
  ShieldAlert,
  ShieldCheck,
  StepForward,
  Terminal,
  X,
} from "lucide-react";
import type { Approval, LoomEvent, MessageItem, SessionDetail } from "../types";

interface SessionStageProps {
  detail: SessionDetail | null;
  busy: boolean;
  onRun: (singleStep: boolean) => Promise<void>;
  onPause: () => Promise<void>;
  onSendMessage: (prompt: string, singleStep: boolean) => Promise<void>;
  onResolveApproval: (
    approvalId: string,
    approve: boolean,
    note: string,
    singleStep: boolean
  ) => Promise<void>;
}

function prettyJson(raw: string): string {
  try {
    return JSON.stringify(JSON.parse(raw), null, 2);
  } catch {
    return raw;
  }
}

const ApprovalCard: React.FC<{
  approval: Approval;
  busy: boolean;
  onResolve: (approve: boolean, note: string, singleStep: boolean) => Promise<void>;
}> = ({ approval, busy, onResolve }) => {
  const [note, setNote] = useState("");
  const [stepAfter, setStepAfter] = useState(false);

  return (
    <div className="rounded-lg border-2 border-amber-400 bg-amber-50/70 p-4 shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="flex h-7 w-7 items-center justify-center rounded-md bg-amber-500 text-white">
            <ShieldAlert className="h-4 w-4" />
          </span>
          <div>
            <div className="flex items-center gap-2">
              <span className="text-xs font-bold uppercase tracking-wide text-amber-900">
                Human Approval Required
              </span>
              <span className="rounded bg-amber-200 px-1.5 py-0.5 font-mono text-[10px] font-semibold uppercase text-amber-900">
                {approval.risk_level} risk
              </span>
            </div>
            <p className="text-xs text-amber-800">
              Intercepted by <code className="font-mono font-semibold">{approval.plugin_id}</code>{" "}
              at Step {approval.step_index}: {approval.reason}
            </p>
          </div>
        </div>
        <span className="rounded-md bg-white px-2 py-1 font-mono text-xs font-semibold text-[#141518] border border-amber-200">
          {approval.tool_name}
        </span>
      </div>

      {/* Confirmed Trade-off #2: Policy-changed mid-wait highlight */}
      {approval.policy_changed_hint && (
        <div className="mt-3 flex items-start gap-2 rounded-md border border-blue-300 bg-blue-50 px-3 py-2 text-xs text-blue-900">
          <RefreshCw className="mt-0.5 h-3.5 w-3.5 shrink-0 text-blue-600" />
          <div>
            <span className="font-semibold">Hot-Policy Update Detected: </span>
            {approval.policy_changed_hint}
          </div>
        </div>
      )}

      <pre className="mt-3 max-h-48 overflow-auto rounded-md border border-amber-200 bg-white p-3 font-mono text-[11px] leading-relaxed text-zinc-800">
        {JSON.stringify(
          Object.fromEntries(
            Object.entries(approval.tool_args).filter(([k]) => k !== "content")
          ),
          null,
          2
        )}
      </pre>
      {typeof approval.tool_args.content === "string" && (
        <div className="mt-2 rounded-md border border-amber-200 bg-white p-3">
          <div className="mb-1 font-mono text-[10px] font-semibold uppercase tracking-wider text-zinc-400">
            Content Preview ({approval.tool_args.content.length} chars)
          </div>
          <pre className="max-h-44 overflow-auto whitespace-pre-wrap break-words font-mono text-[11px] leading-relaxed text-zinc-800">
            {approval.tool_args.content}
          </pre>
        </div>
      )}

      <div className="mt-3 flex flex-col gap-2 sm:flex-row sm:items-center">
        <input
          value={note}
          onChange={(e) => setNote(e.target.value)}
          placeholder="Optional approval or rejection reason (injected into Agent context if rejected)..."
          className="flex-1 rounded-md border border-amber-300 bg-white px-3 py-1.5 text-xs focus:border-amber-600 focus:outline-none"
        />
        <label className="flex items-center gap-1.5 text-[11px] text-amber-900 cursor-pointer select-none whitespace-nowrap">
          <input
            type="checkbox"
            checked={stepAfter}
            onChange={(e) => setStepAfter(e.target.checked)}
            className="rounded border-amber-400"
          />
          1 step only
        </label>
        <div className="flex items-center gap-2">
          <button
            disabled={busy}
            onClick={() => onResolve(true, note, stepAfter)}
            className="inline-flex items-center gap-1.5 rounded-md bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
          >
            <Check className="h-3.5 w-3.5" />
            Approve & Continue
          </button>
          <button
            disabled={busy}
            onClick={() => onResolve(false, note, stepAfter)}
            className="inline-flex items-center gap-1.5 rounded-md border border-red-300 bg-white px-3 py-1.5 text-xs font-semibold text-red-700 hover:bg-red-50 disabled:opacity-50"
          >
            <X className="h-3.5 w-3.5" />
            Reject
          </button>
        </div>
      </div>
    </div>
  );
};

const ToolMessageCard: React.FC<{ msg: MessageItem }> = ({ msg }) => {
  const [expanded, setExpanded] = useState(false);
  const formatted = prettyJson(msg.content);
  const isLong = formatted.length > 360;
  const redactions = msg.redactions || [];

  return (
    <div
      className={`rounded-lg border p-3 text-xs ${
        msg.is_error
          ? "border-red-200 bg-red-50/60"
          : "border-[#E5E5E0] bg-white"
      }`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Terminal className={`h-3.5 w-3.5 ${msg.is_error ? "text-red-600" : "text-zinc-500"}`} />
          <span className="font-mono font-semibold text-[#141518]">{msg.tool_name}</span>
          {msg.plugin_id && (
            <span className="rounded bg-zinc-100 px-1.5 py-0.5 font-mono text-[10px] text-zinc-600">
              {msg.plugin_id}
            </span>
          )}
          {msg.is_error && (
            <span className="rounded bg-red-100 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-red-700">
              INTERCEPTED / ERROR
            </span>
          )}
          {redactions.length > 0 && (
            <span className="inline-flex items-center gap-1 rounded bg-indigo-100 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-indigo-800">
              <Shield className="h-3 w-3" />
              REDACTED: {redactions.map((r) => `${r.type}×${r.count}`).join(", ")}
            </span>
          )}
        </div>
        {isLong && (
          <button
            onClick={() => setExpanded(!expanded)}
            className="inline-flex items-center gap-0.5 text-[11px] font-medium text-blue-600 hover:underline"
          >
            {expanded ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
            {expanded ? "Collapse" : "Expand output"}
          </button>
        )}
      </div>
      <pre className="mt-2 overflow-x-auto whitespace-pre-wrap break-words rounded bg-[#F7F7F5] p-2.5 font-mono text-[11px] leading-relaxed text-zinc-700">
        {isLong && !expanded ? formatted.slice(0, 360) + "\n… (truncated)" : formatted}
      </pre>
    </div>
  );
};

const AUDIT_HIGHLIGHT_TYPES = new Set([
  "HOOK_DECISION",
  "APPROVAL_CREATED",
  "APPROVAL_RESOLVED",
  "TOOL_REDACTED",
  "PLUGIN_MUTATED",
  "SECURITY_BLOCKED",
  "PLUGIN_TIMEOUT",
  "PLUGIN_CRASHED",
  "PLUGIN_TOGGLED",
  "PLUGIN_CONFIG_UPDATED",
  "PLUGIN_INSTALLED",
  "PLUGIN_UNINSTALLED",
  "PROBE_EXECUTED",
  "RECOVERED_AFTER_RESTART",
  "PLUGIN_BACKUP_DETECTED",
  "PLUGIN_STAGING_CLEAN_FAILED",
]);

type AuditFilterKey = "all" | "security" | "hotswap" | "policy";

const AUDIT_FILTER_GROUPS: Record<Exclude<AuditFilterKey, "all">, Set<string>> = {
  security: new Set([
    "SECURITY_BLOCKED",
    "PLUGIN_TIMEOUT",
    "PLUGIN_CRASHED",
    "PROBE_EXECUTED",
    "RECOVERED_AFTER_RESTART",
    "PLUGIN_BACKUP_DETECTED",
    "PLUGIN_STAGING_CLEAN_FAILED",
  ]),
  hotswap: new Set([
    "PLUGIN_TOGGLED",
    "PLUGIN_CONFIG_UPDATED",
    "PLUGIN_INSTALLED",
    "PLUGIN_UNINSTALLED",
    "PLUGIN_MUTATED",
  ]),
  policy: new Set([
    "HOOK_DECISION",
    "APPROVAL_CREATED",
    "APPROVAL_RESOLVED",
    "TOOL_REDACTED",
  ]),
};

const AUDIT_FILTER_OPTIONS: Array<{ key: AuditFilterKey; label: string }> = [
  { key: "all", label: "All" },
  { key: "security", label: "Security & Faults" },
  { key: "hotswap", label: "Hot-Swap" },
  { key: "policy", label: "Policy & Approvals" },
];

export const SessionStage: React.FC<SessionStageProps> = ({
  detail,
  busy,
  onRun,
  onPause,
  onSendMessage,
  onResolveApproval,
}) => {
  const [followUp, setFollowUp] = useState("");
  const [stepMode, setStepMode] = useState(false);
  const [auditFilter, setAuditFilter] = useState<AuditFilterKey>("all");

  if (!detail) {
    return (
      <main className="flex h-full flex-col items-center justify-center bg-[#F6F6F3] p-8 text-center">
        <div className="max-w-md rounded-xl border border-[#E5E5E0] bg-white p-6 shadow-sm">
          <Cpu className="mx-auto h-8 w-8 text-zinc-400" />
          <h2 className="mt-3 text-sm font-semibold text-[#141518]">
            Select or Create a Multi-Step Agent Task
          </h2>
          <p className="mt-1.5 text-xs leading-relaxed text-zinc-500">
            Launch a real workspace audit in the left panel, then hot-toggle or reconfigure{" "}
            <code className="font-mono text-zinc-700">policy-guard</code> &{" "}
            <code className="font-mono text-zinc-700">workspace-ops</code> mid-flight without losing
            a single checkpoint.
          </p>
        </div>
      </main>
    );
  }

  const { session, approvals, events } = detail;
  const pendingApprovals = approvals.filter((a) => a.decision === "PENDING");
  const auditEvents: LoomEvent[] = events.filter((e) => AUDIT_HIGHLIGHT_TYPES.has(e.event_type));
  const filteredAuditEvents: LoomEvent[] =
    auditFilter === "all"
      ? auditEvents
      : auditEvents.filter((e) => AUDIT_FILTER_GROUPS[auditFilter].has(e.event_type));
  const filterCounts: Record<AuditFilterKey, number> = {
    all: auditEvents.length,
    security: auditEvents.filter((e) => AUDIT_FILTER_GROUPS.security.has(e.event_type)).length,
    hotswap: auditEvents.filter((e) => AUDIT_FILTER_GROUPS.hotswap.has(e.event_type)).length,
    policy: auditEvents.filter((e) => AUDIT_FILTER_GROUPS.policy.has(e.event_type)).length,
  };
  const latestDiffCheckpoint = [...(detail.checkpoints || [])]
    .reverse()
    .find((cp) => cp.plugin_diffs && cp.plugin_diffs.length > 0);
  const canRun =
    session.status === "IDLE" || session.status === "PAUSED" || session.status === "FAILED";

  async function handleSend(e: React.FormEvent) {
    e.preventDefault();
    if (!followUp.trim()) return;
    const text = followUp.trim();
    setFollowUp("");
    await onSendMessage(text, stepMode);
  }

  return (
    <main className="flex h-full min-w-0 flex-col bg-[#F6F6F3]">
      {/* Stage Top Control Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#E5E5E0] bg-white px-5 py-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <h1 className="truncate text-sm font-bold text-[#141518]">{session.title}</h1>
            <span
              className={`rounded-full px-2 py-0.5 font-mono text-[10px] font-semibold ${
                session.status === "RUNNING"
                  ? "bg-blue-100 text-blue-800"
                  : session.status === "AWAITING_APPROVAL"
                  ? "bg-amber-100 text-amber-900"
                  : session.status === "COMPLETED"
                  ? "bg-emerald-100 text-emerald-800"
                  : session.status === "FAILED"
                  ? "bg-red-100 text-red-800"
                  : "bg-zinc-100 text-zinc-700"
              }`}
            >
              {session.status}
            </span>
          </div>
          <div className="mt-0.5 flex flex-wrap items-center gap-2 font-mono text-[11px] text-zinc-500">
            <span>{session.id}</span>
            <span>·</span>
            <span>Step {session.current_step}</span>
            <span>·</span>
            <span>{session.tool_calls_used} tool calls</span>
            <span>·</span>
            <span>
              {session.planner_mode === "live"
                ? `Live (${session.model_id})`
                : "Deterministic Demo"}
            </span>
            {latestDiffCheckpoint && (
              <>
                <span>·</span>
                <span
                  title={latestDiffCheckpoint.plugin_diffs.join(" | ")}
                  className="inline-flex max-w-[280px] items-center gap-1 truncate rounded border border-indigo-200 bg-indigo-50 px-1.5 py-0.5 text-[10px] font-medium text-indigo-800"
                >
                  <RefreshCw className="h-2.5 w-2.5 shrink-0" />
                  <span className="truncate">
                    Hot-Swap Step {latestDiffCheckpoint.step_index}:{" "}
                    {latestDiffCheckpoint.plugin_diffs[0]}
                  </span>
                </span>
              </>
            )}
          </div>
        </div>

        <div className="flex items-center gap-2">
          {session.status === "RUNNING" ? (
            <button
              onClick={onPause}
              className="inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
            >
              <Pause className="h-3.5 w-3.5" />
              Pause at Next Step
            </button>
          ) : (
            <>
              <button
                disabled={busy || !canRun}
                onClick={() => onRun(true)}
                title="Advance exactly 1 step and pause so you can hot-swap plugins mid-task"
                className="inline-flex items-center gap-1.5 rounded-md border border-zinc-300 bg-white px-3 py-1.5 text-xs font-semibold text-[#141518] hover:bg-zinc-50 disabled:opacity-40"
              >
                <StepForward className="h-3.5 w-3.5" />
                Step (+1)
              </button>
              <button
                disabled={busy || !canRun}
                onClick={() => onRun(false)}
                className="inline-flex items-center gap-1.5 rounded-md bg-blue-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-blue-700 disabled:opacity-40"
              >
                <Play className="h-3.5 w-3.5" />
                {session.status === "PAUSED" ? "Resume Auto" : "Run Auto"}
              </button>
            </>
          )}
        </div>
      </div>

      {/* Main Scrollable Timeline */}
      <div className="flex-1 overflow-y-auto px-5 py-4 space-y-3.5">
        {/* Pending Human Approvals */}
        {pendingApprovals.map((ap) => (
          <ApprovalCard
            key={ap.id}
            approval={ap}
            busy={busy}
            onResolve={(approve, note, singleStep) =>
              onResolveApproval(ap.id, approve, note, singleStep)
            }
          />
        ))}

        {/* Messages Stream */}
        {session.messages.map((msg, idx) => {
          if (msg.role === "user") {
            return (
              <div key={idx} className="flex justify-end">
                <div className="max-w-[85%] rounded-xl rounded-tr-sm bg-[#141518] px-4 py-2.5 text-xs leading-relaxed text-white shadow-sm">
                  <div className="mb-1 font-mono text-[10px] uppercase tracking-wider text-zinc-400">
                    User Task
                  </div>
                  <div className="whitespace-pre-wrap">{msg.content}</div>
                </div>
              </div>
            );
          }

          if (msg.role === "system") {
            return (
              <div
                key={idx}
                className="flex items-start gap-2 rounded-md border border-indigo-200 bg-indigo-50/70 px-3 py-2 text-[11px] text-indigo-900"
              >
                <RefreshCw className="mt-0.5 h-3.5 w-3.5 shrink-0 text-indigo-600" />
                <div>
                  <span className="font-mono font-semibold">LLM Context Synced</span>
                  <p className="mt-0.5 font-mono text-[10.5px] leading-relaxed opacity-90">
                    {msg.content}
                  </p>
                </div>
              </div>
            );
          }

          if (msg.role === "assistant") {
            return (
              <div key={idx} className="rounded-lg border border-[#E5E5E0] bg-white p-3.5 shadow-sm">
                <div className="flex items-center justify-between text-[11px] text-zinc-500">
                  <span className="flex items-center gap-1.5 font-semibold text-[#141518]">
                    <Cpu className="h-3.5 w-3.5 text-blue-600" />
                    Agent {msg.step_index ? `· Step ${msg.step_index}` : ""}
                  </span>
                  {msg.tool_calls && msg.tool_calls.length > 0 && (
                    <span className="rounded bg-blue-50 px-1.5 py-0.5 font-mono text-[10px] font-medium text-blue-700">
                      {msg.tool_calls.length} tool call(s)
                    </span>
                  )}
                </div>
                {msg.content && (
                  <div className="mt-2 whitespace-pre-wrap text-xs leading-relaxed text-zinc-800">
                    {msg.content}
                  </div>
                )}
                {msg.tool_calls && msg.tool_calls.length > 0 && (
                  <div className="mt-2.5 space-y-1.5">
                    {msg.tool_calls.map((tc) => (
                      <div
                        key={tc.id}
                        className="rounded border border-[#EBEBE6] bg-[#FAFAF8] px-3 py-2"
                      >
                        <div className="font-mono text-[11px] font-semibold text-blue-800">
                          call → {tc.name}
                        </div>
                        <pre className="mt-1 overflow-x-auto font-mono text-[10.5px] text-zinc-600">
                          {JSON.stringify(tc.arguments, null, 2)}
                        </pre>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            );
          }

          if (msg.role === "tool") {
            return <ToolMessageCard key={idx} msg={msg} />;
          }

          return null;
        })}

        {/* Error banner if FAILED */}
        {session.error_message && (
          <div className="flex items-start gap-2 rounded-lg border border-red-300 bg-red-50 p-3 text-xs text-red-900">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-red-600" />
            <div>
              <div className="font-semibold">Planner / Session Error</div>
              <div className="mt-0.5 font-mono text-[11px]">{session.error_message}</div>
            </div>
          </div>
        )}

        {/* Security, Fault Isolation & Hot-Swap Audit Strip */}
        {auditEvents.length > 0 && (
          <div
            data-testid="audit-timeline"
            className="rounded-lg border border-[#E5E5E0] bg-white p-3.5"
          >
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
              <span className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-[#5C606B]">
                <ShieldCheck className="h-3.5 w-3.5 text-emerald-600" />
                Runtime Governance, Hot-Swap & Isolation Audit ({auditEvents.length})
              </span>
              <span className="rounded bg-emerald-50 px-1.5 py-0.5 font-mono text-[10px] font-medium text-emerald-700">
                Host Protected · State Intact
              </span>
            </div>
            {/* One-Click Event Type Filter Chips */}
            <div
              role="group"
              aria-label="Filter audit events by category"
              className="mb-2.5 flex flex-wrap items-center gap-1.5"
            >
              <Filter className="h-3 w-3 text-zinc-400 shrink-0" />
              {AUDIT_FILTER_OPTIONS.map((opt) => {
                const active = auditFilter === opt.key;
                return (
                  <button
                    key={opt.key}
                    type="button"
                    aria-pressed={active}
                    data-testid={`audit-filter-${opt.key}`}
                    onClick={() => setAuditFilter(opt.key)}
                    className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 font-mono text-[10px] font-medium transition ${
                      active
                        ? "border-[#141518] bg-[#141518] text-white"
                        : "border-zinc-200 bg-[#FAFAF8] text-zinc-600 hover:border-zinc-300 hover:bg-zinc-100"
                    }`}
                  >
                    <span>{opt.label}</span>
                    <span className={active ? "text-zinc-300" : "text-zinc-400"}>
                      ({filterCounts[opt.key]})
                    </span>
                  </button>
                );
              })}
            </div>
            <div className="max-h-56 overflow-y-auto space-y-1.5">
              {filteredAuditEvents.length === 0 ? (
                <div
                  data-testid="audit-filter-empty"
                  className="rounded border border-dashed border-zinc-200 bg-[#FAFAF8] px-3 py-3 text-center font-mono text-[11px] text-zinc-500"
                >
                  No events recorded in &ldquo;
                  {AUDIT_FILTER_OPTIONS.find((o) => o.key === auditFilter)?.label}&rdquo; yet.
                </div>
              ) : (
                filteredAuditEvents.slice(-20).map((ev) => {
                  const isDanger = ev.severity === "security" || ev.severity === "error";
                  const isHotSwap = AUDIT_FILTER_GROUPS.hotswap.has(ev.event_type);
                  return (
                    <div
                      key={ev.id}
                      data-event-type={ev.event_type}
                      className={`rounded border px-2.5 py-1.5 text-[11px] ${
                        isDanger
                          ? "border-red-200 bg-red-50/70 text-red-900"
                          : isHotSwap
                          ? "border-indigo-200 bg-indigo-50/50 text-indigo-950"
                          : "border-zinc-200 bg-[#FAFAF8] text-zinc-700"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2 font-mono text-[10px]">
                        <span className="font-bold">{ev.event_type}</span>
                        <span className="opacity-60">
                          {ev.step_index !== null ? `Step ${ev.step_index}` : "Global"} · #{ev.id}
                        </span>
                      </div>
                      <div className="mt-0.5 break-all font-mono text-[10.5px] opacity-90">
                        {JSON.stringify(ev.payload)}
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </div>
        )}
      </div>

      {/* Follow-up Composer */}
      <form
        onSubmit={handleSend}
        className="border-t border-[#E5E5E0] bg-white px-5 py-3"
      >
        <div className="flex items-center gap-2">
          <input
            value={followUp}
            onChange={(e) => setFollowUp(e.target.value)}
            disabled={busy || session.status === "AWAITING_APPROVAL"}
            placeholder={
              session.status === "AWAITING_APPROVAL"
                ? "Resolve pending approval card above before sending a follow-up..."
                : "Send a follow-up instruction in the same session (preserves full checkpoint history)..."
            }
            className="flex-1 rounded-md border border-zinc-300 bg-[#FAFAF8] px-3 py-2 text-xs focus:border-blue-600 focus:bg-white focus:outline-none disabled:opacity-50"
          />
          <label className="hidden sm:flex items-center gap-1.5 text-[11px] text-zinc-600 select-none cursor-pointer">
            <input
              type="checkbox"
              checked={stepMode}
              onChange={(e) => setStepMode(e.target.checked)}
              className="rounded border-zinc-300"
            />
            1-Step
          </label>
          <button
            type="submit"
            disabled={busy || !followUp.trim() || session.status === "AWAITING_APPROVAL"}
            className="inline-flex items-center gap-1.5 rounded-md bg-[#141518] px-3.5 py-2 text-xs font-semibold text-white hover:bg-zinc-800 disabled:opacity-40"
          >
            <Send className="h-3.5 w-3.5" />
            Send
          </button>
        </div>
      </form>
    </main>
  );
};
