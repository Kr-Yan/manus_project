import { buildUnifiedError, type UnifiedErrorEnvelope } from "@/lib/ptySimulator";

export interface HeroMetric {
  label: string;
  value: string;
  sublabel: string;
  tone?: "amber" | "emerald" | "default";
}

export const HERO_METRICS: HeroMetric[] = [
  {
    label: "独立终验总分",
    value: "4.50 / 5.0",
    sublabel: "五轮独立审查：3.17 → 4.50 (+1.33 · D1–D6 全 4.5)",
    tone: "amber",
  },
  {
    label: "全量回归验证",
    value: "27 / 27",
    sublabel: "verify.sh 36.01s · 0 僵尸 / 0 活孤儿 / FD 8→8",
    tone: "emerald",
  },
  {
    label: "缺陷清零状态",
    value: "11 / 11",
    sublabel: "2 P0 + 9 P1（含 R5-1）全部核销 CLOSED",
    tone: "emerald",
  },
  {
    label: "协议暴露面",
    value: "8 Tools + 1",
    sublabel: "stdio + 鉴权 Streamable HTTP 双传输",
    tone: "default",
  },
];

export interface ArchitectureLayer {
  id: string;
  index: string;
  title: string;
  subtitle: string;
  files: string[];
  responsibilities: string[];
  invariants: string[];
}

export const ARCHITECTURE_LAYERS: ArchitectureLayer[] = [
  {
    id: "protocol",
    index: "L1",
    title: "MCP 协议与鉴权层",
    subtitle: "stdio JSON-RPC · Streamable HTTP (MCP 2025-03-26)",
    files: ["src/mcp_terminal/server.py", "src/mcp_terminal/http_auth.py", "src/mcp_terminal/cli.py"],
    responsibilities: [
      "暴露 8 个正交 MCP Tools 与只读资源 terminal://sessions；通过 _StrictFuncMetadata 动态注入 SecurityConfig 上限、additionalProperties=false、严格类型与 terminal_write 非空字符串 anyOf。",
      "通过 TerminalMCPServer 统一收口 Pydantic ValidationError、未知工具与业务 TerminalError 至同一四字段错误信封，双传输实测 text === structured_content。",
      "Streamable HTTP 强制 UTF-8 bytes 常量时间 Bearer Token 鉴权、try/except ValueError 包裹的严格 urlsplit Origin 防 DNS Rebinding 与免鉴权 /health 探针。",
    ],
    invariants: [
      "所有畸形 Origin（含 http://[localhost、空端口、裸 ?/#）稳定返回 403，非 ASCII Bearer 稳定返回 401，零 HTTP 500。",
      "任何错误返回均保证 is_error=true、非空 hint，且 content[0].text === structured_content。",
    ],
  },
  {
    id: "manager",
    index: "L2",
    title: "SessionManager 与生命周期看门狗",
    subtitle: "三容器显式解耦 · 共享游标交接 · 淘汰前子进程强制清理",
    files: [
      "src/mcp_terminal/manager.py",
      "src/mcp_terminal/retained_output.py",
      "src/mcp_terminal/security.py",
    ],
    responsibilities: [
      "显式拆分为三容器：_active_sessions（活跃 PTY）、_retained_outputs（纯只读 RetainedSessionOutput，零 OS fd）与 _pending_cleanups（独立进程清理跟踪器）。",
      "单 event-loop watchdog 定时巡检 idle_timeout 与 max_lifetime，超时自动优雅终止并记审计日志。",
      "通过共享单调 ReadCursorState 在活跃态切归档态时无损交接默认游标，消除退出瞬间在途 read() 重放。",
    ],
    invariants: [
      "任何 closed 会话因 TTL 或上限淘汰前，必须经 _evict_retained_if_clean() 清扫 _pending_cleanups 中同 SID 存活子进程。",
      "若 cleanup_complete=false（含 remove=true），绝不静默丢弃跟踪责任，保留至后续巡检与 close_all() 重试。",
    ],
  },
  {
    id: "pty",
    index: "L3",
    title: "POSIX PTY、Linux pidfd 与有界 Ring Buffer 引擎",
    subtitle: "pty.openpty + setsid · pidfd_send_signal · 单调游标",
    files: [
      "src/mcp_terminal/pty_session.py",
      "src/mcp_terminal/process_tracker.py",
      "src/mcp_terminal/ring_buffer.py",
      "src/mcp_terminal/sanitizer.py",
    ],
    responsibilities: [
      "以真实 POSIX PTY 驱动交互式 Shell / REPL / 密码 ECHO 关闭 / 控制键（ENTER=0x0D, CTRL_C=0x03）与 TIOCSWINSZ + SIGWINCH 调窗。",
      "SessionProcessTracker 优先使用 Linux os.pidfd_open + signal.pidfd_send_signal 执行逐 PID 核态原子发信，遇 ENOSYS 自动降级至 /proc starttime + os.kill。",
      "1 MiB 有界 Ring Buffer 搭配单调递增字节偏移 cursor，满容淘汰最旧字节且显式上报 truncated / dropped_bytes。",
    ],
    invariants: [
      "run_command 写入 PTY 前完成全部参数校验，参数报错零写入副作用。",
      "逐 PID 发信具 Linux pidfd 原子性且退出/终止后零 pidfd FD 泄漏（8→8）；进程组级 killpg 与 setsid() 脱离守护进程仍诚实声明为边界。",
    ],
  },
];

export interface LifecycleState {
  id: string;
  label: string;
  badge: string;
  description: string;
  osResourceState: string;
  nextStates: string[];
}

export const LIFECYCLE_STATES: LifecycleState[] = [
  {
    id: "starting",
    label: "starting",
    badge: "Spawn & Ready",
    description: "校验 workspace_root、环境变量白名单与参数边界后 fork PTY 子进程；交互式 Shell 等待有界首屏就绪（wait_for_initial_ready）消除双回显。",
    osResourceState: "PTY master/slave 开启，记录 leader PID / PGID / SID 与 /proc starttime。",
    nextStates: ["running", "failed"],
  },
  {
    id: "running",
    label: "running",
    badge: "Active Quota",
    description: "占用 1 个活跃会话配额；非阻塞 asyncio 读协程持续写入 1 MiB Ring Buffer 并唤醒长轮询等待者。",
    osResourceState: "子进程活跃，支持 run_command、write、read、resize 与 watchdog 超时巡检。",
    nextStates: ["exited", "terminated", "timed_out"],
  },
  {
    id: "closed_retained",
    label: "exited / terminated / timed_out",
    badge: "Retained Read-Only",
    description: "立即释放活跃并发配额、回收 leader 进程并关闭 PTY fd；Ring Buffer 保留 5 分钟供 Agent 读取最终崩溃或退出输出。",
    osResourceState: "fd 已闭；若自然退出后仍存同 SID 存活子进程，淘汰或显式终止时负责清扫。",
    nextStates: ["purged"],
  },
  {
    id: "purged",
    label: "purged",
    badge: "Retired & Clean",
    description: "经 _evict_closed_session_if_clean() 确认 cleanup_complete=true 且 _sid_retired=true 后，从内存会话表安全移除。",
    osResourceState: "零 fd、零同 SID 存活成员，SID 永久退役不再扫描或误发信号。",
    nextStates: [],
  },
];

