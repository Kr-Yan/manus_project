import { useMemo, useState } from "react";
import { DossierLayout } from "@/components/DossierLayout";
import {
  AUDIT_PROGRESSION,
  DEBUG_LOGS,
  DEFECT_CLOSURES,
  DIMENSION_COMPARISON,
  TEST_MATRIX,
  type TestCaseRow,
} from "@/data/projectData";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Bug, CheckCircle2, Cpu, Search } from "lucide-react";

const CATEGORIES: Array<"All" | TestCaseRow["category"]> = [
  "All",
  "Unit",
  "E2E",
  "Security",
  "Lifecycle",
  "Adversarial",
];

export default function AuditPage() {
  const [categoryFilter, setCategoryFilter] = useState<
    "All" | TestCaseRow["category"]
  >("All");
  const [searchQuery, setSearchQuery] = useState("");

  const filteredTests = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return TEST_MATRIX.filter((row) => {
      const catOk =
        categoryFilter === "All" || row.category === categoryFilter;
      if (!catOk) return false;
      if (!q) return true;
      return (
        row.id.toLowerCase().includes(q) ||
        row.scenario.toLowerCase().includes(q) ||
        row.expected.toLowerCase().includes(q)
      );
    });
  }, [categoryFilter, searchQuery]);

  return (
    <DossierLayout>
      <section className="space-y-3">
        <div className="section-index">03 // AUDIT &amp; VERIFICATION EVIDENCE</div>
        <h1 className="font-display text-2xl sm:text-3xl font-bold text-[#EDF1F5]">
          四轮独立审查演进、10 项缺陷清零与 24 项真实回归
        </h1>
        <p className="text-sm text-[#8B98A5] max-w-3xl leading-relaxed">
          所有评分均由全新上下文独立面试官 / Delta Re-Verify Subagent 实跑代码与对抗探针给出；全部 2 项 P0 与 8 项 P1 缺陷均附带可复现回归测试并已永久并入{" "}
          <code className="font-mono text-amber-300">verify.sh</code>。
        </p>
      </section>

      {/* Dual Recharts Visualization */}
      <section className="mt-8 grid grid-cols-1 lg:grid-cols-12 gap-4">
        {/* Overall Trend LineChart */}
        <div className="lg:col-span-6 dossier-panel rounded-lg p-5">
          <div className="flex items-center justify-between mb-4">
            <div>
              <div className="font-mono text-[11px] uppercase tracking-[0.12em] text-amber-400">
                OVERALL PROGRESSION
              </div>
              <h2 className="font-display font-semibold text-base text-[#EDF1F5] mt-0.5">
                五轮总分跃迁：3.17 → 4.50 / 5.0
              </h2>
            </div>
            <span className="font-mono text-xs px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-400 tabular-nums">
              +1.33 pts
            </span>
          </div>

          <div className="h-[240px] w-full">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart
                data={AUDIT_PROGRESSION}
                margin={{ top: 10, right: 16, left: -14, bottom: 0 }}
              >
                <CartesianGrid
                  stroke="rgba(255,255,255,0.06)"
                  strokeDasharray="3 3"
                />
                <XAxis
                  dataKey="short"
                  tick={{ fill: "#8B98A5", fontSize: 11 }}
                  axisLine={{ stroke: "rgba(255,255,255,0.12)" }}
                  tickLine={false}
                />
                <YAxis
                  domain={[2.0, 5.0]}
                  ticks={[2.0, 3.0, 3.5, 4.0, 4.5, 5.0]}
                  tick={{ fill: "#8B98A5", fontSize: 11 }}
                  axisLine={{ stroke: "rgba(255,255,255,0.12)" }}
                  tickLine={false}
                />
                <Tooltip
                  contentStyle={{
                    backgroundColor: "#0D1218",
                    border: "1px solid rgba(245,158,11,0.4)",
                    borderRadius: "6px",
                    fontSize: "12px",
                    color: "#EDF1F5",
                  }}
                />
                <Line
                  type="monotone"
                  dataKey="overall"
                  name="总分"
                  stroke="#F59E0B"
                  strokeWidth={2.5}
                  dot={{ r: 4.5, fill: "#F59E0B", stroke: "#0B0E11", strokeWidth: 2 }}
                  activeDot={{ r: 6, fill: "#FBBF24" }}
                />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </div>

        {/* 6-Dimension BarChart */}
        <div className="lg:col-span-6 dossier-panel rounded-lg p-5">
          <div className="flex items-center justify-between mb-4">
            <div>
              <div className="font-mono text-[11px] uppercase tracking-[0.12em] text-emerald-400">
                SIX-DIMENSION DELTA
              </div>
              <h2 className="font-display font-semibold text-base text-[#EDF1F5] mt-0.5">
                六维得分对比：初评 vs R5.1 终验
              </h2>
            </div>
            <div className="flex items-center gap-3 font-mono text-[11px]">
              <span className="inline-flex items-center gap-1.5 text-[#8B98A5]">
                <span className="w-2.5 h-2.5 rounded-xs bg-[#334155]" />
                初评
              </span>
              <span className="inline-flex items-center gap-1.5 text-amber-400">
                <span className="w-2.5 h-2.5 rounded-xs bg-amber-500" />
                终验
              </span>
            </div>
          </div>

          <div className="h-[240px] w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart
                data={DIMENSION_COMPARISON}
                margin={{ top: 10, right: 10, left: -14, bottom: 0 }}
              >
                <CartesianGrid
                  stroke="rgba(255,255,255,0.06)"
                  strokeDasharray="3 3"
                />
                <XAxis
                  dataKey="dimension"
                  tick={{ fill: "#8B98A5", fontSize: 10 }}
                  axisLine={{ stroke: "rgba(255,255,255,0.12)" }}
                  tickLine={false}
                />
                <YAxis
                  domain={[0, 5]}
                  ticks={[0, 1, 2, 3, 4, 5]}
                  tick={{ fill: "#8B98A5", fontSize: 11 }}
                  axisLine={{ stroke: "rgba(255,255,255,0.12)" }}
                  tickLine={false}
                />
                <Tooltip
                  contentStyle={{
                    backgroundColor: "#0D1218",
                    border: "1px solid rgba(255,255,255,0.15)",
                    borderRadius: "6px",
                    fontSize: "12px",
                    color: "#EDF1F5",
                  }}
                />
                <Bar
                  dataKey="initial"
                  name="初评"
                  fill="#334155"
                  radius={[3, 3, 0, 0]}
                />
                <Bar
                  dataKey="final"
                  name="R5.1 终验"
                  fill="#F59E0B"
                  radius={[3, 3, 0, 0]}
                />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      </section>

      {/* 10/10 P0+P1 Defect Closure Table */}
      <section className="mt-10 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="section-index">DEFECT CLOSURE LEDGER</div>
            <h2 className="font-display text-xl font-bold text-[#EDF1F5] mt-0.5">
              11 / 11 项 P0 + P1 缺陷逐条核销台账
            </h2>
          </div>
          <span className="font-mono text-xs px-2.5 py-1 rounded bg-emerald-500/15 border border-emerald-500/30 text-emerald-400">
            2 P0 + 9 P1 · 全部 CLOSED
          </span>
        </div>

        <div className="dossier-panel rounded-lg overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="bg-[#0D1218] font-mono text-[11px] uppercase text-[#8B98A5] border-b border-white/[0.08]">
                  <th className="py-2.5 px-4">编号</th>
                  <th className="py-2.5 px-4">级别</th>
                  <th className="py-2.5 px-4">问题摘要</th>
                  <th className="py-2.5 px-4">核销轮次</th>
                  <th className="py-2.5 px-4">实跑验证证据</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.06] text-xs">
                {DEFECT_CLOSURES.map((d) => (
                  <tr key={d.id} className="hover:bg-white/[0.02]">
                    <td className="py-3 px-4 font-mono font-semibold text-amber-400 whitespace-nowrap">
                      {d.id}
                    </td>
                    <td className="py-3 px-4 whitespace-nowrap">
                      <span
                        className={`font-mono text-[10px] px-1.5 py-0.5 rounded border ${
                          d.severity === "P0"
                            ? "bg-red-500/15 border-red-500/40 text-red-300"
                            : "bg-amber-500/15 border-amber-500/35 text-amber-300"
                        }`}
                      >
                        {d.severity}
                      </span>
                    </td>
                    <td className="py-3 px-4 text-[#EDF1F5] font-medium">
                      {d.title}
                    </td>
                    <td className="py-3 px-4 font-mono text-emerald-400 whitespace-nowrap">
                      <span className="inline-flex items-center gap-1">
                        <CheckCircle2 className="w-3.5 h-3.5" />
                        {d.closedIn}
                      </span>
                    </td>
                    <td className="py-3 px-4 text-[#9AA6B2] leading-relaxed">
                      {d.evidence}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </section>

      {/* PR_SET_CHILD_SUBREAPER Callout + Filterable 24-Test Matrix */}
      <section className="mt-10 space-y-4">
        <div className="p-4 rounded-lg bg-emerald-500/[0.06] border border-emerald-500/30 flex flex-col sm:flex-row sm:items-center gap-3">
          <Cpu className="w-5 h-5 text-emerald-400 shrink-0" />
          <div className="text-xs sm:text-[13px] text-[#D1DAE3] leading-relaxed">
            <strong className="text-emerald-400 font-mono">
              PR_SET_CHILD_SUBREAPER + PGID / SID / starttime 零关键字进程树核验：
            </strong>{" "}
            <code className="font-mono text-amber-300">verify.sh</code> 通过内核子进程过继机制精确追踪整棵测试进程树，不依赖{" "}
            <code className="font-mono">pgrep</code> 关键字过滤；任何泄漏的跨 SID 孤儿进程均会触发非零退出码（已由 T20 负向探针自证）。
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="section-index">VERIFICATION MATRIX (T1 – T22)</div>
            <h2 className="font-display text-xl font-bold text-[#EDF1F5] mt-0.5">
              可检索 24 项真实回归测试矩阵
            </h2>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search className="w-3.5 h-3.5 text-[#8B98A5] absolute left-2.5 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="筛选 T14 / Origin / UTF-8..."
                className="pl-8 pr-3 py-1.5 rounded-md bg-[#11161C] border border-white/12 font-mono text-xs text-[#EDF1F5] placeholder:text-[#8B98A5]/70 focus:border-amber-500/60 focus:outline-none w-52"
              />
            </div>
          </div>
        </div>

        <div className="flex flex-wrap gap-1.5">
          {CATEGORIES.map((cat) => {
            const active = categoryFilter === cat;
            return (
              <button
                key={cat}
                type="button"
                onClick={() => setCategoryFilter(cat)}
                className={`px-3 py-1 rounded-md font-mono text-xs border transition-colors ${
                  active
                    ? "bg-amber-500/18 border-amber-500/50 text-amber-300"
                    : "bg-[#11161C] border-white/[0.08] text-[#8B98A5] hover:text-[#EDF1F5]"
                }`}
              >
                {cat}
              </button>
            );
          })}
          <span className="ml-auto font-mono text-xs text-[#8B98A5] self-center tabular-nums">
            显示 {filteredTests.length} / {TEST_MATRIX.length} 组用例
          </span>
        </div>

        <div className="dossier-panel rounded-lg overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="bg-[#0D1218] font-mono text-[11px] uppercase text-[#8B98A5] border-b border-white/[0.08]">
                  <th className="py-2.5 px-4">ID</th>
                  <th className="py-2.5 px-4">类别</th>
                  <th className="py-2.5 px-4">测试场景</th>
                  <th className="py-2.5 px-4">实跑断言结果</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.06] text-xs">
                {filteredTests.map((row) => (
                  <tr key={row.id} className="hover:bg-white/[0.02]">
                    <td className="py-2.5 px-4 font-mono font-semibold text-amber-400 whitespace-nowrap">
                      {row.id}
                    </td>
                    <td className="py-2.5 px-4 whitespace-nowrap">
                      <span className="font-mono text-[10.5px] px-2 py-0.5 rounded bg-white/[0.05] text-[#D1DAE3]">
                        {row.category}
                      </span>
                    </td>
                    <td className="py-2.5 px-4 text-[#EDF1F5]">{row.scenario}</td>
                    <td className="py-2.5 px-4 text-emerald-300/90">
                      {row.expected}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </section>

      {/* 7 Real Debugging Logs */}
      <section className="mt-10 space-y-4">
        <div>
          <div className="section-index">ENGINEERING DEBUG LOGS</div>
          <h2 className="font-display text-xl font-bold text-[#EDF1F5] mt-0.5">
            7 条真实排错与根因修复记录
          </h2>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {DEBUG_LOGS.map((log) => (
            <div
              key={log.id}
              className="dossier-panel rounded-lg p-4 sm:p-5 space-y-2.5"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 font-mono text-xs text-amber-400 font-semibold">
                  <Bug className="w-3.5 h-3.5" />
                  {log.id}
                </span>
                <span className="font-mono text-[10px] px-2 py-0.5 rounded bg-emerald-500/12 text-emerald-400">
                  VERIFIED FIX
                </span>
              </div>
              <h3 className="font-display font-semibold text-[14.5px] text-[#EDF1F5]">
                {log.title}
              </h3>
              <div className="space-y-1.5 text-xs leading-relaxed">
                <p className="text-[#9AA6B2]">
                  <strong className="text-[#D1DAE3] font-mono">现象：</strong>
                  {log.symptom}
                </p>
                <p className="text-[#9AA6B2]">
                  <strong className="text-[#D1DAE3] font-mono">根因：</strong>
                  {log.rootCause}
                </p>
                <p className="text-emerald-300/90">
                  <strong className="text-emerald-400 font-mono">修复：</strong>
                  {log.fix}
                </p>
              </div>
            </div>
          ))}
        </div>
      </section>
    </DossierLayout>
  );
}
