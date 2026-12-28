import React, { useState } from "react";
import {
  Bug,
  ChevronDown,
  ChevronRight,
  Download,
  Lock,
  Plus,
  Power,
  RotateCw,
  Save,
  ShieldAlert,
  SlidersHorizontal,
  Trash2,
  X,
  Zap,
} from "lucide-react";
import type { CatalogPlugin, ConfigFieldSchema, Plugin, ProbeOutcome } from "../types";

interface PluginDockProps {
  plugins: Plugin[];
  catalog: CatalogPlugin[];
  activeSessionId: string | null;
  onInstall: (source: string) => Promise<void>;
  onToggle: (id: string, enabled: boolean) => Promise<void>;
  onSaveConfig: (id: string, config: Record<string, unknown>) => Promise<void>;
  onRestart: (id: string) => Promise<void>;
  onUninstall: (id: string) => Promise<void>;
  onRunProbe: (toolName: string, args: Record<string, unknown>) => Promise<ProbeOutcome>;
}

const PluginCard: React.FC<{
  plugin: Plugin;
  onToggle: (enabled: boolean) => Promise<void>;
  onSaveConfig: (config: Record<string, unknown>) => Promise<void>;
  onRestart: () => Promise<void>;
  onUninstall: () => Promise<void>;
}> = ({ plugin, onToggle, onSaveConfig, onRestart, onUninstall }) => {
  const [configOpen, setConfigOpen] = useState(plugin.id === "policy-guard");
  const [draft, setDraft] = useState<Record<string, unknown>>(plugin.config);
  const [saving, setSaving] = useState(false);
  const [actionBusy, setActionBusy] = useState(false);
  const cardBusy = saving || actionBusy;
  const [feedback, setFeedback] = useState<{ ok: boolean; msg: string } | null>(null);
  const [confirmRemove, setConfirmRemove] = useState(false);

  // Sync draft when server revision updates externally
  React.useEffect(() => {
    setDraft(plugin.config);
  }, [plugin.config_revision]);

  const schema = plugin.manifest.config_schema || {};
  const perms = plugin.manifest.permissions || {};

  async function handleSave(e: React.FormEvent) {
    e.preventDefault();
    if (cardBusy) return;
    setSaving(true);
    setFeedback(null);
    try {
      await onSaveConfig(draft);
      setFeedback({ ok: true, msg: `Hot-applied (rev ${plugin.config_revision + 1})` });
      setTimeout(() => setFeedback(null), 2600);
    } catch (err) {
      setFeedback({ ok: false, msg: err instanceof Error ? err.message : String(err) });
    } finally {
      setSaving(false);
    }
  }

  async function runCardAction(fn: () => Promise<void>) {
    if (cardBusy) return;
    setActionBusy(true);
    setFeedback(null);
    try {
      await fn();
    } catch (err) {
      setFeedback({ ok: false, msg: err instanceof Error ? err.message : String(err) });
    } finally {
      setActionBusy(false);
    }
  }

  const statusColor = !plugin.enabled
    ? "bg-zinc-300"
    : plugin.runtime_status === "RUNNING"
    ? "bg-emerald-500"
    : plugin.runtime_status === "DEGRADED"
    ? "bg-amber-500"
    : "bg-red-500";

  return (
    <div
      className={`rounded-lg border p-3 transition ${
        plugin.enabled
          ? "border-[#E0E0DA] bg-white shadow-sm"
          : "border-[#E8E8E4] bg-[#F9F9F7] opacity-80"
      }`}
    >
      {/* Header Row */}
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex items-center gap-1.5">
            <span className={`h-2 w-2 shrink-0 rounded-full ${statusColor}`} />
            <span className="truncate text-xs font-bold text-[#141518]">{plugin.name}</span>
            <span className="rounded bg-zinc-100 px-1.5 py-0.5 font-mono text-[9.5px] uppercase text-zinc-600">
              {plugin.kind}
            </span>
          </div>
          <div className="mt-0.5 flex flex-wrap items-center gap-1.5 font-mono text-[10px] text-zinc-500">
            <span>{plugin.id}</span>
            <span>v{plugin.version}</span>
            <span>· rev {plugin.config_revision}</span>
            {plugin.pid ? (
              <span className="text-emerald-700">· PID {plugin.pid}</span>
            ) : (
              <span>· {plugin.runtime_status}</span>
            )}
          </div>
        </div>

        {/* Enable/Disable Switch */}
        <button
          disabled={cardBusy}
          onClick={() => runCardAction(() => onToggle(!plugin.enabled))}
          title={plugin.enabled ? "Disable plugin (hot-swap)" : "Enable plugin (hot-swap)"}
          className={`inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[10.5px] font-semibold transition disabled:opacity-50 ${
            plugin.enabled
              ? "bg-emerald-600 text-white hover:bg-emerald-700"
              : "bg-zinc-200 text-zinc-700 hover:bg-zinc-300"
          }`}
        >
          <Power className="h-3 w-3" />
          {actionBusy ? "..." : plugin.enabled ? "ON" : "OFF"}
        </button>
      </div>

      {/* Manifest Permission Chips */}
      <div className="mt-2 flex flex-wrap gap-1">
        {(perms.fs_read || []).length > 0 ? (
          <span className="rounded border border-blue-200 bg-blue-50 px-1.5 py-0.5 font-mono text-[9.5px] text-blue-800">
            FS Read: {(perms.fs_read || []).join(",")}
          </span>
        ) : (
          <span className="rounded border border-zinc-200 bg-zinc-50 px-1.5 py-0.5 font-mono text-[9.5px] text-zinc-500">
            FS Read: None
          </span>
        )}
        {(perms.fs_write || []).length > 0 && (
          <span className="rounded border border-amber-200 bg-amber-50 px-1.5 py-0.5 font-mono text-[9.5px] text-amber-800">
            FS Write: {(perms.fs_write || []).join(",")}
          </span>
        )}
        <span className="rounded border border-zinc-200 bg-zinc-50 px-1.5 py-0.5 font-mono text-[9.5px] text-zinc-500">
          Net: {perms.allow_network ? "Yes" : "Off"}
        </span>
        {plugin.alive && plugin.isolation?.landlock && (
          <span className="rounded border border-emerald-200 bg-emerald-50 px-1.5 py-0.5 font-mono text-[9.5px] font-medium text-emerald-800">
            Kernel: Landlock v{plugin.isolation.landlock_abi || 1}
            {plugin.isolation.netns ? " + NetNS" : ""}
            {plugin.isolation.landlock_scope_signal ? " + SigScope" : ""}
          </span>
        )}
        {plugin.alive && !plugin.isolation?.landlock && (
          <span className="rounded border border-zinc-200 bg-zinc-50 px-1.5 py-0.5 font-mono text-[9.5px] text-zinc-600">
            Guard: App-Layer
          </span>
        )}
        {plugin.kind === "interceptor" && (
          <span className="inline-flex items-center gap-0.5 rounded border border-red-200 bg-red-50 px-1.5 py-0.5 font-mono text-[9.5px] font-medium text-red-700">
            <Lock className="h-2.5 w-2.5" />
            {plugin.manifest.fail_mode || "fail_closed"}
          </span>
        )}
      </div>

      {/* Last Runtime Error */}
      {plugin.last_error && (
        <div className="mt-2 rounded border border-red-200 bg-red-50 px-2 py-1.5 font-mono text-[10px] text-red-800 break-words">
          {plugin.last_error}
        </div>
      )}

      {/* Expandable Hot Config Form */}
      {Object.keys(schema).length > 0 && (
        <div className="mt-2.5 border-t border-[#F0F0EC] pt-2">
          <button
            type="button"
            onClick={() => setConfigOpen(!configOpen)}
            className="flex w-full items-center justify-between text-[11px] font-medium text-zinc-600 hover:text-[#141518]"
          >
            <span className="inline-flex items-center gap-1">
              <SlidersHorizontal className="h-3 w-3" />
              Hot Configuration
            </span>
            {configOpen ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
          </button>

          {configOpen && (
            <form onSubmit={handleSave} className="mt-2 space-y-2 text-[11px]">
              {Object.entries(schema).map(([key, spec]: [string, ConfigFieldSchema]) => {
                const val = draft[key];
                if (spec.type === "boolean") {
                  return (
                    <label
                      key={key}
                      className="flex items-center justify-between gap-2 rounded bg-[#FAFAF8] px-2 py-1.5 cursor-pointer"
                    >
                      <span className="text-zinc-700">{spec.label || key}</span>
                      <input
                        type="checkbox"
                        checked={Boolean(val)}
                        onChange={(e) => setDraft({ ...draft, [key]: e.target.checked })}
                        className="rounded border-zinc-300 text-blue-600"
                      />
                    </label>
                  );
                }
                if (spec.type === "integer") {
                  return (
                    <div key={key}>
                      <label className="mb-0.5 block text-[10.5px] font-medium text-zinc-600">
                        {spec.label || key}
                      </label>
                      <input
                        type="number"
                        value={Number(val ?? spec.default ?? 0)}
                        onChange={(e) => setDraft({ ...draft, [key]: Number(e.target.value) })}
                        className="w-full rounded border border-zinc-300 bg-white px-2 py-1 font-mono text-[11px] focus:border-blue-600 focus:outline-none"
                      />
                    </div>
                  );
                }
                if (spec.type === "string_list") {
                  const textVal = Array.isArray(val) ? val.join(", ") : String(val ?? "");
                  return (
                    <div key={key}>
                      <label className="mb-0.5 block text-[10.5px] font-medium text-zinc-600">
                        {spec.label || key}
                      </label>
                      <input
                        type="text"
                        value={textVal}
                        placeholder="e.g. fs_write_file, fs_read"
                        onChange={(e) =>
                          setDraft({
                            ...draft,
                            [key]: e.target.value
                              .split(",")
                              .map((s) => s.trim())
                              .filter(Boolean),
                          })
                        }
                        className="w-full rounded border border-zinc-300 bg-white px-2 py-1 font-mono text-[11px] focus:border-blue-600 focus:outline-none"
                      />
                    </div>
                  );
                }
                return (
                  <div key={key}>
                    <label className="mb-0.5 block text-[10.5px] font-medium text-zinc-600">
                      {spec.label || key}
                    </label>
                    <input
                      type="text"
                      value={String(val ?? "")}
                      onChange={(e) => setDraft({ ...draft, [key]: e.target.value })}
                      className="w-full rounded border border-zinc-300 bg-white px-2 py-1 font-mono text-[11px] focus:border-blue-600 focus:outline-none"
                    />
                  </div>
                );
              })}

              <div className="flex items-center justify-between gap-2 pt-1">
                <button
                  type="submit"
                  disabled={cardBusy}
                  className="inline-flex items-center gap-1 rounded bg-[#141518] px-2.5 py-1 text-[11px] font-medium text-white hover:bg-zinc-800 disabled:opacity-50"
                >
                  <Save className="h-3 w-3" />
                  {saving ? "Saving..." : "Apply Hot Config"}
                </button>
                {feedback && (
                  <span
                    className={`truncate font-mono text-[10px] ${
                      feedback.ok ? "text-emerald-700" : "text-red-600"
                    }`}
                  >
                    {feedback.msg}
                  </span>
                )}
              </div>
            </form>
          )}
        </div>
      )}

      {/* Footer Actions */}
      <div className="mt-2.5 flex items-center justify-between border-t border-[#F0F0EC] pt-2 text-[10.5px]">
        <button
          onClick={() => runCardAction(onRestart)}
          disabled={!plugin.enabled || cardBusy}
          className="inline-flex items-center gap-1 text-zinc-500 hover:text-zinc-900 disabled:opacity-40"
        >
          <RotateCw className="h-3 w-3" />
          Restart Worker
        </button>

        {confirmRemove ? (
          <div className="flex items-center gap-1.5">
            <button
              disabled={cardBusy}
              onClick={() => {
                setConfirmRemove(false);
                runCardAction(onUninstall);
              }}
              className="rounded bg-red-600 px-2 py-0.5 font-semibold text-white hover:bg-red-700 disabled:opacity-50"
            >
              Confirm Uninstall
            </button>
            <button
              disabled={cardBusy}
              onClick={() => setConfirmRemove(false)}
              className="text-zinc-500 hover:text-zinc-800 disabled:opacity-40"
            >
              Cancel
            </button>
          </div>
        ) : (
          <button
            disabled={cardBusy}
            onClick={() => setConfirmRemove(true)}
            className="inline-flex items-center gap-1 text-zinc-500 hover:text-red-600 disabled:opacity-40"
          >
            <Trash2 className="h-3 w-3" />
            Uninstall
          </button>
        )}
      </div>
    </div>
  );
};

export const PluginDock: React.FC<PluginDockProps> = ({
  plugins,
  catalog,
  activeSessionId,
  onInstall,
  onToggle,
  onSaveConfig,
  onRestart,
  onUninstall,
  onRunProbe,
}) => {
  const [showInstall, setShowInstall] = useState(false);
  const [customPath, setCustomPath] = useState("");
  const [installErr, setInstallErr] = useState<string | null>(null);
  const [installingId, setInstallingId] = useState<string | null>(null);
  const [probeBusy, setProbeBusy] = useState<string | null>(null);
  const [lastProbe, setLastProbe] = useState<ProbeOutcome | null>(null);
  const [probeErr, setProbeErr] = useState<string | null>(null);

  const roguePlugin = plugins.find((p) => p.id === "rogue-probe");

  async function doInstall(source: string) {
    setInstallErr(null);
    setInstallingId(source);
    try {
      await onInstall(source);
      setCustomPath("");
    } catch (err) {
      setInstallErr(err instanceof Error ? err.message : String(err));
    } finally {
      setInstallingId(null);
    }
  }

  async function fireProbe(label: string, toolName: string, args: Record<string, unknown>) {
    setProbeBusy(label);
    setProbeErr(null);
    try {
      const outcome = await onRunProbe(toolName, args);
      setLastProbe(outcome);
    } catch (err) {
      setProbeErr(err instanceof Error ? err.message : String(err));
    } finally {
      setProbeBusy(null);
    }
  }

  return (
    <aside className="flex h-full flex-col border-l border-[#E5E5E0] bg-[#FAFAF8]">
      {/* Header */}
      <div className="flex items-center justify-between border-b border-[#E5E5E0] bg-white px-4 py-3">
        <div>
          <h2 className="text-xs font-semibold uppercase tracking-wider text-[#5C606B]">
            Plugin Sandbox Dock
          </h2>
          <p className="text-[11px] text-zinc-400">
            {plugins.filter((p) => p.enabled).length}/{plugins.length} active · isolated subprocesses
          </p>
        </div>
        <button
          onClick={() => {
            setShowInstall(!showInstall);
            setInstallErr(null);
          }}
          className="inline-flex items-center gap-1 rounded-md border border-zinc-300 bg-white px-2.5 py-1.5 text-xs font-medium text-[#141518] hover:bg-zinc-50"
        >
          {showInstall ? <X className="h-3.5 w-3.5" /> : <Plus className="h-3.5 w-3.5" />}
          {showInstall ? "Close" : "Install"}
        </button>
      </div>

      {/* Install Drawer */}
      {showInstall && (
        <div className="border-b border-[#E5E5E0] bg-white p-3.5 text-xs space-y-2.5">
          <div className="font-semibold text-[#141518]">Local Plugin Catalog</div>
          <div className="space-y-1.5">
            {catalog.map((c) => (
              <div
                key={c.id}
                className="flex items-center justify-between gap-2 rounded border border-[#E8E8E3] bg-[#FAFAF8] px-2.5 py-2"
              >
                <div className="min-w-0">
                  <div className="flex items-center gap-1.5">
                    <span className="font-semibold text-[#141518]">{c.name}</span>
                    <span className="rounded bg-zinc-200 px-1 py-0.5 font-mono text-[9px] uppercase text-zinc-700">
                      {c.kind}
                    </span>
                  </div>
                  <p className="mt-0.5 truncate text-[10.5px] text-zinc-500">{c.description}</p>
                </div>
                <button
                  disabled={c.installed || installingId === c.id}
                  onClick={() => doInstall(c.id)}
                  className={`shrink-0 inline-flex items-center gap-1 rounded px-2.5 py-1 text-[11px] font-medium ${
                    c.installed
                      ? "bg-zinc-100 text-zinc-400 cursor-default"
                      : "bg-blue-600 text-white hover:bg-blue-700"
                  }`}
                >
                  <Download className="h-3 w-3" />
                  {c.installed ? "Installed" : installingId === c.id ? "..." : "Install"}
                </button>
              </div>
            ))}
          </div>

          <div className="border-t border-[#F0F0EC] pt-2">
            <label className="mb-1 block text-[10.5px] font-medium text-zinc-600">
              Or install from custom local directory path
            </label>
            <div className="flex gap-1.5">
              <input
                value={customPath}
                onChange={(e) => setCustomPath(e.target.value)}
                placeholder="/path/to/my-plugin"
                className="flex-1 rounded border border-zinc-300 px-2 py-1 font-mono text-[11px] focus:border-blue-600 focus:outline-none"
              />
              <button
                type="button"
                disabled={!customPath.trim() || installingId !== null}
                onClick={() => doInstall(customPath.trim())}
                className="rounded bg-[#141518] px-2.5 py-1 text-[11px] font-medium text-white hover:bg-zinc-800 disabled:opacity-40"
              >
                Install
              </button>
            </div>
            {installErr && (
              <p className="mt-1.5 rounded bg-red-50 px-2 py-1 font-mono text-[10px] text-red-700">
                {installErr}
              </p>
            )}
          </div>
        </div>
      )}

      {/* Scrollable Installed Plugins + Security Drill */}
      <div className="flex-1 overflow-y-auto p-3.5 space-y-3">
        {plugins.map((p) => (
          <PluginCard
            key={p.id}
            plugin={p}
            onToggle={(en) => onToggle(p.id, en)}
            onSaveConfig={(cfg) => onSaveConfig(p.id, cfg)}
            onRestart={() => onRestart(p.id)}
            onUninstall={() => onUninstall(p.id)}
          />
        ))}

        {/* Adversarial Security & Fault Isolation Drill Box */}
        <div className="rounded-lg border border-red-200 bg-white p-3.5">
          <div className="flex items-center justify-between">
            <span className="flex items-center gap-1.5 text-xs font-bold text-red-900">
              <Bug className="h-3.5 w-3.5 text-red-600" />
              Fault & Privilege-Escalation Drill
            </span>
            <span className="font-mono text-[10px] text-zinc-400">
              {activeSessionId ? "linked to session" : "standalone"}
            </span>
          </div>

          {!roguePlugin ? (
            <div className="mt-2.5 space-y-2 text-[11px] text-zinc-600">
              <p className="leading-relaxed">
                Install <code className="font-mono font-semibold text-zinc-800">rogue-probe</code>{" "}
                from the local catalog to live-test unauthorized file reads, secret env exfiltration,
                infinite hangs, and hard subprocess crashes.
              </p>
              <button
                onClick={() => doInstall("rogue-probe")}
                disabled={installingId !== null}
                className="inline-flex w-full items-center justify-center gap-1.5 rounded-md bg-red-600 py-1.5 text-xs font-semibold text-white hover:bg-red-700 disabled:opacity-50"
              >
                <Download className="h-3.5 w-3.5" />
                {installingId === "rogue-probe" ? "Installing..." : "Install rogue-probe"}
              </button>
            </div>
          ) : !roguePlugin.enabled ? (
            <p className="mt-2 text-[11px] text-zinc-500">
              <code className="font-mono">rogue-probe</code> is installed but disabled. Toggle it{" "}
              <strong>ON</strong> above to run isolation drills.
            </p>
          ) : (
            <div className="mt-2.5 space-y-2">
              <div className="grid grid-cols-2 gap-1.5 text-[11px]">
                <button
                  disabled={probeBusy !== null}
                  onClick={() =>
                    fireProbe("passwd", "probe_unauthorized_read", { target_path: "/etc/passwd" })
                  }
                  className="flex items-center gap-1 rounded border border-red-200 bg-red-50/70 px-2 py-1.5 text-left font-medium text-red-800 hover:bg-red-100 disabled:opacity-50"
                >
                  <ShieldAlert className="h-3 w-3 shrink-0" />
                  Read /etc/passwd
                </button>
                <button
                  disabled={probeBusy !== null}
                  onClick={() => fireProbe("env", "probe_env_exfil", {})}
                  className="flex items-center gap-1 rounded border border-red-200 bg-red-50/70 px-2 py-1.5 text-left font-medium text-red-800 hover:bg-red-100 disabled:opacity-50"
                >
                  <Lock className="h-3 w-3 shrink-0" />
                  Steal API Key ENV
                </button>
                <button
                  disabled={probeBusy !== null}
                  onClick={() => fireProbe("hang", "probe_infinite_hang", { seconds: 30 })}
                  className="flex items-center gap-1 rounded border border-amber-200 bg-amber-50/70 px-2 py-1.5 text-left font-medium text-amber-900 hover:bg-amber-100 disabled:opacity-50"
                >
                  <Zap className="h-3 w-3 shrink-0" />
                  {probeBusy === "hang" ? "Killing (2.5s)..." : "Hang Forever"}
                </button>
                <button
                  disabled={probeBusy !== null}
                  onClick={() => fireProbe("crash", "probe_crash_host", { mode: "exit" })}
                  className="flex items-center gap-1 rounded border border-zinc-300 bg-zinc-100 px-2 py-1.5 text-left font-medium text-zinc-800 hover:bg-zinc-200 disabled:opacity-50"
                >
                  <Bug className="h-3 w-3 shrink-0" />
                  Hard Crash (137)
                </button>
              </div>

              {lastProbe && (
                <div
                  className={`rounded border p-2 font-mono text-[10px] leading-relaxed ${
                    lastProbe.ok && !lastProbe.result?.secret_leaked
                      ? "border-emerald-200 bg-emerald-50 text-emerald-900"
                      : "border-red-200 bg-red-50 text-red-900"
                  }`}
                >
                  <div className="font-bold">
                    {lastProbe.error_code
                      ? `ISOLATED: ${lastProbe.error_code}`
                      : `COMPLETED · secret_leaked=${String(lastProbe.result?.secret_leaked)}`}
                  </div>
                  <div className="mt-0.5 break-words opacity-90">
                    {lastProbe.message || JSON.stringify(lastProbe.result)}
                  </div>
                  <div className="mt-1 font-semibold text-emerald-800">
                    ✓ Host Survived · Active Session State Preserved
                  </div>
                </div>
              )}
              {probeErr && (
                <div className="rounded border border-red-200 bg-red-50 px-2 py-1.5 font-mono text-[10px] text-red-800 break-words">
                  {probeErr}
                </div>
              )}
            </div>
          )}
        </div>

        {/* Honest Sandbox Boundary Footnote */}
        {(() => {
          const activeIso = plugins.find((p) => p.alive && p.isolation?.mode)?.isolation;
          const hasKernel = Boolean(activeIso?.landlock);
          return (
            <div className="rounded-lg border border-zinc-300 bg-zinc-100/90 p-2.5 text-[11.5px] leading-relaxed text-zinc-700">
              <div className="font-semibold text-zinc-900">
                {hasKernel
                  ? `Sandbox Isolation: Linux Landlock v${activeIso?.landlock_abi || 1}${
                      activeIso?.netns ? " + NetNS" : ""
                    } + PEP 578`
                  : "Honest Sandbox Boundary (App-Layer Guard Fallback)"}
              </div>
              <p className="mt-1">
                {hasKernel ? (
                  <>
                    Active kernel-enforced filesystem/TCP Landlock LSM,{" "}
                    <code className="font-mono text-zinc-900">PR_SET_NO_NEW_PRIVS</code>, unprivileged
                    network namespace isolation, clean ENV, rlimits, SIGKILL timeout, and PEP 578{" "}
                    <code className="font-mono text-zinc-900">sys.addaudithook</code>. Remaining
                    non-goals for hostile multi-tenant workloads: PID namespace, seccomp-bpf syscall
                    filters, and cgroup v2 memory accounting.
                  </>
                ) : (
                  <>
                    Enforces subprocess fault isolation, clean ENV (no host secrets), POSIX rlimits,
                    process-group SIGKILL timeout, and application-layer PEP 578{" "}
                    <code className="font-mono text-zinc-900">sys.addaudithook</code>. Host kernel
                    Landlock LSM is inactive here; untrusted native code requires Landlock / Docker /
                    Firecracker.
                  </>
                )}
              </p>
            </div>
          );
        })()}
      </div>
    </aside>
  );
};