export interface ToolParamInfo {
  name: string;
  type: string;
  required: boolean;
  bounds: string;
  defaultValue: string;
  description: string;
}

export interface McpToolSpec {
  name: string;
  category: "Lifecycle" | "Execution" | "Streaming" | "Inspection";
  summary: string;
  params: ToolParamInfo[];
  rawSchema: Record<string, unknown>;
  sampleResponse: Record<string, unknown>;
}

export const MCP_TOOLS: McpToolSpec[] = [
  {
    name: "terminal_create_session",
    category: "Lifecycle",
    summary: "在允许的 workspace_root 内创建持久 POSIX PTY 会话；默认交互式 Shell，传入 command 则以直接命令模式运行。",
    params: [
      { name: "cwd", type: "string | null", required: false, bounds: "realpath ∈ workspace_root", defaultValue: "workspace_root", description: "工作目录（拒绝 ../ 与外部符号链接及 NUL 字节）" },
      { name: "shell", type: "string | null", required: false, bounds: "minLength: 1", defaultValue: "/bin/bash", description: "POSIX Shell 可执行路径" },
      { name: "command", type: "string | null", required: false, bounds: "minLength: 1, 非纯空白", defaultValue: "null", description: "直接执行命令（返回精确 exit_code）；省略则为持久 Shell" },
      { name: "env", type: "Record<string, string> | null", required: false, bounds: "^[A-Za-z_][A-Za-z0-9_]*$", defaultValue: "null", description: "附加安全环境变量（宿主敏感变量已默认清洗）" },
      { name: "cols / rows", type: "integer", required: false, bounds: "cols: 20..300 · rows: 5..120", defaultValue: "120 / 36", description: "初始 PTY 终端尺寸（TIOCSWINSZ）" },
      { name: "idle_timeout_sec", type: "number | null", required: false, bounds: "1.0..3600.0", defaultValue: "600", description: "空闲超时秒数" },
      { name: "max_lifetime_sec", type: "number | null", required: false, bounds: "1.0..14400.0", defaultValue: "3600", description: "会话最长存活秒数" },
      { name: "label", type: "string | null", required: false, bounds: "maxLength: 120", defaultValue: "null", description: "人类可读标签" },
    ],
    rawSchema: {
      type: "object",
      properties: {
        cwd: { anyOf: [{ type: "string" }, { type: "null" }], default: null, description: "Working directory inside the configured workspace root (defaults to workspace root)." },
        shell: { anyOf: [{ minLength: 1, type: "string" }, { type: "null" }], default: null, description: "POSIX shell executable path or name (defaults to server default_shell, e.g. /bin/bash)." },
        command: { anyOf: [{ minLength: 1, type: "string" }, { type: "null" }], default: null, description: "Optional non-empty direct command to run in the PTY; omit for interactive shell mode." },
        env: { anyOf: [{ additionalProperties: { type: "string" }, type: "object" }, { type: "null" }], default: null, description: "Optional extra environment variables (keys must match ^[A-Za-z_][A-Za-z0-9_]*$)." },
        cols: { default: 120, maximum: 300, minimum: 20, type: "integer", description: "Initial terminal width in columns (20..300)." },
        rows: { default: 36, maximum: 120, minimum: 5, type: "integer", description: "Initial terminal height in rows (5..120)." },
        idle_timeout_sec: { anyOf: [{ maximum: 3600.0, minimum: 1.0, type: "number" }, { type: "null" }], default: null, description: "Session idle timeout in seconds (1..3600)." },
        max_lifetime_sec: { anyOf: [{ maximum: 14400.0, minimum: 1.0, type: "number" }, { type: "null" }], default: null, description: "Maximum total session lifetime in seconds (1..14400)." },
        label: { anyOf: [{ maxLength: 120, type: "string" }, { type: "null" }], default: null, description: "Optional human-readable label for identifying the session." },
      },
    },
    sampleResponse: {
      ok: true,
      session_id: "term_78680bbf3341",
      status: "running",
      pid: 19158,
      pgid: 19158,
      cwd: "/home/ubuntu/workspace",
      cols: 120,
      rows: 36,
      total_bytes: 52,
      unread_bytes: 52,
    },
  },
  {
    name: "terminal_run_command",
    category: "Execution",
    summary: "发送命令行（自动附带 CR/Enter），等待最多 wait_ms 直至输出静默 settle_ms 或进程退出；写入前完成全参数校验。",
    params: [
      { name: "session_id", type: "string", required: true, bounds: "minLength: 1", defaultValue: "—", description: "目标会话 ID" },
      { name: "command", type: "string", required: true, bounds: "minLength: 1, 无 NUL", defaultValue: "—", description: "待执行命令行" },
      { name: "wait_ms", type: "integer", required: false, bounds: "0..10000", defaultValue: "2000", description: "最大等待毫秒数" },
      { name: "settle_ms", type: "integer", required: false, bounds: "0..10000", defaultValue: "200", description: "输出静默收敛窗口（ms）" },
      { name: "max_bytes", type: "integer", required: false, bounds: "4..65536", defaultValue: "16384", description: "单次最大返回 UTF-8 字节数（>=4 防多字节卡死）" },
      { name: "strip_ansi", type: "boolean", required: false, bounds: "true | false", defaultValue: "true", description: "清洗 ANSI/OSC 并折叠 CR 进度条" },
    ],
    rawSchema: {
      type: "object",
      required: ["session_id", "command"],
      properties: {
        session_id: { minLength: 1, type: "string", description: "Target terminal session ID returned by terminal_create_session." },
        command: { minLength: 1, type: "string", description: "Non-empty command line to execute (sent with Enter/CR)." },
        wait_ms: { default: 2000, maximum: 10000, minimum: 0, type: "integer", description: "Maximum wait duration in milliseconds (0..10000)." },
        settle_ms: { default: 200, maximum: 10000, minimum: 0, type: "integer", description: "Quiet settle window in milliseconds after output arrives (0..10000)." },
        max_bytes: { default: 16384, maximum: 65536, minimum: 4, type: "integer", description: "Maximum UTF-8 bytes returned (4..65536)." },
        strip_ansi: { default: true, type: "boolean", description: "Strip ANSI/OSC escape sequences and collapse CR progress bars." },
      },
    },
    sampleResponse: {
      ok: true,
      session_id: "term_78680bbf3341",
      command: "cd subdir && export DEMO_TAG=wave1_mcp && pwd && echo $DEMO_TAG",
      status: "running",
      settled: true,
      output: "/workspace/subdir\nwave1_mcp\nubuntu@pty:/workspace/subdir$",
      next_cursor: 407,
      truncated: false,
      dropped_bytes: 0,
      has_more: false,
    },
  },
  {
    name: "terminal_write",
    category: "Execution",
    summary: "向交互式进程写入原始文本或 18 种控制/导航键（如 CTRL_C、CTRL_D、ENTER）；sensitive=true 时审计日志自动脱敏。",
    params: [
      { name: "session_id", type: "string", required: true, bounds: "minLength: 1", defaultValue: "—", description: "目标会话 ID" },
      { name: "data", type: "string | null", required: false, bounds: "UTF-8 <= 65536B", defaultValue: "null", description: "写入 PTY stdin 的原始文本" },
      { name: "special_key", type: "SpecialKey | null", required: false, bounds: "18 项 Literal 枚举", defaultValue: "null", description: "控制键（支持大小写/连字符归一化，如 ctrl-c）" },
      { name: "append_newline", type: "boolean", required: false, bounds: "true | false", defaultValue: "false", description: "是否在 data 后追加 CR (\\r)" },
      { name: "sensitive", type: "boolean", required: false, bounds: "true | false", defaultValue: "false", description: "密码/密钥输入脱敏标记（审计日志记 [REDACTED]）" },
    ],
    rawSchema: {
      type: "object",
      required: ["session_id"],
      properties: {
        session_id: { minLength: 1, type: "string", description: "Target terminal session ID." },
        data: { anyOf: [{ type: "string" }, { type: "null" }], default: null, description: "Raw UTF-8 text to write to the PTY stdin." },
        special_key: {
          anyOf: [
            {
              enum: [
                "BACKSPACE", "CTRL_A", "CTRL_C", "CTRL_D", "CTRL_E", "CTRL_L",
                "CTRL_U", "CTRL_Z", "DOWN", "END", "ENTER", "ESC",
                "HOME", "LEFT", "RIGHT", "SPACE", "TAB", "UP",
              ],
              type: "string",
            },
            { type: "null" },
          ],
          default: null,
          description: "Optional control or navigation key to send to the PTY. Accepts canonical uppercase names (case/hyphen normalized).",
        },
        append_newline: { default: false, type: "boolean", description: "Append CR (Enter) after `data`." },
        sensitive: { default: false, type: "boolean", description: "When true, audit logs explicitly redact the write payload." },
      },
    },
    sampleResponse: {
      ok: true,
      session_id: "term_78680bbf3341",
      bytes_written: 1,
      special_key: "CTRL_C",
      sensitive: false,
      status: "running",
    },
  },
  {
    name: "terminal_read",
    category: "Streaming",
    summary: "按单调字节偏移 cursor 增量读取输出；支持有界长轮询（wait_ms），显式传 cursor 不污染默认游标，拒绝未来游标。",
    params: [
      { name: "session_id", type: "string", required: true, bounds: "minLength: 1", defaultValue: "—", description: "目标会话 ID" },
      { name: "cursor", type: "integer | null", required: false, bounds: "0 <= cursor <= total_bytes", defaultValue: "last_read_cursor", description: "字节起始游标；省略则续读默认游标" },
      { name: "wait_ms", type: "integer", required: false, bounds: "0..10000", defaultValue: "0", description: "有界长轮询时长（收到新字节或进程退出立即唤醒）" },
      { name: "max_bytes", type: "integer", required: false, bounds: "4..65536", defaultValue: "16384", description: "最大返回字节数" },
      { name: "strip_ansi", type: "boolean", required: false, bounds: "true | false", defaultValue: "true", description: "是否清洗 ANSI/OSC/CR" },
    ],
    rawSchema: {
      type: "object",
      required: ["session_id"],
      properties: {
        session_id: { minLength: 1, type: "string", description: "Target terminal session ID." },
        cursor: { anyOf: [{ minimum: 0, type: "integer" }, { type: "null" }], default: null, description: "Monotonic byte offset to read from (>= 0); omit to continue from default cursor." },
        wait_ms: { default: 0, maximum: 10000, minimum: 0, type: "integer", description: "Bounded long-poll duration in milliseconds (0..10000)." },
        max_bytes: { default: 16384, maximum: 65536, minimum: 4, type: "integer", description: "Maximum UTF-8 bytes returned (4..65536)." },
        strip_ansi: { default: true, type: "boolean", description: "Strip ANSI/OSC escape sequences and collapse CR progress bars." },
      },
    },
    sampleResponse: {
      ok: true,
      session_id: "term_47aaf212bd6a",
      status: "running",
      output: "STREAM_TICK_1\n",
      start_cursor: 0,
      next_cursor: 15,
      truncated: false,
      dropped_bytes: 0,
      has_more: false,
    },
  },
  {
    name: "terminal_get_status",
    category: "Inspection",
    summary: "查询单会话生命周期状态、PID/PGID、exit_code、cwd、运行时长、未读字节数及是否发生截断。",
    params: [
      { name: "session_id", type: "string", required: true, bounds: "minLength: 1", defaultValue: "—", description: "目标会话 ID" },
    ],
    rawSchema: {
      type: "object",
      required: ["session_id"],
      properties: {
        session_id: { minLength: 1, type: "string", description: "Target terminal session ID." },
      },
    },
    sampleResponse: {
      ok: true,
      session_id: "term_47aaf212bd6a",
      status: "exited",
      exit_code: 0,
      pid: 19201,
      pgid: 19201,
      total_bytes: 58,
      buffered_bytes: 58,
      unread_bytes: 0,
      truncated: false,
    },
  },
  {
    name: "terminal_list_sessions",
    category: "Inspection",
    summary: "列出活跃会话与近期关闭的只读保留会话，以及工作目录根与并发配额占用（与 terminal://sessions 资源同源）。",
    params: [
      { name: "include_closed", type: "boolean", required: false, bounds: "true | false", defaultValue: "true", description: "是否包含保留窗口内的已关闭会话" },
    ],
    rawSchema: {
      type: "object",
      properties: {
        include_closed: { default: true, type: "boolean", description: "Include recently closed sessions retained for post-exit reads." },
      },
    },
    sampleResponse: {
      ok: true,
      workspace_root: "/home/ubuntu/mcp-terminal-controller",
      active_sessions: 1,
      max_active_sessions: 8,
      closed_retained_sessions: 1,
      sessions: [{ session_id: "term_78680bbf3341", status: "running", pid: 19158 }],
    },
  },
  {
    name: "terminal_terminate_session",
    category: "Lifecycle",
    summary: "按 SIGINT → SIGTERM → SIGKILL 清理整个会话进程树（含 tcgetpgrp 与同 SID 成员），核对 starttime 防误杀并回报 cleanup_complete。",
    params: [
      { name: "session_id", type: "string", required: true, bounds: "minLength: 1", defaultValue: "—", description: "目标会话 ID" },
      { name: "force", type: "boolean", required: false, bounds: "true | false", defaultValue: "false", description: "true 时立即发送 SIGKILL" },
      { name: "remove", type: "boolean", required: false, bounds: "true | false", defaultValue: "false", description: "清理完整后立即清除保留输出缓冲" },
    ],
    rawSchema: {
      type: "object",
      required: ["session_id"],
      properties: {
        session_id: { minLength: 1, type: "string", description: "Target terminal session ID." },
        force: { default: false, type: "boolean", description: "Send immediate SIGKILL instead of graceful SIGINT -> SIGTERM -> SIGKILL." },
        remove: { default: false, type: "boolean", description: "Also purge retained ring buffer output immediately after termination." },
      },
    },
    sampleResponse: {
      ok: true,
      session_id: "term_78680bbf3341",
      status: "terminated",
      cleanup_complete: true,
      removed: false,
      total_bytes: 1469,
    },
  },
  {
    name: "terminal_resize",
    category: "Execution",
    summary: "通过 TIOCSWINSZ 动态调整运行中 PTY 的行列尺寸，并向进程组发送 SIGWINCH 信号。",
    params: [
      { name: "session_id", type: "string", required: true, bounds: "minLength: 1", defaultValue: "—", description: "目标会话 ID" },
      { name: "cols", type: "integer", required: true, bounds: "20..300", defaultValue: "—", description: "新列宽" },
      { name: "rows", type: "integer", required: true, bounds: "5..120", defaultValue: "—", description: "新行高" },
    ],
    rawSchema: {
      type: "object",
      required: ["session_id", "cols", "rows"],
      properties: {
        session_id: { minLength: 1, type: "string", description: "Target terminal session ID." },
        cols: { maximum: 300, minimum: 20, type: "integer", description: "New terminal width in columns (20..300)." },
        rows: { maximum: 120, minimum: 5, type: "integer", description: "New terminal height in rows (5..120)." },
      },
    },
    sampleResponse: {
      ok: true,
      session_id: "term_78680bbf3341",
      cols: 96,
      rows: 28,
      status: "running",
    },
  },
];

