import { useState } from "react";
import { DossierLayout } from "@/components/DossierLayout";
import { CLIENT_CONFIGS, INTERVIEW_TALK_TRACK } from "@/data/projectData";
import {
  Check,
  Copy,
  Gauge,
  MessageSquareQuote,
  PlugZap,
  Terminal,
} from "lucide-react";
import { toast } from "sonner";

type ConfigTabKey = keyof typeof CLIENT_CONFIGS;

const CONCURRENCY_EVOLUTION = [
  {
    bottleneck: "单进程 PTY 读取 + JSON-RPC 序列化共用 asyncio 事件循环",
    symptom: "几十个并发会话持续高吞吐刷屏时，正则清洗与锁竞争拖慢心跳与响应",
    evolution: "将 PTY 读清洗卸载到独立 Worker 进程 / Rust sidecar，主循环仅做非阻塞路由",
  },
  {
    bottleneck: "拉取式长轮询 (terminal_read wait_ms) 带来的连接与空转开销",
    symptom: "高并发 Agent 轮询大量空闲会话导致 HTTP 请求放大",
    evolution: "利用 MCP 2025 Streamable HTTP SSE 主动推送日志事件，结合游标断点续传",
  },
  {
    bottleneck: "用户态 /proc 扫描与单机 OS 用户隔离",
    symptom: "高频进程创建/销毁存在极短非原子窗口，难以隔离不可信多租户负载",
    evolution: "升级 Linux pidfd_open/pidfd_send_signal + cgroup v2 per-session 强杀与微容器池",
  },
];

