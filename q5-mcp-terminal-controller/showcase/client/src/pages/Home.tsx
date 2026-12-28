import { Link } from "wouter";
import { DossierLayout } from "@/components/DossierLayout";
import { ArchitectureExplorer } from "@/components/ArchitectureExplorer";
import { PtyPlayground } from "@/components/PtyPlayground";
import {
  AUDIT_PROGRESSION,
  BOUNDARY_MATRIX,
  HERO_METRICS,
} from "@/data/projectData";
import {
  ArrowUpRight,
  CheckCircle2,
  Shield,
  ShieldOff,
  Sparkles,
} from "lucide-react";

export default function Home() {
  return (
    <DossierLayout>
      {/* Hero Section */}
      <section className="space-y-6">
        <div className="flex flex-wrap items-center gap-2 font-mono text-[11px]">
          <span className="px-2.5 py-0.5 rounded bg-amber-500/15 border border-amber-500/35 text-amber-400">
            WAVE 1 · Q5 ENGINEERING DOSSIER
          </span>
          <span className="px-2.5 py-0.5 rounded bg-white/[0.04] border border-white/10 text-[#8B98A5]">
            Python 3.12 · Official MCP 2.x SDK
          </span>
          <span className="px-2.5 py-0.5 rounded bg-emerald-500/12 border border-emerald-500/30 text-emerald-400">
            stdio + Auth Streamable HTTP
          </span>
        </div>

        <div className="max-w-3xl space-y-3.5">
          <h1 className="font-display text-3xl sm:text-[2.45rem] font-bold tracking-tight text-[#EDF1F5] leading-[1.14]">
            MCP Server 终端控制器
            <span className="block text-lg sm:text-xl font-normal text-[#8B98A5] mt-2">
              为 AI Agent 打造的持久 POSIX PTY 终端引擎——而非脆弱的单次 Shell 包装
            </span>
          </h1>
          <p className="text-[14.5px] leading-relaxed text-[#B6C2CE]">
            支持交互式 Shell、Python REPL、<code className="font-mono text-amber-300">y/n</code> 确认提示、流式增量游标读取、有界{" "}
            <code className="font-mono text-amber-300">1 MiB</code> Ring Buffer 防 OOM、Linux{" "}
            <code className="font-mono text-amber-300">pidfd</code> 原子发信与三容器解耦清理。经五轮全新上下文独立审查从{" "}
            <strong className="text-[#EDF1F5] font-mono">3.17</strong> 迭代至{" "}
            <strong className="text-amber-400 font-mono">4.50 / 5.0</strong>（D1–D6 全 4.5），27 项真实回归全绿零泄漏后正式冻结。
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3 pt-1">
          <Link
            href="/tools"
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-md bg-amber-500 hover:bg-amber-400 text-[#0B0E11] font-mono text-xs font-semibold transition-colors"
          >
            浏览 8 工具 JSON Schema 与错误契约
            <ArrowUpRight className="w-3.5 h-3.5" />
          </Link>
          <Link
            href="/audit"
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-md bg-[#141A21] hover:bg-[#1B242E] border border-white/12 text-[#EDF1F5] font-mono text-xs transition-colors"
          >
            查看五轮复评与 27 项验证矩阵
            <ArrowUpRight className="w-3.5 h-3.5 text-amber-400" />
          </Link>
          <Link
            href="/interview"
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-md bg-[#141A21] hover:bg-[#1B242E] border border-white/12 text-[#D1DAE3] font-mono text-xs transition-colors"
          >
            Manus 接入配置与面试口述稿
          </Link>
        </div>

        {/* KPI Strip */}
        <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3 pt-2">
          {HERO_METRICS.map((m) => (
            <div
              key={m.label}
              className="dossier-panel rounded-lg p-4 flex flex-col justify-between"
            >
              <div className="font-mono text-[11px] uppercase tracking-[0.1em] text-[#8B98A5]">
                {m.label}
              </div>
              <div
                className={`mt-2 font-display text-2xl font-bold tabular-nums ${
                  m.tone === "amber"
                    ? "text-amber-400"
                    : m.tone === "emerald"
                      ? "text-emerald-400"
                      : "text-[#EDF1F5]"
                }`}
              >
                {m.value}
              </div>
              <div className="mt-1.5 text-xs text-[#8B98A5] leading-snug">
                {m.sublabel}
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* Section 01: Architecture & Lifecycle */}
      <section className="mt-14 space-y-4">
        <div className="flex flex-wrap items-end justify-between gap-2">
          <div>
            <div className="section-index">01 // ARCHITECTURE &amp; LIFECYCLE</div>
            <h2 className="font-display text-xl sm:text-2xl font-bold text-[#EDF1F5] mt-1">
              三层系统架构与会话状态机
            </h2>
          </div>
          <span className="font-mono text-xs text-[#8B98A5]">
            单一职责分层 · 强制不变量左移
          </span>
        </div>
        <ArchitectureExplorer />
      </section>

      {/* Section 02: Interactive PTY & Ring Buffer Simulator */}
      <section className="mt-14 space-y-4">
        <div className="flex flex-wrap items-end justify-between gap-2">
          <div>
            <div className="section-index">02 // LIVE MONOTONIC CURSOR SANDBOX</div>
            <h2 className="font-display text-xl sm:text-2xl font-bold text-[#EDF1F5] mt-1">
              有界 Ring Buffer 与单调游标交互演练
            </h2>
          </div>
          <span className="font-mono text-xs text-[#8B98A5]">
            浏览器内实时模拟 512B 环形缓冲、ANSI/CR 折叠与显式游标隔离
          </span>
        </div>
        <PtyPlayground />
      </section>

      {/* Section 03: Honest Security Boundaries vs Non-Goals */}
      <section className="mt-14 space-y-4">
        <div>
          <div className="section-index">03 // HONEST BOUNDARIES &amp; NON-GOALS</div>
          <h2 className="font-display text-xl sm:text-2xl font-bold text-[#EDF1F5] mt-1">
            诚实工程边界对照：已落实能力 vs 明确 Non-Goals
          </h2>
          <p className="mt-1.5 text-sm text-[#8B98A5] max-w-3xl">
            本系统定位于<strong className="text-[#EDF1F5]">可信单用户应用层终端控制器</strong>，刻意不做易绕过的正则命令黑名单，也不冒充内核容器隔离；以下是四项核心边界的诚实声明与生产演进路径。
          </p>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {BOUNDARY_MATRIX.map((b) => (
            <div
              key={b.area}
              className="dossier-panel rounded-lg p-5 flex flex-col justify-between gap-4"
            >
              <div className="space-y-3">
                <div className="flex items-center justify-between gap-2 pb-2.5 border-b border-white/[0.08]">
                  <h3 className="font-display font-semibold text-[15px] text-[#EDF1F5]">
                    {b.area}
                  </h3>
                  <Shield className="w-4 h-4 text-amber-400 shrink-0" />
                </div>

                <div className="space-y-1.5">
                  <div className="inline-flex items-center gap-1.5 font-mono text-[11px] text-emerald-400">
                    <CheckCircle2 className="w-3.5 h-3.5" />
                    当前已落实硬边界
                  </div>
                  <p className="text-[13px] leading-relaxed text-[#D1DAE3]">
                    {b.enforcedNow}
                  </p>
                </div>

                <div className="space-y-1.5">
                  <div className="inline-flex items-center gap-1.5 font-mono text-[11px] text-amber-400">
                    <ShieldOff className="w-3.5 h-3.5" />
                    诚实局限 / Non-Goal
                  </div>
                  <p className="text-[13px] leading-relaxed text-[#9AA6B2]">
                    {b.honestLimit}
                  </p>
                </div>
              </div>

              <div className="p-3 rounded bg-[#090C0F] border border-white/[0.07]">
                <div className="inline-flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-[0.12em] text-[#8B98A5]">
                  <Sparkles className="w-3 h-3 text-amber-400" />
                  生产演进路径
                </div>
                <p className="mt-1 text-xs leading-relaxed text-[#D1DAE3]">
                  {b.productionPath}
                </p>
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* Section 04: Compact 4-Round Audit Strip */}
      <section className="mt-14 dossier-panel rounded-lg p-5 sm:p-6">
        <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
          <div>
            <div className="section-index">04 // INDEPENDENT AUDIT TRAJECTORY</div>
            <h2 className="font-display text-lg sm:text-xl font-bold text-[#EDF1F5] mt-0.5">
              五轮全新上下文独立审查演进：3.17 → 4.50 / 5.0
            </h2>
          </div>
          <Link
            href="/audit"
            className="inline-flex items-center gap-1 font-mono text-xs text-amber-400 hover:text-amber-300"
          >
            打开完整图表与 27 项验证证据
            <ArrowUpRight className="w-3.5 h-3.5" />
          </Link>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6 gap-2.5">
          {AUDIT_PROGRESSION.map((pt, idx) => {
            const isFinal = idx === AUDIT_PROGRESSION.length - 1;
            return (
              <div
                key={pt.round}
                className={`p-3.5 rounded-md border ${
                  isFinal
                    ? "bg-amber-500/[0.09] border-amber-500/45"
                    : "bg-[#0B0F14] border-white/[0.07]"
                }`}
              >
                <div className="flex items-center justify-between font-mono text-[11px]">
                  <span className={isFinal ? "text-amber-400 font-semibold" : "text-[#8B98A5]"}>
                    {pt.short}
                  </span>
                  <span
                    className={`font-bold tabular-nums ${
                      isFinal ? "text-amber-400" : "text-[#EDF1F5]"
                    }`}
                  >
                    {pt.overall.toFixed(2)}
                  </span>
                </div>
                <p className="mt-2 text-[11.5px] leading-relaxed text-[#9AA6B2]">
                  {pt.milestone}
                </p>
              </div>
            );
          })}
        </div>
      </section>
    </DossierLayout>
  );
}
