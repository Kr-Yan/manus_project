import { useState } from "react";
import { DossierLayout } from "@/components/DossierLayout";
import { ERROR_CONTRACT_PROBES, MCP_TOOLS } from "@/data/projectData";
import { SPECIAL_KEYS } from "@/lib/ptySimulator";
import {
  Check,
  CheckCircle2,
  Copy,
  Database,
  FileJson,
  Keyboard,
  ShieldAlert,
} from "lucide-react";
import { toast } from "sonner";

export default function ToolsPage() {
  const [selectedToolName, setSelectedToolName] = useState(MCP_TOOLS[0].name);
  const [schemaTab, setSchemaTab] = useState<"schema" | "sample">("schema");
  const [selectedProbeId, setSelectedProbeId] = useState(
    ERROR_CONTRACT_PROBES[0].id
  );
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const activeTool =
    MCP_TOOLS.find((t) => t.name === selectedToolName) ?? MCP_TOOLS[0];
  const activeProbe =
    ERROR_CONTRACT_PROBES.find((p) => p.id === selectedProbeId) ??
    ERROR_CONTRACT_PROBES[0];

  function copyText(id: string, text: string, label: string) {
    navigator.clipboard.writeText(text).then(() => {
      setCopiedId(id);
      toast.success(`已复制 ${label}`);
      setTimeout(() => setCopiedId(null), 1600);
    });
  }

  return (
    <DossierLayout>
      <section className="space-y-3">
        <div className="section-index">02 // MCP PROTOCOL CONTRACT</div>
        <h1 className="font-display text-2xl sm:text-3xl font-bold text-[#EDF1F5]">
          8 工具 JSON Schema 与统一四字段错误契约
        </h1>
        <p className="text-sm text-[#8B98A5] max-w-3xl leading-relaxed">
          所有参数数值上下界、字符串长度与 18 项按键枚举均直接声明于{" "}
          <code className="font-mono text-amber-300">tools/list</code> 返回的真实{" "}
          <code className="font-mono text-amber-300">input_schema</code> 中；任何 Pydantic 校验错误、未知工具或业务异常均由{" "}
          <code className="font-mono text-amber-300">TerminalMCPServer</code>{" "}
          单一出口收敛为 <code className="font-mono text-emerald-400">is_error=true</code> + 四字段 JSON 信封。
        </p>
      </section>

      {/* Master-Detail 8 MCP Tools Explorer */}
      <section className="mt-8 grid grid-cols-1 lg:grid-cols-12 gap-4">
        {/* Left List */}
        <div className="lg:col-span-4 space-y-2">
          <div className="font-mono text-[11px] uppercase tracking-[0.12em] text-[#8B98A5] px-1">
            MCP Tools ({MCP_TOOLS.length})
          </div>
          {MCP_TOOLS.map((tool) => {
            const active = tool.name === activeTool.name;
            return (
              <button
                key={tool.name}
                type="button"
                onClick={() => setSelectedToolName(tool.name)}
                className={`w-full text-left px-3.5 py-3 rounded-md border transition-colors ${
                  active
                    ? "bg-[#161E27] border-amber-500/50 text-[#EDF1F5]"
                    : "bg-[#11161C] border-white/[0.08] text-[#9AA6B2] hover:border-white/20 hover:text-[#EDF1F5]"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-xs font-semibold truncate">
                    {tool.name}
                  </span>
                  <span
                    className={`font-mono text-[10px] px-1.5 py-0.5 rounded shrink-0 ${
                      active
                        ? "bg-amber-500/15 text-amber-400"
                        : "bg-white/[0.04] text-[#8B98A5]"
                    }`}
                  >
                    {tool.category}
                  </span>
                </div>
                <p className="mt-1 text-[11.5px] text-[#8B98A5] line-clamp-2 leading-snug">
                  {tool.summary}
                </p>
              </button>
            );
          })}

          {/* Read-Only Resource Callout */}
          <div className="p-3.5 rounded-md bg-[#0D131A] border border-emerald-500/25 space-y-1.5">
            <div className="flex items-center gap-1.5 font-mono text-xs text-emerald-400 font-semibold">
              <Database className="w-3.5 h-3.5" />
              Resource: terminal://sessions
            </div>
            <p className="text-[11.5px] text-[#9AA6B2] leading-relaxed">
              只读 MCP 资源，返回当前所有活跃与关闭保留会话的 JSON 快照（含状态、配额、游标总字节、PID/PGID）。
            </p>
          </div>
        </div>

        {/* Right Detail Panel */}
        <div className="lg:col-span-8 dossier-panel rounded-lg p-5 sm:p-6 space-y-5">
          <div className="flex flex-wrap items-start justify-between gap-3 pb-4 border-b border-white/[0.08]">
            <div>
              <div className="inline-flex items-center gap-2">
                <h2 className="font-mono text-base sm:text-lg font-bold text-amber-400">
                  {activeTool.name}
                </h2>
                <span className="font-mono text-[10px] px-2 py-0.5 rounded bg-white/[0.06] text-[#D1DAE3]">
                  {activeTool.category}
                </span>
              </div>
              <p className="mt-1.5 text-[13.5px] text-[#D1DAE3] leading-relaxed">
                {activeTool.summary}
              </p>
            </div>
          </div>

          {/* Parameter Table */}
          <div className="space-y-2.5">
            <div className="font-mono text-[11px] uppercase tracking-[0.12em] text-[#8B98A5]">
              参数声明与硬上下界
            </div>
            {activeTool.params.length === 0 ? (
              <div className="p-3 rounded dossier-well font-mono text-xs text-[#8B98A5]">
                无参数（支持零参直接调用，返回活跃配额与全部会话列表）。
              </div>
            ) : (
              <div className="overflow-x-auto rounded-md border border-white/[0.08]">
                <table className="w-full text-left border-collapse">
                  <thead>
                    <tr className="bg-[#0D1218] font-mono text-[10.5px] uppercase text-[#8B98A5] border-b border-white/[0.08]">
                      <th className="py-2 px-3">参数</th>
                      <th className="py-2 px-3">类型</th>
                      <th className="py-2 px-3">Schema 约束 / 默认值</th>
                      <th className="py-2 px-3">说明</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-white/[0.06] text-xs">
                    {activeTool.params.map((p) => (
                      <tr key={p.name} className="hover:bg-white/[0.02]">
                        <td className="py-2.5 px-3 font-mono font-semibold text-[#EDF1F5] whitespace-nowrap">
                          {p.name}
                          {p.required && (
                            <span className="ml-1 text-amber-400">*</span>
                          )}
                        </td>
                        <td className="py-2.5 px-3 font-mono text-[11px] text-emerald-300/90 whitespace-nowrap">
                          {p.type}
                        </td>
                        <td className="py-2.5 px-3 font-mono text-[11px] text-amber-300/90">
                          <div>{p.bounds}</div>
                          <div className="text-[#8B98A5] text-[10px]">
                            default: {p.defaultValue}
                          </div>
                        </td>
                        <td className="py-2.5 px-3 text-[#B6C2CE] leading-snug">
                          {p.description}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          {/* Raw Schema / Sample Response Tabs */}
          <div className="space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="inline-flex rounded-md bg-[#090C0F] p-0.5 border border-white/[0.08]">
                <button
                  type="button"
                  onClick={() => setSchemaTab("schema")}
                  className={`inline-flex items-center gap-1.5 px-3 py-1 rounded text-xs font-mono transition-colors ${
                    schemaTab === "schema"
                      ? "bg-amber-500/20 text-amber-300"
                      : "text-[#8B98A5] hover:text-[#EDF1F5]"
                  }`}
                >
                  <FileJson className="w-3.5 h-3.5" />
                  真实 input_schema
                </button>
                <button
                  type="button"
                  onClick={() => setSchemaTab("sample")}
                  className={`px-3 py-1 rounded text-xs font-mono transition-colors ${
                    schemaTab === "sample"
                      ? "bg-emerald-500/20 text-emerald-300"
                      : "text-[#8B98A5] hover:text-[#EDF1F5]"
                  }`}
                >
                  实测成功返回样本
                </button>
              </div>
              <button
                type="button"
                onClick={() =>
                  copyText(
                    `tool-${schemaTab}`,
                    JSON.stringify(
                      schemaTab === "schema"
                        ? activeTool.rawSchema
                        : activeTool.sampleResponse,
                      null,
                      2
                    ),
                    `${activeTool.name} ${schemaTab}`
                  )
                }
                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded text-xs font-mono bg-white/[0.05] hover:bg-white/[0.1] border border-white/10 text-[#D1DAE3]"
              >
                {copiedId === `tool-${schemaTab}` ? (
                  <Check className="w-3 h-3 text-emerald-400" />
                ) : (
                  <Copy className="w-3 h-3" />
                )}
                复制 JSON
              </button>
            </div>

            <pre className="p-4 rounded-md dossier-well font-mono text-[11.5px] leading-relaxed text-[#D1DAE3] max-h-[340px] overflow-auto">
              {JSON.stringify(
                schemaTab === "schema"
                  ? activeTool.rawSchema
                  : activeTool.sampleResponse,
                null,
                2
              )}
            </pre>
          </div>
        </div>
      </section>

      {/* 18-Key Special Key Enum Rack */}
      <section className="mt-10 dossier-panel rounded-lg p-5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Keyboard className="w-4 h-4 text-amber-400" />
            <h2 className="font-display font-semibold text-base text-[#EDF1F5]">
              terminal_write · 18 项 special_key 精确枚举（Literal Schema）
            </h2>
          </div>
          <span className="font-mono text-[11px] text-[#8B98A5]">
            支持控制键、方向键与行编辑键，非枚举值在 Schema 层拦截
          </span>
        </div>
        <div className="flex flex-wrap gap-2">
          {SPECIAL_KEYS.map((key) => (
            <span
              key={key}
              className="px-2.5 py-1 rounded font-mono text-xs bg-[#090C0F] border border-white/[0.09] text-amber-300/95"
            >
              {key}
            </span>
          ))}
        </div>
      </section>

      {/* Unified 4-Field Error Contract Sandbox */}
      <section className="mt-10 dossier-panel rounded-lg overflow-hidden">
        <div className="px-5 py-4 border-b border-white/[0.08] bg-[#0D1218] flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <ShieldAlert className="w-4 h-4 text-amber-400" />
            <h2 className="font-display font-semibold text-base text-[#EDF1F5]">
              统一四字段错误契约验证沙盒（R3-1 闭环实证）
            </h2>
          </div>
          <span className="font-mono text-[11px] text-emerald-400">
            is_error=true · hint 非空 · content[0].text === structured_content
          </span>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-12 divide-y lg:divide-y-0 lg:divide-x divide-white/[0.08]">
          {/* Scenario Selector */}
          <div className="lg:col-span-5 p-4 space-y-2 bg-[#11161C]">
            <div className="font-mono text-[10.5px] uppercase tracking-[0.12em] text-[#8B98A5] px-1">
              点击触发 7 类异常探针
            </div>
            {ERROR_CONTRACT_PROBES.map((probe) => {
              const selected = probe.id === activeProbe.id;
              return (
                <button
                  key={probe.id}
                  type="button"
                  onClick={() => setSelectedProbeId(probe.id)}
                  className={`w-full text-left p-3 rounded-md border transition-colors ${
                    selected
                      ? "bg-[#18212B] border-amber-500/50"
                      : "bg-[#0B0F14] border-white/[0.07] hover:border-white/20"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-medium text-[#EDF1F5]">
                      {probe.label}
                    </span>
                    <span className="font-mono text-[10px] px-1.5 py-0.5 rounded bg-white/[0.05] text-[#8B98A5] shrink-0">
                      {probe.source}
                    </span>
                  </div>
                  <div className="mt-1 font-mono text-[11px] text-amber-400/90">
                    {probe.tool}
                  </div>
                </button>
              );
            })}
          </div>

          {/* Request & Unified Envelope Response */}
          <div className="lg:col-span-7 p-5 space-y-4 bg-[#090C0F]">
            <div>
              <div className="font-mono text-[11px] uppercase tracking-[0.12em] text-[#8B98A5] mb-1.5">
                模拟客户端错误调用
              </div>
              <pre className="p-3 rounded bg-[#11161C] border border-white/[0.08] font-mono text-xs text-amber-300 overflow-x-auto">
                {JSON.stringify(
                  { tool: activeProbe.tool, arguments: activeProbe.arguments },
                  null,
                  2
                )}
              </pre>
            </div>

            <div>
              <div className="flex flex-wrap items-center justify-between gap-2 mb-1.5">
                <span className="font-mono text-[11px] uppercase tracking-[0.12em] text-red-400">
                  TerminalMCPServer 统一错误返回
                </span>
                <div className="flex items-center gap-2 font-mono text-[10.5px] text-emerald-400">
                  <span className="inline-flex items-center gap-1">
                    <CheckCircle2 className="w-3 h-3" />
                    is_error: true
                  </span>
                  <span className="inline-flex items-center gap-1">
                    <CheckCircle2 className="w-3 h-3" />
                    text == structured
                  </span>
                </div>
              </div>
              <pre className="p-3.5 rounded bg-[#11161C] border border-red-500/25 font-mono text-xs text-[#EDF1F5] overflow-x-auto leading-relaxed">
                {activeProbe.response.text_json}
              </pre>
            </div>
          </div>
        </div>
      </section>
    </DossierLayout>
  );
}
