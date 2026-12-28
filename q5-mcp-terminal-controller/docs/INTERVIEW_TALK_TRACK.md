# 面试复盘口述稿 — MCP Server 终端控制器 (`mcp-terminal-controller`)

> 适用场景：2–3 分钟项目主陈述 + 面试官深挖技术权衡与安全边界时的直接应答。语言按自然口语组织，不堆术语。

---

## 一、30 秒开场定位（为什么做、做成什么样）

这道题的目标是让 AI Agent 通过 MCP 协议稳定控制本地终端会话，而不是简单包一层单次 `subprocess.run`。我用 Python 3.12 和官方 `mcp 2.x` SDK 实现了一个持久 POSIX PTY 的 MCP Server，提供 8 个正交工具和 `terminal://sessions` 只读资源，同时支持本地 `stdio` 和带鉴权的远程 `Streamable HTTP`（已打通公网 HTTPS 转发接入 Manus 客户端的实测）。全量 `verify.sh` 跑通 27 项真实测试与官方客户端演示，经过五轮全新上下文独立审查从 `3.17` 迭代到六维均衡 **`4.50 / 5.0`（D1–D6 全 4.5、0 P0 / 0 P1、零进程与 FD 泄漏）** 后正式签收冻结。

---

## 二、4 个核心技术权衡（怎么选、放弃了什么、为什么）

### 1. 真 POSIX PTY + 有界 Ring Buffer + 单调字节游标（放弃 `subprocess(PIPE)` 和无限日志）
* **权衡**：如果用管道（`PIPE`），Python REPL、`y/n` 确认、密码关闭 `ECHO`、`Ctrl+C` 信号和 `isatty()` 缓冲都会失真；如果把输出无限塞进内存，一条 `yes` 或构建刷屏就能把 Server 打爆 OOM。
* **做法**：每个会话用 `pty.openpty()` + `os.setsid()` 独立建进程组，后端用 1 MiB 有界 Ring Buffer 配合**单调递增字节偏移 `cursor`**。输出超容时只丢最旧字节，不阻塞子进程，并在读取时显式返回 `truncated=true` 和 `dropped_bytes`，同时做 UTF-8 多字节尾部对齐和 ANSI/OSC/`\r` 进度条清洗。

### 2. `wait_ms + settle_ms` 静默收敛 + 双会话模式（放弃脆弱的 Shell 哨兵标记）
* **权衡**：很多终端封装会在命令后拼一个 `; echo __DONE__$?` 来抓完成态，但在进入交互式 REPL、遇到密码提示或命令卡住时哨兵立刻失效，还污染屏幕。
* **做法**：`terminal_run_command` 用“最长等待 `wait_ms` + 输出安静 `settle_ms`”自动判断当前轮次收敛；没跑完就返回 `settled=false` 和 `next_cursor`，让 Agent 无缝切到 `terminal_read` 继续增量流式拉取。同时在 `create_session` 里支持直接命令模式，给短任务精确的 `exit_code`。

### 3. 活跃配额与关闭保留缓冲解耦 + 会话树清理（放弃单次 `killpg` 与立即销毁）
* **权衡**：进程一退出就把会话删掉，Agent 根本看不到最后一段报错日志；反过来如果退出的会话继续占着活跃并发槽位，又会拖死配额。另外，交互式 `bash` 会把前台任务放到同 SID 的另一个 PGID 里，只杀 leader 的 PGID 会漏掉忽略 `SIGHUP` 的子进程。
* **做法**：把状态拆成三个解耦容器：`_active_sessions`（活跃 PTY）、`_retained_outputs`（纯只读 `RetainedSessionOutput`，通过共享单调 `ReadCursorState` 无损交接默认游标，不持有 OS fd）与 `_pending_cleanups`（独立的 `SessionProcessTracker`）。逐 PID 发信号优先采用 Linux 核态原子句柄 `os.pidfd_open` + `signal.pidfd_send_signal`，遇到 `ENOSYS` 自动降级到 `/proc/<pid>/stat` 第 22 字段 `starttime` 核验 + `os.kill`；保留队列因 TTL 或上限淘汰前先确认清理完毕，未清净绝不丢弃跟踪责任。