export interface ErrorProbeScenario {
  id: string;
  label: string;
  source: "Pydantic Schema" | "Domain Validation" | "Security Policy" | "Router";
  tool: string;
  arguments: Record<string, unknown>;
  response: UnifiedErrorEnvelope;
}

export const ERROR_CONTRACT_PROBES: ErrorProbeScenario[] = [
  {
    id: "wrong-type",
    label: "参数错类型 (wait_ms='not_an_int')",
    source: "Pydantic Schema",
    tool: "terminal_run_command",
    arguments: { session_id: "term_x", command: "echo hi", wait_ms: "not_an_int" },
    response: buildUnifiedError(
      "INVALID_ARGUMENT",
      "Invalid arguments for terminal_run_command: wait_ms: Input should be a valid integer, unable to parse string as an integer",
      "Check the tool JSON Schema for required fields, types, enums, and numeric bounds.",
      ["wait_ms"]
    ),
  },
  {
    id: "out-of-range",
    label: "数值越界 (cols=5)",
    source: "Pydantic Schema",
    tool: "terminal_resize",
    arguments: { session_id: "term_x", cols: 5, rows: 30 },
    response: buildUnifiedError(
      "INVALID_ARGUMENT",
      "Invalid arguments for terminal_resize: cols: Input should be greater than or equal to 20",
      "Check the tool JSON Schema for required fields, types, enums, and numeric bounds.",
      ["cols"]
    ),
  },
  {
    id: "invalid-enum",
    label: "非法按键枚举 (special_key='NOPE')",
    source: "Pydantic Schema",
    tool: "terminal_write",
    arguments: { session_id: "term_x", special_key: "NON_EXISTENT_KEY" },
    response: buildUnifiedError(
      "INVALID_ARGUMENT",
      "Invalid arguments for terminal_write: special_key: Input should be 'BACKSPACE', 'CTRL_A', 'CTRL_C', ...",
      "Check the tool JSON Schema for required fields, types, enums, and numeric bounds.",
      ["special_key"]
    ),
  },
  {
    id: "blank-command",
    label: "空白命令 R3-1 修复 (command='   ')",
    source: "Domain Validation",
    tool: "terminal_create_session",
    arguments: { command: "   " },
    response: buildUnifiedError(
      "INVALID_ARGUMENT",
      "command must be a non-empty string without NUL bytes; omit command for interactive shell mode.",
      null
    ),
  },
  {
    id: "nul-cwd",
    label: "NUL 字节路径 R3-1 修复 (cwd='\\u0000')",
    source: "Domain Validation",
    tool: "terminal_create_session",
    arguments: { cwd: "\u0000" },
    response: buildUnifiedError("INVALID_ARGUMENT", "cwd must not contain NUL bytes.", null),
  },
  {
    id: "workspace-escape",
    label: "越权路径逃逸 (cwd='/etc')",
    source: "Security Policy",
    tool: "terminal_create_session",
    arguments: { cwd: "/etc" },
    response: buildUnifiedError(
      "WORKSPACE_VIOLATION",
      "Requested cwd '/etc' resolves outside the allowed workspace root.",
      "Specify a directory inside '/home/ubuntu/mcp-terminal-controller' without parent traversal or external symlinks."
    ),
  },
  {
    id: "unknown-tool",
    label: "未知工具名",
    source: "Router",
    tool: "terminal_nonexistent_tool",
    arguments: {},
    response: buildUnifiedError(
      "UNKNOWN_TOOL",
      "Unknown tool: terminal_nonexistent_tool",
      "Call tools/list to inspect available terminal tools."
    ),
  },
];

