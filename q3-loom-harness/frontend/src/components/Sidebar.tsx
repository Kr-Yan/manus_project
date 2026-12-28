import React, { useState } from "react";
import {
  CheckCircle2,
  Clock,
  GitCommitHorizontal,
  PauseCircle,
  Play,
  Plus,
  ShieldAlert,
  Sparkles,
  X,
  XCircle,
} from "lucide-react";
import type { Checkpoint, Session, SessionStatus } from "../types";

interface SidebarProps {
  sessions: Session[];
  activeSessionId: string | null;
  checkpoints: Checkpoint[];
  liveLlmConfigured: boolean;
  defaultLiveModel: string;
  onSelectSession: (id: string) => void;
  onCreateSession: (payload: {
    title: string;
    prompt: string;
    planner_mode: "live" | "scripted";
    model_id?: string;
    auto_start: boolean;
    single_step: boolean;
  }) => Promise<void>;
}

const STATUS_STYLE: Record<SessionStatus, { dot: string; label: string; text: string }> = {
  IDLE: { dot: "bg-zinc-400", label: "IDLE", text: "text-zinc-600" },
  RUNNING: { dot: "bg-blue-600 animate-pulse", label: "RUNNING", text: "text-blue-700" },
  AWAITING_APPROVAL: { dot: "bg-amber-500 animate-pulse", label: "APPROVAL", text: "text-amber-700" },
  PAUSED: { dot: "bg-slate-500", label: "PAUSED", text: "text-slate-600" },
  COMPLETED: { dot: "bg-emerald-600", label: "DONE", text: "text-emerald-700" },
  FAILED: { dot: "bg-red-600", label: "FAILED", text: "text-red-700" },
};