### 4. Schema 约束前置 + 单一四字段错误契约（放弃纯运行时报错与分裂错误格式）
* **权衡**：如果参数边界只写在运行时代码里，Agent 只能靠试错碰壁；如果框架层校验走纯文本异常、业务错误走 JSON 对象，调用方解析非常脆弱。
* **做法**：把全部 8 个工具的数值上下界（随 `SecurityConfig` 动态同步）、`additionalProperties: false`、`terminal_write` 非空字符串 `anyOf` 以及 18 个 `special_key` 枚举直接声明到 JSON Schema，绕过 SDK 字符串隐式强转（拒收 `"10"`/`"true"`/`cols=True`），并通过 `TerminalMCPServer` 把 Pydantic 校验失败、未知工具和业务 `TerminalError` 统一收口到 `is_error=true` + `{ok, error_code, message, hint}` 四字段契约。

---

## 三、诚实的架构边界与 Non-Goals（为什么刻意不做 + 生产怎么演进）

面试时主动说透边界比吹“绝对安全”更有说服力：

1. **刻意不做正则命令黑名单**：`base64`、变量拼接、解释器一行代码都能轻松绕过，正则黑名单只会制造虚假安全感。我选择做清晰的启动期边界（`--workspace-root` `realpath` 防 `../` 与符号链接逃逸、剥离宿主 `*_KEY`/`*_SECRET`/`*_TOKEN` 环境变量、`sensitive=true` 审计脱敏、HTTP 常量时间 UTF-8 Bearer 鉴权 + 严格 `Origin` 防 DNS Rebinding）。
2. **定位是可信单用户应用层控制器，不等同于 OS 容器隔离**：一旦进入交互式 Shell，子进程拥有当前 OS 用户权限；虽然逐 PID 发信号已升级为 Linux `pidfd` 原子句柄，但进程组级 `os.killpg` 仍非原子，主动 `setsid()` 脱离会话的后台 daemon 也超出应用层控制。生产环境面向不可信 Agent 时，正确做法是把整个 Server 放进 Docker / Bubblewrap / Linux cgroup v2 + PID namespace 中运行。
3. **其余明确延期的 P2 项**：跨 chunk 有状态 ANSI/OSC 状态机、`dirfd` 固定目录消除 `cwd` 校验到 `spawn` 的路径竞态、Streamable HTTP 多租户会话所有权绑定、全屏 ncurses TUI（`vim`/`htop`）以及无损二进制输出。

---

## 四、最加分的 3 个真实工程收口案例（面试官追问“遇到最难的坑”时用）

1. **畸形 `Origin` 触发 `urlsplit` 异常**：最初换用 `urllib.parse.urlsplit` 修好了前缀绕过，但独立测试输入 `http://[localhost` 直接在 `urlsplit` 内部抛出 `ValueError`。后来统一包裹 `try/except ValueError` 并拒绝空端口/裸 `?`/`#`，全部稳定返回 `403` 零 `500`。
2. **自然退出后保留队列淘汰遗忘同 SID 子进程**：显式调用 `terminate_session` 早就测通了，但第三轮独立探针构造了一个“leader 自然 `exit 0`、同 SID 子进程忽略 `SIGHUP` 继续活”的场景，等 TTL 淘汰会话后 `close_all()` 彻底丢失目标。修复方案是把“清理存活成员”写进淘汰前置守卫 `_evict_closed_session_if_clean()`，清理未完成绝不移出跟踪表。
3. **活跃态切归档态的游标竞态与零关键字泄漏止损**：第五轮重构把输出拆成 `RetainedSessionOutput` 后，独立探针立刻抓出一个真实竞态——`run_command("printf END; exit")` 期间 `_watch_exit()` 先拷贝了旧整数游标，导致下一次隐式 `terminal_read` 重复回放已消费字节；引入共享 `ReadCursorState` 无损交接后 5/5 归零。配合 `PR_SET_CHILD_SUBREAPER` 零关键字归属验证，在六维均衡 `4.50 / 5.0`、27/27 全绿、0 P0/P1 时果断冻结收口。