export interface RoundScorePoint {
  round: string;
  short: string;
  overall: number;
  d1: number;
  d2: number;
  d3: number;
  d4: number;
  d5: number;
  d6: number;
  milestone: string;
}

export const AUDIT_PROGRESSION: RoundScorePoint[] = [
  {
    round: "Initial Audit",
    short: "初评",
    overall: 3.17,
    d1: 3.0,
    d2: 3.0,
    d3: 3.0,
    d4: 4.0,
    d5: 4.0,
    d6: 2.0,
    milestone: "独立面试官初评：检出 2 P0 + 6 P1，核心闭环跑通但安全与进程边界待加固",
  },
  {
    round: "Round-1 Delta",
    short: "R1 复评",
    overall: 3.67,
    d1: 4.0,
    d2: 3.5,
    d3: 3.5,
    d4: 4.0,
    d5: 4.0,
    d6: 3.0,
    milestone: "关闭 5/8 项（P0-1, P1-2~P1-5），暴露 urlsplit 异常、starttime 与关键字扫描 3 项尾巴",
  },
  {
    round: "Round-2 Delta",
    short: "R2 复评",
    overall: 4.17,
    d1: 4.0,
    d2: 4.5,
    d3: 4.0,
    d4: 4.0,
    d5: 4.5,
    d6: 4.0,
    milestone: "6 分钟外科手术式闭合最后 3 项（8/8 CLOSED），subreaper 零关键字归属验证通过",
  },
  {
    round: "Round-3 Critic",
    short: "R3 审查",
    overall: 4.17,
    d1: 4.0,
    d2: 4.0,
    d3: 4.0,
    d4: 4.5,
    d5: 4.5,
    d6: 4.0,
    milestone: "补齐 Schema/统一通道与 D4 决策日志（D4 +0.5），探针新挖出 R3-1/R3-2 两项边界 P1",
  },
  {
    round: "Round-4 Final",
    short: "R4 复评",
    overall: 4.42,
    d1: 4.5,
    d2: 4.5,
    d3: 4.0,
    d4: 4.5,
    d5: 4.5,
    d6: 4.5,
    milestone: "闭合 R3-1/R3-2（10/10 CLOSED），24/24 全绿零泄漏，仅余 D3 架构解耦与自定义 HTTP 证据缺口",
  },
  {
    round: "Round-5.1 Final",
    short: "R5.1 终验",
    overall: 4.5,
    d1: 4.5,
    d2: 4.5,
    d3: 4.5,
    d4: 4.5,
    d5: 4.5,
    d6: 4.5,
    milestone: "三容器解耦 + Linux pidfd + 严格动态 Schema + 闭合 R5-1 游标交接竞态；D1–D6 全 4.5，27/27 全绿签收",
  },
];

