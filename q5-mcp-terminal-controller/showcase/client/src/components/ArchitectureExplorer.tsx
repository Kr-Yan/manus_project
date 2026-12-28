import { useState } from "react";
import {
  ARCHITECTURE_LAYERS,
  LIFECYCLE_STATES,
} from "@/data/projectData";
import { ArrowRight, CheckCircle2, FileCode, Layers, ShieldAlert } from "lucide-react";

export function ArchitectureExplorer() {
  const [activeLayerId, setActiveLayerId] = useState(ARCHITECTURE_LAYERS[0].id);
  const [activeStateId, setActiveStateId] = useState(LIFECYCLE_STATES[1].id);

  const activeLayer =
    ARCHITECTURE_LAYERS.find((l) => l.id === activeLayerId) ??
    ARCHITECTURE_LAYERS[0];
  const activeLifecycle =
    LIFECYCLE_STATES.find((s) => s.id === activeStateId) ??
    LIFECYCLE_STATES[0];

  return (
    <div className="space-y-6">
      {/* 3-Layer Architecture Selector + Inspector */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <div className="lg:col-span-5 space-y-2.5">
          {ARCHITECTURE_LAYERS.map((layer) => {
            const selected = layer.id === activeLayer.id;
            return (
              <button
                key={layer.id}
                type="button"
                onClick={() => setActiveLayerId(layer.id)}
                className={`w-full text-left p-4 rounded-lg border transition-all ${
                  selected
                    ? "bg-[#151C24] border-amber-500/50 shadow-[0_0_24px_rgba(245,158,11,0.08)]"
                    : "bg-[#11161C] border-white/[0.08] hover:border-white/20"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span
                    className={`font-mono text-xs px-2 py-0.5 rounded border ${
                      selected
                        ? "bg-amber-500/15 border-amber-500/40 text-amber-400"
                        : "bg-white/[0.03] border-white/10 text-[#8B98A5]"
                    }`}
                  >
                    {layer.index}
                  </span>
                  <span className="font-mono text-[11px] text-[#8B98A5]">
                    {layer.files.length} 个核心模块
                  </span>
                </div>
                <div className="mt-2.5 font-display font-semibold text-[15px] text-[#EDF1F5]">
                  {layer.title}
                </div>
                <div className="mt-1 font-mono text-[11px] text-[#8B98A5]">
                  {layer.subtitle}
                </div>
              </button>
            );
          })}
        </div>

        <div className="lg:col-span-7 dossier-panel rounded-lg p-5 sm:p-6 flex flex-col justify-between gap-5">
          <div>
            <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-white/[0.08]">
              <div className="flex items-center gap-2">
                <Layers className="w-4 h-4 text-amber-400" />
                <h3 className="font-display font-semibold text-base text-[#EDF1F5]">
                  {activeLayer.index} · {activeLayer.title}
                </h3>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {activeLayer.files.map((f) => (
                  <span
                    key={f}
                    className="inline-flex items-center gap-1 font-mono text-[11px] px-2 py-0.5 rounded bg-[#090C0F] border border-white/[0.08] text-[#D1DAE3]"
                  >
                    <FileCode className="w-3 h-3 text-amber-400/80" />
                    {f.replace("src/mcp_terminal/", "")}
                  </span>
                ))}
              </div>
            </div>

            <div className="mt-4 space-y-3">
              <div className="font-mono text-[11px] uppercase tracking-[0.12em] text-[#8B98A5]">
                核心职责
              </div>
              <ul className="space-y-2.5">
                {activeLayer.responsibilities.map((item, idx) => (
                  <li
                    key={idx}
                    className="flex items-start gap-2.5 text-[13.5px] leading-relaxed text-[#D1DAE3]"
                  >
                    <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0 mt-0.5" />
                    <span>{item}</span>
                  </li>
                ))}
              </ul>
            </div>
          </div>

          <div className="p-3.5 rounded-md bg-amber-500/[0.06] border border-amber-500/25 space-y-2">
            <div className="flex items-center gap-1.5 font-mono text-[11px] uppercase tracking-[0.12em] text-amber-400">
              <ShieldAlert className="w-3.5 h-3.5" />
              强工程不变量（已入回归探针）
            </div>
            <ul className="space-y-1.5">
              {activeLayer.invariants.map((inv, idx) => (
                <li
                  key={idx}
                  className="text-[12.5px] leading-relaxed text-[#EDF1F5]/90 pl-3 border-l border-amber-500/40"
                >
                  {inv}
                </li>
              ))}
            </ul>
          </div>
        </div>
      </div>

      {/* 4-Stage Session Lifecycle State Machine */}
      <div className="dossier-panel rounded-lg p-5 sm:p-6">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
          <div>
            <div className="section-index">SESSION STATE MACHINE</div>
            <h3 className="font-display font-semibold text-base text-[#EDF1F5] mt-0.5">
              PTY 会话四阶段生命周期与配额解耦
            </h3>
          </div>
          <span className="font-mono text-[11px] text-[#8B98A5]">
            点击任意状态查看 OS 资源与回收行为
          </span>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
          {LIFECYCLE_STATES.map((st, idx) => {
            const active = st.id === activeLifecycle.id;
            return (
              <div key={st.id} className="relative flex items-stretch">
                <button
                  type="button"
                  onClick={() => setActiveStateId(st.id)}
                  className={`w-full text-left p-3.5 rounded-md border transition-colors ${
                    active
                      ? "bg-[#161E27] border-amber-500/50"
                      : "bg-[#0B0F14] border-white/[0.08] hover:border-white/20"
                  }`}
                >
                  <div className="flex items-center justify-between gap-1">
                    <span className="font-mono text-[10px] text-[#8B98A5] tabular-nums">
                      STAGE 0{idx + 1}
                    </span>
                    <span
                      className={`font-mono text-[10px] px-1.5 py-0.5 rounded ${
                        active
                          ? "bg-amber-500/15 text-amber-400"
                          : "bg-white/[0.04] text-[#8B98A5]"
                      }`}
                    >
                      {st.badge}
                    </span>
                  </div>
                  <div className="mt-2 font-mono text-xs font-semibold text-[#EDF1F5] break-all">
                    {st.label}
                  </div>
                </button>
                {idx < LIFECYCLE_STATES.length - 1 && (
                  <ArrowRight className="hidden lg:block w-3.5 h-3.5 text-[#8B98A5]/50 absolute -right-2.5 top-1/2 -translate-y-1/2 z-10" />
                )}
              </div>
            );
          })}
        </div>

        <div className="mt-4 p-4 rounded-md dossier-well grid grid-cols-1 md:grid-cols-12 gap-4">
          <div className="md:col-span-7">
            <div className="font-mono text-[11px] uppercase tracking-[0.12em] text-amber-400">
              {activeLifecycle.label} · 行为语义
            </div>
            <p className="mt-1.5 text-[13.5px] leading-relaxed text-[#D1DAE3]">
              {activeLifecycle.description}
            </p>
          </div>
          <div className="md:col-span-5 md:border-l md:border-white/[0.08] md:pl-4">
            <div className="font-mono text-[11px] uppercase tracking-[0.12em] text-emerald-400">
              OS 资源与进程树状态
            </div>
            <p className="mt-1.5 text-[13px] leading-relaxed text-[#8B98A5]">
              {activeLifecycle.osResourceState}
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}
