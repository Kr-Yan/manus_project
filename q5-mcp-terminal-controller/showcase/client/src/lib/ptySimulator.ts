/**
 * Pure TypeScript simulation of mcp-terminal-controller's BoundedRingBuffer,
 * monotonic byte-offset cursor, ANSI/CR sanitizer, interactive PTY state,
 * and unified 4-field error contract.
 */

export const DEFAULT_ERROR_HINT =
  "Check the tool JSON Schema, parameter bounds, and session status before retrying.";

export const SPECIAL_KEYS = [
  "BACKSPACE",
  "CTRL_A",
  "CTRL_C",
  "CTRL_D",
  "CTRL_E",
  "CTRL_L",
  "CTRL_U",
  "CTRL_Z",
  "DOWN",
  "END",
  "ENTER",
  "ESC",
  "HOME",
  "LEFT",
  "RIGHT",
  "SPACE",
  "TAB",
  "UP",
] as const;

export type SpecialKey = (typeof SPECIAL_KEYS)[number];

const ANSI_RE = /\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)/g;

export function sanitizeTerminalOutput(raw: string, stripAnsi = true): string {
  if (!stripAnsi) return raw;
  const noAnsi = raw.replace(ANSI_RE, "");
  const normalized = noAnsi.replace(/\r\n/g, "\n");
  return normalized
    .split("\n")
    .map((line) => {
      if (!line.includes("\r")) return line;
      const parts = line.split("\r");
      let last = "";
      for (const seg of parts) {
        if (seg.length > 0) last = seg;
      }
      return last;
    })
    .join("\n");
}

export interface RingBufferState {
  capacityBytes: number;
  data: string;
  startOffset: number;
  endOffset: number;
}

export interface ReadResult {
  output: string;
  rawBytesRead: number;
  startCursor: number;
  nextCursor: number;
  truncated: boolean;
  droppedBytes: number;
  hasMore: boolean;
}

export function createRingBuffer(capacityBytes = 512): RingBufferState {
  return {
    capacityBytes,
    data: "",
    startOffset: 0,
    endOffset: 0,
  };
}

export function appendToRingBuffer(
  state: RingBufferState,
  chunk: string
): RingBufferState {
  if (!chunk) return state;
  const combined = state.data + chunk;
  const nextEnd = state.endOffset + chunk.length;
  if (combined.length <= state.capacityBytes) {
    return {
      ...state,
      data: combined,
      endOffset: nextEnd,
    };
  }
  const excess = combined.length - state.capacityBytes;
  return {
    ...state,
    data: combined.slice(excess),
    startOffset: state.startOffset + excess,
    endOffset: nextEnd,
  };
}

export function readFromRingBuffer(
  state: RingBufferState,
  cursor: number,
  maxBytes = 256,
  stripAnsi = true
): ReadResult {
  if (cursor < 0) {
    throw new Error("INVALID_CURSOR_NEGATIVE");
  }
  if (cursor > state.endOffset) {
    throw new Error("INVALID_CURSOR_FUTURE");
  }
  const truncated = cursor < state.startOffset;
  const droppedBytes = truncated ? state.startOffset - cursor : 0;
  const effectiveStart = Math.max(cursor, state.startOffset);
  const relStart = effectiveStart - state.startOffset;
  const slice = state.data.slice(relStart, relStart + maxBytes);
  const nextCursor = effectiveStart + slice.length;
  return {
    output: sanitizeTerminalOutput(slice, stripAnsi),
    rawBytesRead: slice.length,
    startCursor: effectiveStart,
    nextCursor,
    truncated,
    droppedBytes,
    hasMore: nextCursor < state.endOffset,
  };
}

export interface UnifiedErrorEnvelope {
  is_error: true;
  structured_content: {
    ok: false;
    error_code: string;
    message: string;
    hint: string;
    fields?: string[];
  };
  text_json: string;
  text_equals_structured: true;
}

export function buildUnifiedError(
  error_code: string,
  message: string,
  hint?: string | null,
  fields?: string[]
): UnifiedErrorEnvelope {
  const safeHint =
    typeof hint === "string" && hint.trim().length > 0
      ? hint.trim()
      : DEFAULT_ERROR_HINT;
  const structured_content: UnifiedErrorEnvelope["structured_content"] = {
    ok: false,
    error_code,
    message,
    hint: safeHint,
    ...(fields && fields.length > 0 ? { fields } : {}),
  };
  return {
    is_error: true,
    structured_content,
    text_json: JSON.stringify(structured_content, null, 2),
    text_equals_structured: true,
  };
}

export interface SimSessionState {
  sessionId: string;
  status: "running" | "exited" | "terminated";
  mode: "shell" | "repl" | "prompt" | "long_task";
  cwd: string;
  env: Record<string, string>;
  buffer: RingBufferState;
  lastReadCursor: number;
  lastJsonResponse: Record<string, unknown>;
}

export function createInitialSimSession(): SimSessionState {
  let buf = createRingBuffer(512);
  const banner = "ubuntu@mcp-pty:/workspace$ ";
  buf = appendToRingBuffer(buf, banner);
  return {
    sessionId: "term_78680bbf3341",
    status: "running",
    mode: "shell",
    cwd: "/workspace",
    env: { TERM: "xterm-256color", PYTHONUNBUFFERED: "1" },
    buffer: buf,
    lastReadCursor: 0,
    lastJsonResponse: {
      ok: true,
      session_id: "term_78680bbf3341",
      status: "running",
      pid: 19158,
      pgid: 19158,
      cwd: "/workspace",
      cols: 120,
      rows: 36,
      total_bytes: banner.length,
    },
  };
}