export const Sidebar: React.FC<SidebarProps> = ({
  sessions,
  activeSessionId,
  checkpoints,
  liveLlmConfigured,
  defaultLiveModel,
  onSelectSession,
  onCreateSession,
}) => {
  const [showNew, setShowNew] = useState(false);
  const [title, setTitle] = useState("Workspace Security Audit");
  const [prompt, setPrompt] = useState(
    "Inspect the local workspace, audit src/config.ini and src/billing_sync.py for security/reliability risks, and write a concise audit report to reports/audit_report.md."
  );
  const [mode, setMode] = useState<"live" | "scripted">("scripted");
  const [singleStep, setSingleStep] = useState(false);
  const [creating, setCreating] = useState(false);
  const [selectedCheckpoint, setSelectedCheckpoint] = useState<Checkpoint | null>(null);

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    setCreating(true);
    try {
      await onCreateSession({
        title: title.trim() || "Untitled Task",
        prompt: prompt.trim(),
        planner_mode: mode,
        model_id: defaultLiveModel,
        auto_start: true,
        single_step: singleStep,
      });
      setShowNew(false);
    } finally {
      setCreating(false);
    }
  }

  return (
    <aside className="flex h-full flex-col border-r border-[#E5E5E0] bg-white">
      {/* Sessions Header */}
      <div className="flex items-center justify-between border-b border-[#E5E5E0] px-4 py-3">
        <div>
          <h2 className="text-xs font-semibold uppercase tracking-wider text-[#5C606B]">
            Tasks & Sessions
          </h2>
          <p className="text-[11px] text-zinc-400">{sessions.length} saved in SQLite WAL</p>
        </div>
        <button
          onClick={() => setShowNew(true)}
          className="inline-flex items-center gap-1 rounded-md bg-[#141518] px-2.5 py-1.5 text-xs font-medium text-white transition hover:bg-zinc-800"
        >
          <Plus className="h-3.5 w-3.5" />
          New
        </button>
      </div>

      {/* New Session Inline Drawer */}
      {showNew && (
        <form
          onSubmit={handleCreate}
          className="border-b border-[#E5E5E0] bg-[#FAFAF8] p-3.5 text-xs space-y-2.5"
        >
          <div className="flex items-center justify-between">
            <span className="font-semibold text-[#141518]">Start Multi-Step Task</span>
            <button
              type="button"
              onClick={() => setShowNew(false)}
              className="rounded p-0.5 text-zinc-400 hover:bg-zinc-200 hover:text-zinc-700"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
          <div>
            <label className="mb-1 block text-[11px] font-medium text-zinc-600">Title</label>
            <input
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              className="w-full rounded border border-zinc-300 bg-white px-2.5 py-1.5 text-xs focus:border-blue-600 focus:outline-none"
              required
            />
          </div>
          <div>
            <label className="mb-1 block text-[11px] font-medium text-zinc-600">Planner Mode</label>
            <div className="grid grid-cols-2 gap-1.5">
              <button
                type="button"
                onClick={() => setMode("scripted")}
                className={`rounded border px-2 py-1.5 text-left transition ${
                  mode === "scripted"
                    ? "border-blue-600 bg-blue-50 text-blue-800 font-medium"
                    : "border-zinc-200 bg-white text-zinc-600 hover:bg-zinc-50"
                }`}
              >
                <div>Deterministic</div>
                <div className="text-[10px] opacity-75">Reproducible 4-step</div>
              </button>
              <button
                type="button"
                disabled={!liveLlmConfigured}
                onClick={() => setMode("live")}
                className={`rounded border px-2 py-1.5 text-left transition ${
                  mode === "live"
                    ? "border-blue-600 bg-blue-50 text-blue-800 font-medium"
                    : "border-zinc-200 bg-white text-zinc-600 hover:bg-zinc-50"
                } ${!liveLlmConfigured ? "opacity-40 cursor-not-allowed" : ""}`}
              >
                <div className="flex items-center gap-1">
                  <Sparkles className="h-3 w-3" /> Live LLM
                </div>
                <div className="truncate font-mono text-[10px] opacity-75">{defaultLiveModel}</div>
              </button>
            </div>
          </div>
          <div>
            <label className="mb-1 block text-[11px] font-medium text-zinc-600">Prompt</label>
            <textarea
              rows={3}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              className="w-full rounded border border-zinc-300 bg-white px-2.5 py-1.5 text-xs leading-relaxed focus:border-blue-600 focus:outline-none"
              required
            />
          </div>
          <label className="flex items-center gap-2 text-[11px] text-zinc-600 select-none cursor-pointer">
            <input
              type="checkbox"
              checked={singleStep}
              onChange={(e) => setSingleStep(e.target.checked)}
              className="rounded border-zinc-300 text-blue-600"
            />
            Step-by-Step mode (pause after Step 1 for mid-task hot-swap)
          </label>
          <button
            type="submit"
            disabled={creating}
            className="flex w-full items-center justify-center gap-1.5 rounded-md bg-blue-600 py-1.5 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-50"
          >
            <Play className="h-3.5 w-3.5" />
            {creating ? "Launching..." : singleStep ? "Create & Run Step 1" : "Create & Run Task"}
          </button>
        </form>
      )}

      {/* Sessions List */}
      <div className="max-h-[42%] overflow-y-auto divide-y divide-[#F0F0EC] border-b border-[#E5E5E0]">
        {sessions.length === 0 ? (
          <div className="px-4 py-8 text-center text-xs text-zinc-400">
            No tasks yet. Click <strong>New</strong> to start a real multi-step workspace audit.
          </div>
        ) : (
          sessions.map((s) => {
            const st = STATUS_STYLE[s.status] || STATUS_STYLE.IDLE;
            const selected = s.id === activeSessionId;
            return (
              <button
                key={s.id}
                onClick={() => {
                  onSelectSession(s.id);
                  setSelectedCheckpoint(null);
                }}
                className={`w-full px-4 py-2.5 text-left transition ${
                  selected ? "bg-[#F3F5FA] border-l-2 border-l-blue-600" : "hover:bg-[#FAFAF8]"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate text-xs font-semibold text-[#141518]">{s.title}</span>
                  <span className={`inline-flex items-center gap-1 font-mono text-[10px] font-medium ${st.text}`}>
                    <span className={`h-1.5 w-1.5 rounded-full ${st.dot}`} />
                    {st.label}
                  </span>
                </div>
                <div className="mt-1 flex items-center justify-between text-[11px] text-zinc-500">
                  <span className="font-mono">
                    Step {s.current_step} · {s.tool_calls_used} tools
                  </span>
                  <span className="rounded bg-zinc-100 px-1.5 py-0.5 font-mono text-[10px] text-zinc-600">
                    {s.planner_mode === "live" ? s.model_id || "live" : "scripted"}
                  </span>
                </div>
              </button>
            );
          })
        )}
      </div>

      {/* Checkpoint Timeline & Plugin Diff Inspector */}
      <div className="flex min-h-0 flex-1 flex-col">
        <div className="flex items-center justify-between border-b border-[#E5E5E0] bg-[#FAFAF8] px-4 py-2">
          <span className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-[#5C606B]">
            <GitCommitHorizontal className="h-3.5 w-3.5" />
            Checkpoints ({checkpoints.length})
          </span>
          <span className="font-mono text-[10px] text-zinc-400">immutable</span>
        </div>

        <div className="flex-1 overflow-y-auto px-3 py-2.5 space-y-1.5">
          {checkpoints.length === 0 ? (
            <p className="px-1 py-4 text-center text-[11px] text-zinc-400">
              Step checkpoints & plugin config diffs will appear here as the agent advances.
            </p>
          ) : (
            checkpoints.map((cp) => {
              const isMutated = cp.phase === "PLUGIN_MUTATED" || cp.plugin_diffs.length > 0;
              const isOpen = selectedCheckpoint?.id === cp.id;
              return (
                <div
                  key={cp.id}
                  onClick={() => setSelectedCheckpoint(isOpen ? null : cp)}
                  className={`cursor-pointer rounded-md border px-2.5 py-2 text-[11px] transition ${
                    isMutated
                      ? "border-indigo-200 bg-indigo-50/60 hover:bg-indigo-50"
                      : "border-[#E8E8E3] bg-white hover:bg-[#FAFAF8]"
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <span className="flex items-center gap-1 font-mono font-semibold text-[#141518]">
                      {cp.phase === "COMPLETED" ? (
                        <CheckCircle2 className="h-3 w-3 text-emerald-600" />
                      ) : cp.phase === "AWAITING_APPROVAL" ? (
                        <ShieldAlert className="h-3 w-3 text-amber-600" />
                      ) : cp.phase === "PAUSED" ? (
                        <PauseCircle className="h-3 w-3 text-slate-500" />
                      ) : cp.phase === "FAILED" ? (
                        <XCircle className="h-3 w-3 text-red-600" />
                      ) : (
                        <Clock className="h-3 w-3 text-zinc-400" />
                      )}
                      Step {cp.step_index}
                    </span>
                    <span className="rounded bg-zinc-100 px-1.5 py-0.5 font-mono text-[10px] text-zinc-600">
                      {cp.phase}
                    </span>
                  </div>
                  <div className="mt-1 text-[10px] text-zinc-500">
                    {cp.message_count} msgs · {cp.pending_count} queued
                  </div>
                  {cp.plugin_diffs.length > 0 && (
                    <div className="mt-1.5 flex flex-wrap gap-1">
                      {cp.plugin_diffs.map((d, idx) => (
                        <span
                          key={idx}
                          className="rounded bg-indigo-100 px-1.5 py-0.5 font-mono text-[10px] font-medium text-indigo-800"
                        >
                          {d}
                        </span>
                      ))}
                    </div>
                  )}
                  {isOpen && (
                    <pre className="mt-2 max-h-40 overflow-auto rounded bg-zinc-900 p-2 font-mono text-[10px] text-zinc-100">
                      {JSON.stringify(cp.plugin_snapshot, null, 2)}
                    </pre>
                  )}
                </div>
              );
            })
          )}
        </div>
      </div>
    </aside>
  );
};
