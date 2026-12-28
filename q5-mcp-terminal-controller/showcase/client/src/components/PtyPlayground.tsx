import { useState } from "react";
import {
  buildUnifiedError,
  createInitialSimSession,
  readFromRingBuffer,
  runSimCommand,
  sanitizeTerminalOutput,
  sendSimSpecialKey,
  type SimSessionState,
} from "@/lib/ptySimulator";
import {
  AlertTriangle,
  Play,
  RotateCcw,
  SlidersHorizontal,
  TerminalSquare,
} from "lucide-react";

const PRESETS = [
  { label: "Python REPL", cmd: "python3 -q", desc: "进入交互式 >>> 提示符" },
  { label: "计算 21 * 2", cmd: "print('REPL_SUM=', 21 * 2)", desc: "在 REPL 内执行表达式" },
  { label: "y/n 确认", cmd: "deploy-confirm", desc: "触发交互式确认提示" },
  { label: "ANSI/CR 进度条", cmd: "progress-demo", desc: "验证 10%→55%→100% 折叠" },
  { label: "400K 洪峰压测", cmd: "flood-buffer", desc: "撑满 512B 环形缓冲触发 truncated" },
  { label: "长任务 sleep 60", cmd: "sleep 60", desc: "前台阻塞后用 CTRL_C 中断" },
];