export function runSimCommand(
  session: SimSessionState,
  rawCmd: string,
  stripAnsi = true
): SimSessionState {
  const cmd = rawCmd.trim();
  if (!cmd) return session;
  let next = {
    ...session,
    env: { ...session.env },
    buffer: { ...session.buffer },
  };
  const beforeCursor = next.buffer.endOffset;
  let out = "";

  if (next.mode === "repl") {
    if (cmd === "exit()" || cmd === "quit()") {
      next.mode = "shell";
      out = `${cmd}\nubuntu@mcp-pty:${next.cwd}$ `;
    } else if (cmd.startsWith("print(") || cmd.includes("*")) {
      const result = cmd.includes("21 * 2")
        ? "REPL_SUM= 42"
        : cmd.includes("6 * 7")
          ? "CALC= 42"
          : "42";
      out = `${cmd}\n${result}\n>>> `;
    } else {
      out = `${cmd}\n'${cmd.replace(/'/g, "")}'\n>>> `;
    }
  } else if (next.mode === "prompt") {
    const ans = cmd.toUpperCase().startsWith("Y") ? "Y" : "N";
    next.mode = "shell";
    out = `${cmd}\nANSWER_RECEIVED=${ans}\nubuntu@mcp-pty:${next.cwd}$ `;
  } else if (cmd === "python3 -q") {
    next.mode = "repl";
    out = `python3 -q\n>>> `;
  } else if (cmd === "deploy-confirm") {
    next.mode = "prompt";
    out = `python3 ask_confirm.py\nDeploy to staging? [y/n]: `;
  } else if (cmd === "progress-demo") {
    out =
      "build.sh\n\x1b[32mCompiling\x1b[0m 10%\r\x1b[32mCompiling\x1b[0m 55%\r\x1b[32mCompiling\x1b[0m 100%\n\x1b[1;33mBuild Done\x1b[0m\n" +
      `ubuntu@mcp-pty:${next.cwd}$ `;
  } else if (cmd === "flood-buffer") {
    const floodLines = Array.from(
      { length: 24 },
      (_, i) => `[chunk_${String(i + 1).padStart(2, "0")}] streaming build output line payload xxxx`
    ).join("\n");
    out = `yes | head -c 400K\n${floodLines}\nFLOOD_TAIL_END\nubuntu@mcp-pty:${next.cwd}$ `;
  } else if (cmd === "sleep 60") {
    next.mode = "long_task";
    out = `sleep 60\n[running in foreground PGID 19204 — press CTRL_C to interrupt]\n`;
  } else if (cmd.startsWith("cd ")) {
    const target = cmd.slice(3).trim();
    if (target.startsWith("/etc") || target.includes("..")) {
      out = `${cmd}\n# Note: session spawn cwd enforces workspace_root; shell commands run with OS user perms (Honest Boundary)\nubuntu@mcp-pty:${next.cwd}$ `;
    } else {
      next.cwd = target.startsWith("/") ? target : `${next.cwd}/${target}`.replace(/\/+/g, "/");
      out = `${cmd}\nubuntu@mcp-pty:${next.cwd}$ `;
    }
  } else if (cmd.startsWith("export ")) {
    const eq = cmd.slice(7).split("=");
    if (eq.length === 2) {
      next.env[eq[0].trim()] = eq[1].trim();
    }
    out = `${cmd}\nubuntu@mcp-pty:${next.cwd}$ `;
  } else if (cmd === "pwd") {
    out = `pwd\n${next.cwd}\nubuntu@mcp-pty:${next.cwd}$ `;
  } else if (cmd.startsWith("echo $")) {
    const varName = cmd.slice(6).trim();
    out = `${cmd}\n${next.env[varName] ?? ""}\nubuntu@mcp-pty:${next.cwd}$ `;
  } else {
    out = `${cmd}\n${cmd.replace(/^echo\s+/, "")}\nubuntu@mcp-pty:${next.cwd}$ `;
  }

  next.buffer = appendToRingBuffer(next.buffer, out);
  const read = readFromRingBuffer(next.buffer, beforeCursor, 1024, stripAnsi);
  next.lastReadCursor = read.nextCursor;
  next.lastJsonResponse = {
    ok: true,
    session_id: next.sessionId,
    command: cmd,
    status: next.status,
    settled: next.mode !== "long_task",
    output: read.output,
    start_cursor: read.startCursor,
    next_cursor: read.nextCursor,
    truncated: read.truncated,
    dropped_bytes: read.droppedBytes,
    has_more: read.hasMore,
  };
  return next;
}

export function sendSimSpecialKey(
  session: SimSessionState,
  key: "CTRL_C" | "CTRL_D",
  stripAnsi = true
): SimSessionState {
  const next = {
    ...session,
    env: { ...session.env },
    buffer: { ...session.buffer },
  };
  const beforeCursor = next.buffer.endOffset;
  let out = "";
  if (key === "CTRL_C") {
    next.mode = "shell";
    out = `^C\nubuntu@mcp-pty:${next.cwd}$ `;
  } else if (key === "CTRL_D") {
    if (next.mode === "repl") {
      next.mode = "shell";
      out = `^D\nubuntu@mcp-pty:${next.cwd}$ `;
    } else {
      out = `^D\n`;
    }
  }
  next.buffer = appendToRingBuffer(next.buffer, out);
  const read = readFromRingBuffer(next.buffer, beforeCursor, 1024, stripAnsi);
  next.lastReadCursor = read.nextCursor;
  next.lastJsonResponse = {
    ok: true,
    session_id: next.sessionId,
    bytes_written: 1,
    special_key: key,
    sensitive: false,
    status: next.status,
    output_after_key: read.output,
    next_cursor: read.nextCursor,
  };
  return next;
}