export default function InterviewPage() {
  const [configTab, setConfigTab] = useState<ConfigTabKey>("manus");
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  const activeConfig = CLIENT_CONFIGS[configTab];

  function copyContent(key: string, value: string, label: string) {
    navigator.clipboard.writeText(value).then(() => {
      setCopiedKey(key);
      toast.success(`已复制 ${label}`);
      setTimeout(() => setCopiedKey(null), 1600);
    });
  }

  function copyFullTalkTrack() {
    const full = INTERVIEW_TALK_TRACK.map(
      (sec) => `### ${sec.title} (${sec.duration})\n\n${sec.paragraphs.join("\n\n")}`
    ).join("\n\n");
    copyContent("full-talk-track", full, "完整 3 分钟面试复盘口述稿");
  }

  return (
    <DossierLayout>
      <section className="space-y-3">
        <div className="section-index">04 // CLIENT INTEGRATION &amp; INTERVIEW BRIEF</div>
        <h1 className="font-display text-2xl sm:text-3xl font-bold text-[#EDF1F5]">
          客户端接入配置、高并发演进与面试复盘口述稿
        </h1>
        <p className="text-sm text-[#8B98A5] max-w-3xl leading-relaxed">
          开箱即用的 Manus Custom MCP（Streamable HTTP）、Claude Desktop / Cursor（stdio）以及一键复现脚本配置，并附 2–3 分钟精炼技术面试口述稿。
        </p>
      </section>

      {/* Client Config Switcher */}
      <section className="mt-8 dossier-panel rounded-lg overflow-hidden">
        <div className="px-5 py-3.5 border-b border-white/[0.08] bg-[#0D1218] flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <PlugZap className="w-4 h-4 text-amber-400" />
            <h2 className="font-display font-semibold text-base text-[#EDF1F5]">
              MCP 客户端接入配置与复现命令
            </h2>
          </div>

          <div className="flex flex-wrap gap-1.5">
            {(Object.keys(CLIENT_CONFIGS) as ConfigTabKey[]).map((key) => {
              const active = configTab === key;
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => setConfigTab(key)}
                  className={`px-3 py-1 rounded font-mono text-xs border transition-colors ${
                    active
                      ? "bg-amber-500/18 border-amber-500/45 text-amber-300"
                      : "bg-[#11161C] border-white/[0.08] text-[#8B98A5] hover:text-[#EDF1F5]"
                  }`}
                >
                  {CLIENT_CONFIGS[key].label}
                </button>
              );
            })}
          </div>
        </div>

        <div className="p-5 space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-xs">
            <span className="text-[#8B98A5]">
              传输模式：<strong className="text-emerald-400">{activeConfig.transport}</strong>
            </span>
          </div>

          {/* Startup Command */}
          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 font-mono text-[11px] uppercase tracking-[0.1em] text-[#8B98A5]">
                <Terminal className="w-3.5 h-3.5 text-amber-400" />
                启动 / 运行命令
              </span>
              <button
                type="button"
                onClick={() =>
                  copyContent(
                    `cmd-${configTab}`,
                    activeConfig.startupCommand,
                    "启动命令"
                  )
                }
                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded text-xs font-mono bg-white/[0.05] hover:bg-white/[0.1] border border-white/10 text-[#D1DAE3]"
              >
                {copiedKey === `cmd-${configTab}` ? (
                  <Check className="w-3 h-3 text-emerald-400" />
                ) : (
                  <Copy className="w-3 h-3" />
                )}
                复制命令
              </button>
            </div>
            <pre className="p-3.5 rounded-md dossier-well font-mono text-xs text-amber-300 overflow-x-auto whitespace-pre-wrap break-all">
              {activeConfig.startupCommand}
            </pre>
          </div>

          {/* JSON Config or Script */}
          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <span className="font-mono text-[11px] uppercase tracking-[0.1em] text-[#8B98A5]">
                {configTab === "verify" ? "完整验收命令清单" : "客户端配置文件 (JSON)"}
              </span>
              <button
                type="button"
                onClick={() =>
                  copyContent(
                    `cfg-${configTab}`,
                    activeConfig.configJson,
                    activeConfig.label
                  )
                }
                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded text-xs font-mono bg-amber-500/15 hover:bg-amber-500/25 border border-amber-500/35 text-amber-300"
              >
                {copiedKey === `cfg-${configTab}` ? (
                  <Check className="w-3 h-3 text-emerald-400" />
                ) : (
                  <Copy className="w-3 h-3" />
                )}
                一键复制
              </button>
            </div>
            <pre className="p-4 rounded-md dossier-well font-mono text-xs text-[#EDF1F5] overflow-x-auto leading-relaxed">
              {activeConfig.configJson}
            </pre>
          </div>
        </div>
      </section>

      {/* High-Concurrency Bottlenecks & Evolution */}
      <section className="mt-10 space-y-3">
        <div className="flex items-center gap-2">
          <Gauge className="w-4 h-4 text-amber-400" />
          <h2 className="font-display text-xl font-bold text-[#EDF1F5]">
            高并发交互式会话瓶颈剖析与演进路线
          </h2>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          {CONCURRENCY_EVOLUTION.map((item, idx) => (
            <div
              key={idx}
              className="dossier-panel rounded-lg p-4 sm:p-5 flex flex-col justify-between gap-3"
            >
              <div className="space-y-2">
                <div className="font-mono text-[11px] text-amber-400">
                  BOTTLENECK 0{idx + 1}
                </div>
                <h3 className="font-display font-semibold text-sm text-[#EDF1F5]">
                  {item.bottleneck}
                </h3>
                <p className="text-xs text-[#9AA6B2] leading-relaxed">
                  {item.symptom}
                </p>
              </div>
              <div className="p-3 rounded bg-[#090C0F] border border-white/[0.07] text-xs text-emerald-300/90 leading-relaxed">
                <span className="font-mono text-[10px] uppercase text-emerald-400 block mb-1">
                  演进方案
                </span>
                {item.evolution}
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* Interview Talk Track (2–3 min) */}
      <section className="mt-10 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="section-index">2–3 MIN INTERVIEW TALK TRACK</div>
            <h2 className="font-display text-xl font-bold text-[#EDF1F5] mt-0.5 flex items-center gap-2">
              <MessageSquareQuote className="w-5 h-5 text-amber-400" />
              面试复盘口述稿（可直接照读）
            </h2>
          </div>

          <button
            type="button"
            onClick={copyFullTalkTrack}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-md bg-amber-500 hover:bg-amber-400 text-[#0B0E11] font-mono text-xs font-semibold transition-colors"
          >
            {copiedKey === "full-talk-track" ? (
              <Check className="w-3.5 h-3.5" />
            ) : (
              <Copy className="w-3.5 h-3.5" />
            )}
            复制全文口述稿
          </button>
        </div>

        <div className="space-y-4">
          {INTERVIEW_TALK_TRACK.map((sec) => (
            <article
              key={sec.id}
              className="dossier-panel rounded-lg p-5 sm:p-6 space-y-3"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 pb-2.5 border-b border-white/[0.08]">
                <h3 className="font-display font-semibold text-base text-[#EDF1F5]">
                  {sec.title}
                </h3>
                <span className="font-mono text-xs px-2.5 py-0.5 rounded bg-amber-500/12 border border-amber-500/30 text-amber-400 tabular-nums">
                  {sec.duration}
                </span>
              </div>
              <div className="space-y-3">
                {sec.paragraphs.map((p, i) => (
                  <p
                    key={i}
                    className="text-[14px] leading-[1.78] text-[#D1DAE3]"
                  >
                    {p}
                  </p>
                ))}
              </div>
            </article>
          ))}
        </div>
      </section>
    </DossierLayout>
  );
}