export function PtyPlayground() {
  const [session, setSession] = useState<SimSessionState>(() =>
    createInitialSimSession()
  );
  const [commandInput, setCommandInput] = useState("pwd");
  const [stripAnsi, setStripAnsi] = useState(true);
  const [probeCursor, setProbeCursor] = useState("0");

  const buf = session.buffer;
  const usedBytes = buf.data.length;
  const fillPct = Math.min(100, Math.round((usedBytes / buf.capacityBytes) * 100));
  const evictedTotal = buf.startOffset;

  function handleRun(cmd: string) {
    if (!cmd.trim()) return;
    setSession((prev) => runSimCommand(prev, cmd, stripAnsi));
  }

  function handleKey(key: "CTRL_C" | "CTRL_D") {
    setSession((prev) => sendSimSpecialKey(prev, key, stripAnsi));
  }

  function handleManualCursorRead() {
    const parsed = Number(probeCursor);
    if (!Number.isInteger(parsed)) {
      const err = buildUnifiedError(
        "INVALID_ARGUMENT",
        `cursor must be a non-negative integer, got '${probeCursor}'.`,
        "Pass cursor=0 to replay from the oldest available offset or omit cursor to use the session default cursor.",
        ["cursor"]
      );
      setSession((prev) => ({
        ...prev,
        lastJsonResponse: err.structured_content,
      }));
      return;
    }

    try {
      const result = readFromRingBuffer(buf, parsed, 256, stripAnsi);
      // Mirrors P1-3 invariant: explicit cursor read does NOT mutate lastReadCursor!
      setSession((prev) => ({
        ...prev,
        lastJsonResponse: {
          ok: true,
          tool: "terminal_read (explicit cursor — does NOT advance default cursor)",
          session_id: prev.sessionId,
          requested_cursor: parsed,
          default_cursor_preserved: prev.lastReadCursor,
          start_cursor: result.startCursor,
          next_cursor: result.nextCursor,
          truncated: result.truncated,
          dropped_bytes: result.droppedBytes,
          has_more: result.hasMore,
          output_preview: result.output.slice(0, 160),
        },
      }));
    } catch (e) {
      const code = e instanceof Error ? e.message : "INVALID_ARGUMENT";
      const err =
        code === "INVALID_CURSOR_FUTURE"
          ? buildUnifiedError(
              "INVALID_ARGUMENT",
              `Requested cursor ${parsed} exceeds total_bytes (${buf.endOffset}).`,
              `Pass a cursor <= ${buf.endOffset}, or omit cursor to continue from lastReadCursor (${session.lastReadCursor}).`,
              ["cursor"]
            )
          : buildUnifiedError(
              "INVALID_ARGUMENT",
              `Requested cursor ${parsed} must be >= 0.`,
              "Pass a non-negative byte offset.",
              ["cursor"]
            );
      setSession((prev) => ({
        ...prev,
        lastJsonResponse: err.structured_content,
      }));
    }
  }

  function handleReset() {
    setSession(createInitialSimSession());
    setCommandInput("pwd");
    setProbeCursor("0");
  }

  const displayTerminal = sanitizeTerminalOutput(buf.data, stripAnsi);

  return (
    <div className="dossier-panel rounded-lg overflow-hidden">
      {/* Header Telemetry Bar */}
      <div className="px-5 py-3.5 border-b border-white/[0.08] bg-[#0D1218] flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <TerminalSquare className="w-4 h-4 text-amber-400" />
          <span className="font-display font-semibold text-sm text-[#EDF1F5]">
            交互式 PTY + 512B 有界 Ring Buffer 游标沙盒
          </span>
          <span className="font-mono text-[11px] px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-400 border border-emerald-500/30">
            mode: {session.mode}
          </span>
        </div>

        <div className="flex items-center gap-3">
          <label className="inline-flex items-center gap-2 text-xs font-mono text-[#D1DAE3] cursor-pointer select-none">
            <input
              type="checkbox"
              checked={stripAnsi}
              onChange={(e) => setStripAnsi(e.target.checked)}
              className="accent-amber-500 rounded"
            />
            strip_ansi={String(stripAnsi)}
          </label>
          <button
            type="button"
            onClick={handleReset}
            className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded text-xs font-mono bg-white/[0.04] hover:bg-white/[0.09] border border-white/10 text-[#D1DAE3] transition-colors"
          >
            <RotateCcw className="w-3 h-3" />
            重置会话
          </button>
        </div>
      </div>

      {/* Ring Buffer Visual Oscilloscope Gauge */}
      <div className="px-5 py-4 border-b border-white/[0.08] bg-[#0A0E12] space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[11px] tabular-nums">
          <div className="flex flex-wrap items-center gap-4">
            <span className="text-[#8B98A5]">
              start_offset:{" "}
              <strong className="text-[#EDF1F5]">{buf.startOffset}</strong>
            </span>
            <span className="text-[#8B98A5]">
              total_bytes:{" "}
              <strong className="text-amber-400">{buf.endOffset}</strong>
            </span>
            <span className="text-[#8B98A5]">
              last_read_cursor:{" "}
              <strong className="text-emerald-400">{session.lastReadCursor}</strong>
            </span>
            <span className="text-[#8B98A5]">
              evicted_total:{" "}
              <strong
                className={
                  evictedTotal > 0 ? "text-amber-400" : "text-[#8B98A5]"
                }
              >
                {evictedTotal} B
              </strong>
            </span>
          </div>
          <span className="text-[#8B98A5]">
            Ring Usage: {usedBytes} / {buf.capacityBytes} B ({fillPct}%)
          </span>
        </div>

        <div className="h-2.5 w-full rounded bg-[#161D24] overflow-hidden border border-white/[0.06] flex">
          {evictedTotal > 0 && (
            <div
              className="h-full bg-amber-500/35 border-r border-amber-400"
              style={{
                width: `${Math.min(35, Math.round((evictedTotal / Math.max(buf.endOffset, 1)) * 100))}%`,
              }}
              title={`已淘汰最旧字节: ${evictedTotal} B`}
            />
          )}
          <div
            className="h-full bg-gradient-to-r from-amber-500 to-emerald-400 transition-all duration-300"
            style={{ width: `${fillPct}%` }}
          />
        </div>

        {evictedTotal > 0 && (
          <div className="flex items-center gap-2 text-xs font-mono text-amber-300/90">
            <AlertTriangle className="w-3.5 h-3.5 shrink-0 text-amber-400" />
            <span>
              环形缓冲已发生溢出淘汰（最旧 {evictedTotal} 字节已释放，内存恒定 ≤ 512 B）。现在尝试在下方输入{" "}
              <code className="px-1 py-0.5 rounded bg-amber-500/15">cursor=0</code>{" "}
              读取，可实时观察 <code className="text-amber-400">truncated=true</code> 与精确{" "}
              <code className="text-amber-400">dropped_bytes</code>。
            </span>
          </div>
        )}
      </div>

      {/* Preset Action Ribbon */}
      <div className="px-5 py-3 border-b border-white/[0.08] bg-[#11161C] flex flex-wrap items-center gap-2">
        <span className="font-mono text-[10px] uppercase tracking-[0.14em] text-[#8B98A5] mr-1">
          快捷场景
        </span>
        {PRESETS.map((p) => (
          <button
            key={p.cmd}
            type="button"
            title={p.desc}
            onClick={() => handleRun(p.cmd)}
            className="px-2.5 py-1 rounded text-xs font-mono bg-[#18202A] hover:bg-amber-500/15 hover:border-amber-500/40 hover:text-amber-300 border border-white/[0.08] text-[#D1DAE3] transition-colors"
          >
            {p.label}
          </button>
        ))}
        <div className="flex items-center gap-1.5 ml-auto">
          <button
            type="button"
            onClick={() => handleKey("CTRL_C")}
            className="px-2.5 py-1 rounded text-xs font-mono bg-red-500/12 hover:bg-red-500/20 border border-red-500/35 text-red-300 transition-colors"
          >
            CTRL_C (0x03)
          </button>
          <button
            type="button"
            onClick={() => handleKey("CTRL_D")}
            className="px-2.5 py-1 rounded text-xs font-mono bg-white/[0.05] hover:bg-white/[0.1] border border-white/15 text-[#D1DAE3] transition-colors"
          >
            CTRL_D (0x04)
          </button>
        </div>
      </div>

      {/* Dual Pane: PTY Viewport + JSON Tool Response */}
      <div className="grid grid-cols-1 lg:grid-cols-12 divide-y lg:divide-y-0 lg:divide-x divide-white/[0.08]">
        {/* Left: PTY Window + Command Input */}
        <div className="lg:col-span-7 flex flex-col bg-[#080B0E]">
          <div className="px-4 py-2 border-b border-white/[0.06] flex items-center justify-between font-mono text-[11px] text-[#8B98A5]">
            <span>RING BUFFER VIEWPORT · cwd={session.cwd}</span>
            <span>session={session.sessionId}</span>
          </div>
          <pre className="p-4 font-mono text-xs leading-relaxed text-[#E2E8F0] min-h-[230px] max-h-[290px] overflow-auto whitespace-pre-wrap break-all">
            {displayTerminal}
          </pre>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              handleRun(commandInput);
            }}
            className="p-3 border-t border-white/[0.08] bg-[#0D1218] flex items-center gap-2"
          >
            <span className="font-mono text-xs text-amber-400 select-none">
              {session.mode === "repl"
                ? ">>>"
                : session.mode === "prompt"
                  ? "[y/n]"
                  : "$"}
            </span>
            <input
              type="text"
              value={commandInput}
              onChange={(e) => setCommandInput(e.target.value)}
              placeholder="输入命令，例如 export FOO=bar / pwd / y / exit()"
              className="flex-1 bg-transparent font-mono text-xs text-[#EDF1F5] placeholder:text-[#8B98A5]/60 focus:outline-none"
            />
            <button
              type="submit"
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded bg-amber-500 hover:bg-amber-400 text-[#0B0E11] font-mono text-xs font-semibold transition-colors"
            >
              <Play className="w-3 h-3 fill-current" />
              Run
            </button>
          </form>
        </div>

        {/* Right: Structured Tool Return + Explicit Cursor Probe */}
        <div className="lg:col-span-5 flex flex-col bg-[#0B0F14]">
          <div className="px-4 py-2 border-b border-white/[0.06] flex items-center justify-between font-mono text-[11px] text-[#8B98A5]">
            <span>STRUCTURED MCP RESPONSE</span>
            <span className="text-amber-400">JSON</span>
          </div>
          <pre className="p-4 font-mono text-[11.5px] leading-relaxed text-emerald-300/95 min-h-[230px] max-h-[290px] overflow-auto">
            {JSON.stringify(session.lastJsonResponse, null, 2)}
          </pre>

          <div className="p-3 border-t border-white/[0.08] bg-[#0D1218] flex items-center gap-2">
            <SlidersHorizontal className="w-3.5 h-3.5 text-[#8B98A5] shrink-0" />
            <span className="font-mono text-[11px] text-[#8B98A5] shrink-0">
              显式 cursor=
            </span>
            <input
              type="text"
              value={probeCursor}
              onChange={(e) => setProbeCursor(e.target.value)}
              className="w-24 px-2 py-1 rounded bg-[#080B0E] border border-white/10 font-mono text-xs text-[#EDF1F5] tabular-nums focus:border-amber-500/60 focus:outline-none"
            />
            <button
              type="button"
              onClick={handleManualCursorRead}
              className="ml-auto px-2.5 py-1 rounded text-xs font-mono bg-white/[0.06] hover:bg-amber-500/15 hover:text-amber-300 border border-white/10 text-[#D1DAE3] transition-colors"
            >
              测试 terminal_read
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