export const DIMENSION_COMPARISON = [
  { dimension: "D1 产品与契约", initial: 3.0, final: 4.5 },
  { dimension: "D2 工程与调试", initial: 3.0, final: 4.5 },
  { dimension: "D3 设计与架构", initial: 3.0, final: 4.5 },
  { dimension: "D4 人类与 AI", initial: 4.0, final: 4.5 },
  { dimension: "D5 范围与节奏", initial: 4.0, final: 4.5 },
  { dimension: "D6 安全与边界", initial: 2.0, final: 4.5 },
];

export interface DefectClosure {
  id: string;
  severity: "P0" | "P1";
  title: string;
  closedIn: string;
  evidence: string;
}

export const DEFECT_CLOSURES: DefectClosure[] = [
  {
    id: "P0-1",
    severity: "P0",
    title: "run_command 非法参数先写 PTY 导致副作用",
    closedIn: "Round-1",
    evidence: "抽离 _validate_read_params() 前置于 write()；T14 验证 4 组非法参数拒绝且文件副作用为零。",
  },
  {
    id: "P0-2",
    severity: "P0",
    title: "交互式前台 HUP-ignore 子进程遗留与裸 PID 复用窗口",
    closedIn: "Round-2",
    evidence: "同时扫描 tcgetpgrp + SID 成员，发信号前复核 /proc/<pid>/stat 字段 22 starttime，新增 _sid_retired 与 cleanup_complete 判定（T15/T19）。",
  },
  {
    id: "P1-1",
    severity: "P1",
    title: "Origin 前缀绕过与畸形括号 urlsplit 抛 500",
    closedIn: "Round-2",
    evidence: "try/except ValueError 包裹 urlsplit，显式拒绝 http://[localhost、空端口、裸 ?/#、userinfo，12 组反例全 403（T16）。",
  },
  {
    id: "P1-2",
    severity: "P1",
    title: "非 ASCII Bearer Token 触发 compare_digest 500",
    closedIn: "Round-1",
    evidence: "切换 UTF-8 bytes 常量时间比较，Latin-1 非 ASCII Bearer 稳定返回 401 且后续 /health 正常（T16）。",
  },
  {
    id: "P1-3",
    severity: "P1",
    title: "未来游标静默接受且显式读污染默认游标",
    closedIn: "Round-1",
    evidence: "cursor > total_bytes 返回 INVALID_ARGUMENT；显式游标读不推进 _last_read_cursor（T17）。",
  },
  {
    id: "P1-4",
    severity: "P1",
    title: "max_bytes < 4 导致多字节 UTF-8 读取卡死",
    closedIn: "Round-1",
    evidence: "Schema 与运行时均强制 max_bytes >= 4；max_bytes=4 逐字推进“你”“好” cursor 3→6（T17）。",
  },
  {
    id: "P1-5",
    severity: "P1",
    title: "pyproject.toml 依赖区间与开发依赖漂移",
    closedIn: "Round-1",
    evidence: "锁定 mcp>=2.0.0,<3.0.0 与 httpx2>=2.0.0，与当前双传输 24 项测试零漂移对齐。",
  },
  {
    id: "P1-6",
    severity: "P1",
    title: "verify.sh 依赖关键字 pgrep 扫描孤儿进程",
    closedIn: "Round-2",
    evidence: "升级为 Linux PR_SET_CHILD_SUBREAPER + PGID/SID/starttime 精确进程树归属，独立跨 SID 无关键字 Python 探针验证必捕且非零退出（T20）。",
  },
  {
    id: "R3-1",
    severity: "P1",
    title: "部分领域错误与 TERMINATION_INCOMPLETE 缺失必备 hint",
    closedIn: "Round-4",
    evidence: "TerminalError.to_dict() 与 TerminalMCPServer 单一出口强制非空 hint 并锁死 text == structured_content；原 round3_probe.py 双传输全过（T21）。",
  },
  {
    id: "R3-2",
    severity: "P1",
    title: "自然退出后 retention TTL/cap 淘汰遗忘同 SID 活子进程",
    closedIn: "Round-4",
    evidence: "新增 _evict_closed_session_if_clean() 淘汰前强制清扫且未清净绝不移出；独立原样反例 PID 28053 经 reap_expired_once() 自动清除（T22）。",
  },
  {
    id: "R5-1",
    severity: "P1",
    title: "活跃态切归档态时整数游标拷贝竞态导致已读输出重放",
    closedIn: "Round-5.1",
    evidence: "引入共享单调 ReadCursorState 交接给 RetainedSessionOutput；5/5 对比探针与真实 stdio/自定义 HTTP 均实现 174→174 零重放（T25）。",
  },
];

export interface TestCaseRow {
  id: string;
  category: "Unit" | "E2E" | "Security" | "Adversarial" | "Lifecycle";
  scenario: string;
  expected: string;
}

