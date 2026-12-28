import React, { useCallback, useEffect, useRef, useState } from "react";
import { Activity, AlertTriangle, FolderLock, Info, Layers, Radio, RefreshCw, ShieldCheck, X } from "lucide-react";
import { api } from "./api";
import { PluginDock } from "./components/PluginDock";
import { SessionStage } from "./components/SessionStage";
import { Sidebar } from "./components/Sidebar";
import type { CatalogPlugin, HealthInfo, Plugin, ProbeOutcome, Session, SessionDetail } from "./types";

export default function App() {
  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [sessions, setSessions] = useState<Session[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [detail, setDetail] = useState<SessionDetail | null>(null);
  const [plugins, setPlugins] = useState<Plugin[]>([]);
  const [catalog, setCatalog] = useState<CatalogPlugin[]>([]);
  const [sseState, setSseState] = useState<"connected" | "reconnecting">("reconnecting");
  const [busy, setBusy] = useState(false);
  const [initialLoading, setInitialLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [toast, setToast] = useState<{
    message: string;
    tone: "success" | "info" | "warn" | "error";
  } | null>(null);
  const [mobileTab, setMobileTab] = useState<"sessions" | "stage" | "plugins">("stage");

  const activeIdRef = useRef<string | null>(null);
  activeIdRef.current = activeSessionId;
  const detailReqGenRef = useRef(0);
  const refreshDetailRef = useRef<(sid: string | null) => Promise<void>>(async () => {});
  const toastTimerRef = useRef<number | null>(null);
  const globalInFlightRef = useRef(false);
  const sseSyncTimerRef = useRef<number | null>(null);
  const sseDirtyRef = useRef(false);
  const consecutiveErrorsRef = useRef(0);
  const backoffUntilRef = useRef(0);

  const showToast = useCallback(
    (message: string, tone: "success" | "info" | "warn" | "error" = "success") => {
      setToast({ message, tone });
      if (toastTimerRef.current !== null) {
        window.clearTimeout(toastTimerRef.current);
      }
      toastTimerRef.current = window.setTimeout(() => setToast(null), 4000);
    },
    []
  );

  const refreshGlobal = useCallback(async (force = false) => {
    if (globalInFlightRef.current) {
      sseDirtyRef.current = true;
      return;
    }
    if (!force && Date.now() < backoffUntilRef.current) {
      return;
    }
    globalInFlightRef.current = true;
    sseDirtyRef.current = false;
    try {
      const [h, sList, pList, cList] = await Promise.all([
        api.health(),
        api.listSessions(),
        api.listPlugins(),
        api.listCatalog(),
      ]);
      setHealth(h);
      setSessions(sList);
      setPlugins(pList);
      setCatalog(cList);
      setLoadError(null);
      consecutiveErrorsRef.current = 0;
      backoffUntilRef.current = 0;
      if (!activeIdRef.current && sList.length > 0) {
        setActiveSessionId(sList[0].id);
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to load harness state";
      setLoadError(msg);
      consecutiveErrorsRef.current += 1;
      const backoffMs = Math.min(5000 * Math.pow(2, consecutiveErrorsRef.current - 1), 20000);
      backoffUntilRef.current = Date.now() + backoffMs;
      showToast(msg, "error");
    } finally {
      globalInFlightRef.current = false;
      setInitialLoading(false);
      // Trailing sync: if SSE events arrived while this refresh was in-flight and we are not in error backoff,
      // schedule one coalesced follow-up sync so the final burst always converges.
      if (
        sseDirtyRef.current &&
        Date.now() >= backoffUntilRef.current &&
        sseSyncTimerRef.current === null
      ) {
        sseSyncTimerRef.current = window.setTimeout(async () => {
          sseSyncTimerRef.current = null;
          if (!sseDirtyRef.current || Date.now() < backoffUntilRef.current) return;
          sseDirtyRef.current = false;
          await refreshGlobal(false);
          if (activeIdRef.current && Date.now() >= backoffUntilRef.current) {
            await refreshDetailRef.current(activeIdRef.current);
          }
        }, 260);
      }
    }
  }, [showToast]);

  const refreshDetail = useCallback(async (sid: string | null) => {
    const reqGen = ++detailReqGenRef.current;
    if (!sid) {
      setDetail(null);
      setDetailError(null);
      return;
    }
    try {
      const d = await api.getSession(sid);
      if (reqGen !== detailReqGenRef.current) {
        return; // Discard stale response from earlier session switch
      }
      setDetail(d);
      setDetailError(null);
    } catch (err) {
      if (reqGen !== detailReqGenRef.current) {
        return;
      }
      const msg = err instanceof Error ? err.message : "Failed to load session detail";
      setDetailError(msg);
    }
  }, []);
  refreshDetailRef.current = refreshDetail;

  useEffect(() => {
    refreshGlobal(true);
  }, [refreshGlobal]);

  useEffect(() => {
    refreshDetail(activeSessionId);
  }, [activeSessionId, refreshDetail]);

  // Unmount-only cleanup for global timers so session switches never cancel trailing syncs
  useEffect(() => {
    return () => {
      if (sseSyncTimerRef.current !== null) {
        window.clearTimeout(sseSyncTimerRef.current);
        sseSyncTimerRef.current = null;
      }
      if (toastTimerRef.current !== null) {
        window.clearTimeout(toastTimerRef.current);
        toastTimerRef.current = null;
      }
    };
  }, []);

  // Single persistent global SSE stream (decoupled from activeSessionId to avoid teardown races)
  useEffect(() => {
    const es = new EventSource("/api/events/stream");

    const scheduleCoalescedSync = () => {
      if (Date.now() < backoffUntilRef.current) {
        return;
      }
      sseDirtyRef.current = true;
      if (sseSyncTimerRef.current !== null) {
        return;
      }
      sseSyncTimerRef.current = window.setTimeout(async () => {
        sseSyncTimerRef.current = null;
        if (!sseDirtyRef.current || Date.now() < backoffUntilRef.current) return;
        sseDirtyRef.current = false;
        await refreshGlobal(false);
        if (activeIdRef.current && Date.now() >= backoffUntilRef.current) {
          await refreshDetailRef.current(activeIdRef.current);
        }
      }, 260);
    };

    es.onopen = () => setSseState("connected");
    es.onerror = () => setSseState("reconnecting");
    es.addEventListener("loom", scheduleCoalescedSync);

    return () => {
      es.close();
    };
  }, [refreshGlobal]);

  async function handleCreateSession(payload: {
    title: string;
    prompt: string;
    planner_mode: "live" | "scripted";
    model_id?: string;
    auto_start: boolean;
    single_step: boolean;
  }) {
    setBusy(true);
    try {
      const created = await api.createSession({ ...payload, auto_start: false });
      setActiveSessionId(created.id);
      setMobileTab("stage");
      if (payload.auto_start) {
        await api.runSession(created.id, { single_step: payload.single_step, background: false });
      }
      await Promise.all([refreshGlobal(), refreshDetail(created.id)]);
      showToast(`Created session '${created.title}'`, "success");
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Failed to create session", "error");
    } finally {
      setBusy(false);
    }
  }

  async function handleRun(singleStep: boolean) {
    if (!activeSessionId) return;
    setBusy(true);
    try {
      await api.runSession(activeSessionId, { single_step: singleStep, background: false });
      await Promise.all([refreshGlobal(), refreshDetail(activeSessionId)]);
      showToast(
        singleStep ? "Advanced 1 step & persisted checkpoint" : "Session execution synced",
        "info"
      );
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Run failed", "error");
    } finally {
      setBusy(false);
    }
  }

  async function handlePause() {
    if (!activeSessionId) return;
    setBusy(true);
    try {
      await api.pauseSession(activeSessionId);
      await Promise.all([refreshGlobal(), refreshDetail(activeSessionId)]);
      showToast("Session paused cleanly at Step boundary", "info");
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Pause failed", "error");
    } finally {
      setBusy(false);
    }
  }

  async function handleSendMessage(prompt: string, singleStep: boolean) {
    if (!activeSessionId) return;
    setBusy(true);
    try {
      await api.sendMessage(activeSessionId, { prompt, auto_run: false });
      await api.runSession(activeSessionId, { single_step: singleStep, background: false });
      await Promise.all([refreshGlobal(), refreshDetail(activeSessionId)]);
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Send failed", "error");
    } finally {
      setBusy(false);
    }
  }

  async function handleResolveApproval(
    approvalId: string,
    approve: boolean,
    note: string,
    singleStep: boolean
  ) {
    if (!activeSessionId) return;
    setBusy(true);
    try {
      await api.resolveApproval(activeSessionId, approvalId, {
        approve,
        note: note || undefined,
        auto_continue: true,
        single_step: singleStep,
      });
      await Promise.all([refreshGlobal(), refreshDetail(activeSessionId)]);
      showToast(
        approve
          ? "Approval granted — resumed task from atomic checkpoint"
          : "Tool call rejected — feedback injected into Agent",
        approve ? "success" : "warn"
      );
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Approval resolution failed", "error");
    } finally {
      setBusy(false);
    }
  }

  async function handleInstall(source: string) {
    await api.installPlugin(source, true);
    await Promise.all([refreshGlobal(), refreshDetail(activeSessionId)]);
    showToast(`Installed plugin '${source}' in isolated subprocess`, "success");
  }

  async function handleToggle(id: string, enabled: boolean) {
    await api.togglePlugin(id, enabled);
    await Promise.all([refreshGlobal(), refreshDetail(activeSessionId)]);
    showToast(
      `Plugin '${id}' ${enabled ? "enabled" : "disabled"} (active task state preserved)`,
      enabled ? "success" : "warn"
    );
  }

  async function handleSaveConfig(id: string, config: Record<string, unknown>) {
    await api.updatePluginConfig(id, config);
    await Promise.all([refreshGlobal(), refreshDetail(activeSessionId)]);
    showToast(`Hot-applied config for '${id}' (takes effect at next Step)`, "success");
  }

  async function handleRestart(id: string) {
    await api.restartPlugin(id);
    await Promise.all([refreshGlobal(), refreshDetail(activeSessionId)]);
    showToast(`Restarted worker subprocess for '${id}'`, "info");
  }

  async function handleUninstall(id: string) {
    await api.uninstallPlugin(id);
    await Promise.all([refreshGlobal(), refreshDetail(activeSessionId)]);
    showToast(`Uninstalled plugin '${id}' (session history intact)`, "warn");
  }

  async function handleRunProbe(toolName: string, args: Record<string, unknown>): Promise<ProbeOutcome> {
    const res = await api.runProbe({
      plugin_id: "rogue-probe",
      tool_name: toolName,
      args,
      session_id: activeSessionId,
    });
    await Promise.all([refreshGlobal(), refreshDetail(activeSessionId)]);
    showToast(
      res.ok
        ? `Probe '${toolName}' completed — host survived`
        : `Probe '${toolName}' blocked (${res.error_code || "ISOLATED"}) — host & session intact`,
      res.ok ? "info" : "success"
    );
    return res;
  }

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-[#F6F6F3]">
      {/* Precision Top Bar */}
      <header className="flex h-13 shrink-0 items-center justify-between border-b border-[#E5E5E0] bg-[#141518] px-4 py-2.5 text-white">
        <div className="flex items-center gap-3">
          <div className="flex h-7 w-7 items-center justify-center rounded-md bg-blue-600 text-white">
            <Layers className="h-4 w-4" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <span className="text-sm font-bold tracking-tight">LoomHarness</span>
              <span className="hidden sm:inline rounded bg-zinc-800 px-1.5 py-0.5 font-mono text-[10px] text-zinc-300">
                SELF-BUILT LOCAL AGENT HARNESS
              </span>
            </div>
          </div>
        </div>

        <div className="flex items-center gap-3 font-mono text-[11px] text-zinc-300">
          {health && (
            <>
              <span className="hidden md:inline-flex items-center gap-1 rounded bg-zinc-800/90 px-2 py-1 text-[10.5px]">
                <FolderLock className="h-3 w-3 text-blue-400" />
                {health.workspace_dir.split("/").slice(-1)[0]}/
              </span>
              <span className="hidden sm:inline-flex items-center gap-1 rounded bg-zinc-800/90 px-2 py-1 text-[10.5px]">
                <Activity className="h-3 w-3 text-emerald-400" />
                Host PID {health.host_pid} · {health.installed_plugins} plugins
              </span>
            </>
          )}
          <span
            className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[10.5px] font-medium ${
              sseState === "connected"
                ? "bg-emerald-950 text-emerald-300 border border-emerald-800"
                : "bg-amber-950 text-amber-300 border border-amber-800"
            }`}
          >
            <Radio className="h-3 w-3" />
            {sseState === "connected" ? "SSE Live" : "Reconnecting"}
          </span>
        </div>
      </header>

      {/* Mobile Viewport Tab Bar */}
      <nav className="flex border-b border-[#E5E5E0] bg-white text-xs font-medium lg:hidden">
        {(
          [
            ["sessions", "Tasks"],
            ["stage", "Agent Stage"],
            ["plugins", `Plugins (${plugins.length})`],
          ] as const
        ).map(([key, label]) => (
          <button
            key={key}
            onClick={() => setMobileTab(key)}
            className={`flex-1 py-2 text-center border-b-2 transition ${
              mobileTab === key
                ? "border-blue-600 text-blue-700 font-semibold"
                : "border-transparent text-zinc-500"
            }`}
          >
            {label}
          </button>
        ))}
      </nav>

      {/* Toast Notification */}
      {toast && (
        <div
          role="status"
          aria-live="polite"
          data-testid="loom-toast"
          className={`fixed bottom-4 right-4 z-50 flex max-w-md items-center gap-2.5 rounded-lg border px-3.5 py-2.5 text-xs text-white shadow-lg ${
            toast.tone === "error"
              ? "border-red-500/70 bg-red-950"
              : toast.tone === "warn"
              ? "border-amber-500/70 bg-amber-950"
              : toast.tone === "info"
              ? "border-blue-500/70 bg-slate-900"
              : "border-emerald-600/70 bg-[#141518]"
          }`}
        >
          {toast.tone === "error" || toast.tone === "warn" ? (
            <AlertTriangle
              className={`h-4 w-4 shrink-0 ${
                toast.tone === "error" ? "text-red-400" : "text-amber-400"
              }`}
            />
          ) : toast.tone === "info" ? (
            <Info className="h-4 w-4 shrink-0 text-blue-400" />
          ) : (
            <ShieldCheck className="h-4 w-4 shrink-0 text-emerald-400" />
          )}
          <span className="leading-snug">{toast.message}</span>
          <button
            type="button"
            aria-label="Dismiss notification"
            onClick={() => setToast(null)}
            className="ml-1 rounded p-0.5 text-zinc-400 hover:bg-white/10 hover:text-white"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* Explicit Load / Detail Error Banner with Retry */}
      {(loadError || detailError) && (
        <div
          role="alert"
          className="flex items-center justify-between gap-3 border-b border-red-200 bg-red-50 px-4 py-2 text-xs text-red-900"
        >
          <span className="inline-flex items-center gap-2 truncate">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-red-600" />
            <span className="truncate">{loadError || detailError}</span>
          </span>
          <button
            type="button"
            onClick={() => {
              setLoadError(null);
              setDetailError(null);
              consecutiveErrorsRef.current = 0;
              backoffUntilRef.current = 0;
              refreshGlobal(true);
              if (activeIdRef.current) {
                refreshDetail(activeIdRef.current);
              }
            }}
            className="inline-flex shrink-0 items-center gap-1 rounded border border-red-300 bg-white px-2.5 py-1 text-[11px] font-semibold text-red-800 hover:bg-red-100"
          >
            <RefreshCw className="h-3 w-3" />
            Retry
          </button>
        </div>
      )}

      {/* 3-Column Desktop / Tabbed Mobile Workbench */}
      {initialLoading && !health ? (
        <div className="flex flex-1 items-center justify-center p-8 text-xs text-zinc-500">
          <div className="flex items-center gap-2 rounded-lg border border-[#E5E5E0] bg-white px-4 py-3 shadow-sm">
            <RefreshCw className="h-3.5 w-3.5 animate-spin text-blue-600" />
            <span>Loading LoomHarness runtime state...</span>
          </div>
        </div>
      ) : loadError && !health ? (
        <div className="flex flex-1 items-center justify-center p-8">
          <div className="max-w-md rounded-xl border border-red-200 bg-white p-5 text-center shadow-sm">
            <AlertTriangle className="mx-auto h-6 w-6 text-red-600" />
            <h2 className="mt-2 text-sm font-bold text-[#141518]">Unable to connect to LoomHarness</h2>
            <p className="mt-1 font-mono text-[11px] text-red-700 break-words">{loadError}</p>
            <button
              type="button"
              onClick={() => {
                setInitialLoading(true);
                consecutiveErrorsRef.current = 0;
                backoffUntilRef.current = 0;
                refreshGlobal(true);
              }}
              className="mt-3 inline-flex items-center gap-1.5 rounded-md bg-[#141518] px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-zinc-800"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Retry Connection
            </button>
          </div>
        </div>
      ) : (
      <div className="flex min-h-0 flex-1 overflow-hidden">
        <div
          className={`w-full lg:w-[276px] lg:shrink-0 ${
            mobileTab === "sessions" ? "block" : "hidden lg:block"
          }`}
        >
          <Sidebar
            sessions={sessions}
            activeSessionId={activeSessionId}
            checkpoints={detail?.checkpoints || []}
            liveLlmConfigured={Boolean(health?.live_llm_configured)}
            defaultLiveModel={health?.default_live_model || "gpt-6.1-sol"}
            onSelectSession={(id) => {
              setActiveSessionId(id);
              setMobileTab("stage");
            }}
            onCreateSession={handleCreateSession}
          />
        </div>

        <div
          className={`min-w-0 flex-1 ${
            mobileTab === "stage" ? "block" : "hidden lg:block"
          }`}
        >
          <SessionStage
            detail={detail}
            busy={busy}
            onRun={handleRun}
            onPause={handlePause}
            onSendMessage={handleSendMessage}
            onResolveApproval={handleResolveApproval}
          />
        </div>

        <div
          className={`w-full lg:w-[356px] lg:shrink-0 ${
            mobileTab === "plugins" ? "block" : "hidden lg:block"
          }`}
        >
          <PluginDock
            plugins={plugins}
            catalog={catalog}
            activeSessionId={activeSessionId}
            onInstall={handleInstall}
            onToggle={handleToggle}
            onSaveConfig={handleSaveConfig}
            onRestart={handleRestart}
            onUninstall={handleUninstall}
            onRunProbe={handleRunProbe}
          />
        </div>
      </div>
      )}
    </div>
  );
}