export const TEST_MATRIX: TestCaseRow[] = [
  { id: "T1", category: "Unit", scenario: "单调字节偏移游标增量读取（BoundedRingBuffer）", expected: "精确连续切片、has_more 准确、零重复字节" },
  { id: "T2", category: "Unit", scenario: "Ring Buffer 多块与单块超容溢出", expected: "淘汰最旧字节、truncated=true、精确 dropped_bytes、游标自动跃迁" },
  { id: "T3", category: "Unit", scenario: "多字节 UTF-8（你好世界）跨读取边界截断", expected: "尾部不完整字节 holdback 留存，进程退出时 final=true 完整刷出" },
  { id: "T4", category: "Unit", scenario: "ANSI CSI/OSC 清洗、\\r 进度条折叠与按键编码", expected: "100%\\nDone\\n、CTRL_C=0x03、ENTER=\\r" },
  { id: "T5", category: "Security", scenario: "workspace_root 隔离校验（/etc、../、内部符号链接→/etc）", expected: "全部拒绝 WORKSPACE_VIOLATION；合法子目录放行" },
  { id: "T6", category: "Security", scenario: "宿主敏感 env 清洗 + sensitive=true 审计脱敏", expected: "子进程无 OPENAI/AWS/TOKEN；audit.jsonl 记 [REDACTED]" },
  { id: "T7", category: "Lifecycle", scenario: "活跃并发配额上限（max=2）与关闭保留分离", expected: "第 3 个活跃会话被拒 MAX_SESSIONS_REACHED；已关会话仍可读且不占活跃槽" },
  { id: "T8", category: "Lifecycle", scenario: "idle_timeout_sec=1.0 看门狗超时回收", expected: "状态转 timed_out，子进程终止并 waitpid 回收，无僵尸" },
  { id: "T9", category: "Lifecycle", scenario: "嵌套子进程树终止（sh -> 后台 sleep 60）", expected: "leader 与子进程全部从 /proc 消失" },
  { id: "T10", category: "E2E", scenario: "官方 MCP Client stdio 全生命周期（cd/export、无双回显、resize、REPL+CTRL_D、y/n、流式、CTRL_C、Resource）", expected: "完整闭环端到端实测通过" },
  { id: "T11", category: "E2E", scenario: "400 KiB 输出洪峰注入 32 KiB Ring Buffer + 越权 + 已退出写入", expected: "不 OOM/不阻塞、truncated=true、保留 FLOOD_TAIL_END" },
  { id: "T12", category: "E2E", scenario: "Streamable HTTP /health(200)、缺/错 Bearer(401)、非法 Origin(403) 与官方客户端全套交互", expected: "全部鉴权与 Origin 拦截生效，授权调用完整成功" },
  { id: "T13", category: "E2E", scenario: "公网临时 HTTPS 转发模拟 Manus Custom MCP 远端接入（5/5 用例）", expected: "REMOTE_HEALTH=200、REMOTE_UNAUTH=401、远程会话执行通过" },
  { id: "T14", category: "Adversarial", scenario: "run_command 传 wait_ms=-1 / settle_ms=-1 / max_bytes=1 / 999999（P0-1）", expected: "写入 PTY 前拒绝 INVALID_ARGUMENT，零文件/进程副作用" },
  { id: "T15", category: "Adversarial", scenario: "交互 bash 前台忽略 SIGHUP 的 Python 任务 + 后台 sleep 60（P0-2）", expected: "force=true/false 均清净 tcgetpgrp 与同 SID 进程" },
  { id: "T16", category: "Security", scenario: "12 种伪造/畸形 Origin（含 http://[localhost、空端口、裸 ?/#）+ Latin-1 非 ASCII Bearer（P1-1/P1-2）", expected: "全 403 / 401，零 HTTP 500，服务保持健康" },
  { id: "T17", category: "Adversarial", scenario: "未来游标 10^12、显式游标隔离、max_bytes=1 vs 4 读多字节 UTF-8、空/NUL command", expected: "严格拒绝非法参数；显式读不污染默认游标；UTF-8 正常推进" },
  { id: "T18", category: "Lifecycle", scenario: "getpass 关闭 ECHO 密码输入 + 30 轮创建/终止/移除 FD 泄漏压测", expected: "密码不回显；/proc/self/fd 差值 <= 1" },
  { id: "T19", category: "Adversarial", scenario: "leader 提前退出留同 SID 活子进程 + 二次 terminate 幂等 + 模拟 PID 复用 starttime 不匹配 decoy", expected: "活子进程清净（cleanup_complete=true）、SID 退役、decoy 未受信号" },
  { id: "T20", category: "Lifecycle", scenario: "Linux PR_SET_CHILD_SUBREAPER + PGID/SID/starttime 归属负向自证（跨 SID 任意 Python sleep）", expected: "无关键字过滤仍精确捕获任意孤儿并返回非零退出码" },
  { id: "T21", category: "Adversarial", scenario: "8 工具 JSON Schema 上下界/枚举 + 统一四字段错误契约（含空白 command、NUL cwd、未知工具）", expected: "全部 is_error=true、非空 hint 且 text == structured_content" },
  { id: "T22", category: "Lifecycle", scenario: "自然退出留同 SID 活子进程 → TTL 保留淘汰与 max_closed_sessions 上限淘汰（R3-2）", expected: "淘汰前自动清理同 SID 子进程，close_all() 后零遗留" },
  { id: "T23", category: "Adversarial", scenario: "自定义 SecurityConfig Streamable HTTP 严格动态 Schema、additionalProperties=false、非空字符串 anyOf 与反强转", expected: "9 组非法线缆调用均返 INVALID_ARGUMENT + 非空 hint，合法创建与终止通过" },
  { id: "T24", category: "Lifecycle", scenario: "Linux pidfd 原子发信 + FD 稳定（_leader_pidfd 归零）+ 三容器解耦自然退出与 TTL 淘汰", expected: "输出转入 RetainedSessionOutput、清扫留守 _pending_cleanups，淘汰后零泄漏" },
  { id: "T25", category: "Adversarial", scenario: "5 轮 run_command('printf END; exit')→隐式 read 零重放（含 stdio）+ 注入 ENOSYS pidfd 降级测试", expected: "0/5 重复回放（unread_bytes=0），ENOSYS 自动降级 starttime+os.kill 终止目标" },
];

export interface DebugLogItem {
  id: string;
  title: string;
  symptom: string;
  rootCause: string;
  fix: string;
}

export const DEBUG_LOGS: DebugLogItem[] = [
  {
    id: "DBG-01",
    title: "MCP Python SDK v2 API 重命名（mcp==2.4.1）",
    symptom: "初始探测报错 ModuleNotFoundError: mcp.server.fastmcp，客户端报 serverInfo / inputSchema 属性缺失。",
    rootCause: "mcp 2.x 将 FastMCP 迁移至 mcp.server.mcpserver.MCPServer，模型字段统一为 snake_case（server_info、structured_content、input_schema）。",
    fix: "切换 MCPServer 与 httpx2.AsyncClient 双元组流，并在 pyproject.toml 锁定 mcp>=2.0.0,<3.0.0。",
  },
  {
    id: "DBG-02",
    title: "交互式 Shell 启动首屏双回显噪音（Gate 2 实测发现）",
    symptom: "刚创建会话立即 run_command 时，第一行命令在输出中回显两次。",
    rootCause: "bash 尚未完成 readline 初始化与首屏 prompt 输出时即收到输入字节。",
    fix: "新增有界 wait_for_initial_ready(300ms/60ms) 且不推进 _last_read_cursor，既消除双回显又保持 cursor=0 可回放。",
  },
  {
    id: "DBG-03",
    title: "run_command 先写后校验副作用（P0-1）",
    symptom: "传 wait_ms=-1 返回 INVALID_ARGUMENT，但命令仍在 PTY 中执行并写出了文件。",
    rootCause: "读取参数校验发生在 PTY write() 之后。",
    fix: "抽离 _validate_read_params() 在任何写入前统一完成校验，T14 断言零文件副作用。",
  },
  {
    id: "DBG-04",
    title: "交互前台作业逃逸单 PGID 终止与 PID 复用窗口（P0-2）",
    symptom: "忽略 SIGHUP 的前台 Python 任务被 bash 放进新 PGID，单次 killpg 漏杀。",
    rootCause: "交互式 job-control 创建同 SID 下独立 PGID；仅凭历史 PID 整数也不具备身份校验。",
    fix: "扫描 tcgetpgrp + 同 SID 进程组，记录并复核 /proc/<pid>/stat 字段 22 starttime，增加 _sid_retired 退役保护。",
  },
  {
    id: "DBG-05",
    title: "畸形 Origin 触发 urlsplit 抛 ValueError 与非 ASCII Bearer 500（P1-1/P1-2）",
    symptom: "Origin: http://[localhost 抛未捕获 ValueError；Bearer \\xe9 在 str 模式 compare_digest 抛 TypeError。",
    rootCause: "urlsplit 对非法 IPv6 括号抛 ValueError；hmac.compare_digest(str, str) 仅接受 ASCII。",
    fix: "外层 try/except ValueError + 拒绝空端口/裸 ?/# 转 403；Bearer 统一转 UTF-8 bytes 比较转 401。",
  },
  {
    id: "DBG-06",
    title: "PR_SET_CHILD_SUBREAPER 期间过继已死孙进程暂留 Z 状态（P1-6）",
    symptom: "verify.sh 改用 subreaper 后，被测试杀死的孙进程在 pytest 运行期间短暂处于 Z 态。",
    rootCause: "开启 subreaper 后内核把已死孙进程过继给 supervisor 而非 PID 1，阻塞在 proc.wait() 导致未能即时回收。",
    fix: "在 run_step() 中循环非阻塞 waitpid(-1, WNOHANG) 仅回收已死孙进程（不碰活孤儿），测试结束后执行精确归属扫描。",
  },
  {
    id: "DBG-07",
    title: "自然退出后保留队列淘汰遗忘同 SID 存活子进程（R3-2）",
    symptom: "leader 自然 exit 0 而同 SID 子进程忽略 SIGHUP 存活；TTL 淘汰会话后 close_all() 失去清理目标。",
    rootCause: "reap_expired_once() 对 closed 会话仅做 pop，未先清扫存活同 SID 成员。",
    fix: "引入 _evict_closed_session_if_clean() 守卫，TTL/cap 淘汰前强制清理并核验 cleanup_complete，未清净不移出。",
  },
  {
    id: "DBG-08",
    title: "自定义 SecurityConfig 默认超时溢出与 PEP 563 动态 Schema 求值（R5）",
    symptom: "自定义 max_lifetime_sec_cap=600 下创建默认会话触发 3600 超限；嵌套注解受 PEP 563 影响无法求值局部变量。",
    rootCause: "SecurityPolicy.__init__ 未将默认超时钳位至紧缩上限；from __future__ import annotations 延迟求值。",
    fix: "初始化时钳位默认超时至配置上限，并通过 _harden_tool_contracts() + _StrictFuncMetadata 动态构建严格模型与 Schema。",
  },
  {
    id: "DBG-09",
    title: "活跃态→归档态游标快照竞态与 pidfd ENOSYS 降级缺口（R5-1 / R5-2）",
    symptom: "独立探针发现 run_command('printf END; exit') 后隐式 terminal_read 5/5 次重放已消费字节；注入 ENOSYS 时逐 PID 发信提前 return。",
    rootCause: "_watch_exit() 先于在途 read() 唤醒拷贝旧整数游标；_try_open_pidfd() 将 ENOSYS 与 ESRCH 混为一谈。",
    fix: "引入共享单调 ReadCursorState 交接给 RetainedSessionOutput，区分 ENOSYS/EOPNOTSUPP 降级至 starttime+os.kill；复跑 0/5 重放。",
  },
];

export interface BoundaryPair {
  area: string;
  enforcedNow: string;
  honestLimit: string;
  productionPath: string;
}

export const BOUNDARY_MATRIX: BoundaryPair[] = [
  {
    area: "文件系统与命令策略",
    enforcedNow: "启动期 --workspace-root realpath 严格校验，阻断 ../、绝对路径越界、外部符号链接与 NUL 字节；刻意不做正则命令黑名单。",
    honestLimit: "进入交互式 Shell 后命令拥有当前 OS 用户权限，workspace_root 不等同于内核 chroot/seccomp；且校验到 spawn 间存在极窄路径 TOCTOU。",
    productionPath: "在 Docker / Bubblewrap / 非特权 OS 用户中运行 Server，并以 dirfd 固定目录句柄消除路径竞态。",
  },
  {
    area: "进程树清理与隔离",
    enforcedNow: "三容器解耦追踪 + Linux os.pidfd_open/pidfd_send_signal 逐 PID 原子发信（遇 ENOSYS 降级 starttime+os.kill），覆盖 tcgetpgrp 与同 POSIX SID 成员。",
    honestLimit: "进程组级 os.killpg 仍非原子；主动调用 setsid() 脱离会话的后台 daemon 无法仅靠 SID 追踪。",
    productionPath: "结合 Linux cgroup v2 per-session 强杀与 PID namespace 封装不可信子进程树。",
  },
  {
    area: "传输鉴权与多租户",
    enforcedNow: "Streamable HTTP 默认绑定 127.0.0.1，UTF-8 bytes 常量时间 Bearer 鉴权 + 严格 urlsplit Origin 防 DNS Rebinding + 审计日志敏感输入脱敏。",
    honestLimit: "当前为单用户共享全局 Bearer Token，不含多租户会话所有权隔离与客户端断连自动归属绑定。",
    productionPath: "接入 JWT/OAuth 租户上下文，将 session_id 绑定至 (tenant_id, client_id) 并由独立网关终结 TLS。",
  },
  {
    area: "输出清洗与终端形态",
    enforcedNow: "单调游标 + 1 MiB Ring Buffer 防 OOM + UTF-8 多字节尾部对齐 + 单 chunk ANSI/OSC/CR 进度条折叠。",
    honestLimit: "跨 chunk 拆分的长 OSC 序列可能残留；面向行式命令、REPL、构建与确认提示，不以 vim/htop 全屏 ncurses TUI 或二进制流为目标。",
    productionPath: "引入每会话持久流式 ANSI 状态机（VT100 parser）及可选 base64 原始字节通道。",
  },
];

export const CLIENT_CONFIGS = {
  manus: {
    label: "Manus Custom MCP",
    transport: "Streamable HTTP (公网 HTTPS 转发已实测 5/5)",
    startupCommand:
      "/home/ubuntu/mcp-terminal-controller/.venv/bin/mcp-terminal-server --transport streamable-http --host 0.0.0.0 --port 8765 --auth-token <your-high-entropy-token> --allowed-hosts 127.0.0.1:*,localhost:*,<your-forwarded-host> --workspace-root /home/ubuntu/mcp-terminal-controller",
    configJson: JSON.stringify(
      {
        description:
          "Connect Manus to a persistent local POSIX PTY terminal controller over authenticated Streamable HTTP for interactive shells, REPLs, streaming builds, and clean process teardown.",
        mcpServers: {
          "terminal-controller": {
            url: "https://<your-forwarded-host>/mcp",
            headers: {
              Authorization: "Bearer <replace-with-high-entropy-token>",
            },
          },
        },
      },
      null,
      2
    ),
  },
  claudeCursor: {
    label: "Claude Desktop / Cursor",
    transport: "本地 stdio (JSON-RPC)",
    startupCommand:
      "/home/ubuntu/mcp-terminal-controller/.venv/bin/mcp-terminal-server --transport stdio --workspace-root /home/ubuntu/mcp-terminal-controller",
    configJson: JSON.stringify(
      {
        mcpServers: {
          "terminal-controller": {
            command: "/home/ubuntu/mcp-terminal-controller/.venv/bin/mcp-terminal-server",
            args: [
              "--transport",
              "stdio",
              "--workspace-root",
              "/home/ubuntu/mcp-terminal-controller",
            ],
          },
        },
      },
      null,
      2
    ),
  },
  verify: {
    label: "一键可复现验收",
    transport: "Linux PR_SET_CHILD_SUBREAPER + 27 项真实回归",
    startupCommand: "bash /home/ubuntu/mcp-terminal-controller/verify.sh",
    configJson: `# 1. 全量 27 项单元/安全/混沌/双传输 E2E/pidfd/动态严格 Schema 回归 + 官方 stdio walkthrough + 零泄漏检查
bash /home/ubuntu/mcp-terminal-controller/verify.sh

# 2. Manus Custom MCP 公网 HTTPS 端到端集成测试（5/5 用例）
/home/ubuntu/mcp-terminal-controller/.venv/bin/python /home/ubuntu/mcp-terminal-controller/examples/test_manus_integration.py`,
  },
};

export interface TalkTrackSection {
  id: string;
  duration: string;
  title: string;
  paragraphs: string[];
}

export const INTERVIEW_TALK_TRACK: TalkTrackSection[] = [
  {
    id: "opening",
    duration: "0:00 – 0:30",
    title: "一、30 秒开场定位",
    paragraphs: [
      "这道题的目标是让 AI Agent 通过 MCP 协议稳定控制本地终端会话，而不是简单包一层单次 subprocess.run。我用 Python 3.12 和官方 mcp 2.x SDK 实现了一个持久 POSIX PTY 的 MCP Server，提供 8 个正交工具和 terminal://sessions 只读资源，同时支持本地 stdio 和带鉴权的远程 Streamable HTTP（已打通公网 HTTPS 转发接入 Manus 客户端的实测）。",
      "全量 verify.sh 跑通 27 项真实测试与官方客户端演示，经过五轮全新上下文独立审查从 3.17 迭代到六维均衡 4.50 / 5.0（D1–D6 全 4.5、0 P0 / 0 P1、零进程与 FD 泄漏）后正式签收冻结。",
    ],
  },
  {
    id: "tradeoffs",
    duration: "0:30 – 1:45",
    title: "二、4 个核心技术权衡",
    paragraphs: [
      "第一，真 POSIX PTY + 1 MiB 有界 Ring Buffer + 单调字节游标（放弃 PIPE 和无限日志）：PIPE 无法还原 REPL、密码关闭 ECHO 和 Ctrl+C 语义；无限内存会被构建刷屏打爆 OOM。有界环形缓冲配合单调递增字节偏移 cursor，满容只丢最旧字节不阻塞子进程，并显式上报 truncated 与 dropped_bytes，同时处理 UTF-8 多字节尾部对齐与 ANSI/CR 进度条折叠。",
      "第二，wait_ms + settle_ms 静默收敛 + 双会话模式（放弃脆弱的 Shell 哨兵标记）：拼接 echo __DONE__ 在进入 REPL 或遇到 y/n 提示时会失效且污染输出。静默收敛窗口适配交互提示和快命令，长任务返回 settled=false + next_cursor 无缝衔接 terminal_read 流式拉取；短任务可用直接命令模式拿到精确 exit_code。",
      "第三，三容器显式解耦 + Linux pidfd 原子发信：将状态拆为 _active_sessions、纯只读 _retained_outputs（共享 ReadCursorState 无损交接默认游标、零 OS fd）与 _pending_cleanups（独立 SessionProcessTracker）。逐 PID 发信优先用 os.pidfd_open + signal.pidfd_send_signal，遇 ENOSYS 自动降级 starttime+os.kill；淘汰前未清净绝不移出跟踪责任。",
      "第四，Schema 约束前置 + 单一四字段错误契约：8 个工具的上下界与 18 项 special_key 枚举直接暴露在 JSON Schema，并通过 TerminalMCPServer 把 Pydantic 校验失败、未知工具与业务错误全部统一到 is_error=true + {ok, error_code, message, hint} 四字段信封。",
    ],
  },
  {
    id: "boundaries",
    duration: "1:45 – 2:25",
    title: "三、诚实的架构边界与 Non-Goals",
    paragraphs: [
      "我刻意不做正则命令黑名单，因为 base64 或变量拼接一行就能绕过，反而制造虚假安全感；我选择硬启动期边界（workspace_root realpath 防逃逸、剥离宿主敏感 env、sensitive=true 审计脱敏、Bearer + Origin 防护）。",
      "同时坦诚定位它是可信单用户应用层控制器，不等同于 OS 容器隔离：用户态 /proc 到 kill 仍有极窄非原子窗口，主动 setsid() 脱离会话的 daemon 也超出应用层范围。生产面向不可信 Agent 时，应将整个 Server 跑在 Docker / Bubblewrap / Linux cgroup v2 + PID namespace + pidfd 隔离层内；跨 chunk ANSI 状态机、HTTP 多租户与全屏 ncurses TUI 也明确列为延期 P2。",
    ],
  },
  {
    id: "stories",
    duration: "2:25 – 3:00",
    title: "四、3 个最加分的真实排错与止损判断",
    paragraphs: [
      "第一个坑是畸形 Origin：换成 urlsplit 修掉前缀绕过后，独立测试输入 http://[localhost 直接在 urlsplit 内部抛 ValueError，最终外层包裹异常并拒绝空端口/裸 ?/# 全部稳转 403。",
      "第二个坑是自然退出后保留淘汰遗忘同 SID 子进程：leader 正常 exit 0 但子进程忽略 SIGHUP 继续运行，TTL 淘汰会话后 close_all() 彻底失去目标；通过引入淘汰前清理守卫 _evict_closed_session_if_clean() 彻底闭环。",
      "第三个亮点是真实竞态闭环与止损：第五轮拆分 RetainedSessionOutput 后，独立探针抓出 run_command('printf END; exit') 退出瞬间游标拷贝重放竞态，我们用共享 ReadCursorState 无损交接在 5/5 实测归零；最终在 27/27 全绿、六维均衡 4.50/5.0 时果断冻结。",
    ],
  },
];
