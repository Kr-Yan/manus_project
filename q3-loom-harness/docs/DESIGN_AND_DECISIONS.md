# Design & Key Decisions — LoomHarness

## 1. Goal & Scope Control
- **Core User Loop**: 用户在本地运行自研 AI Agent Harness（Web 控制台 + 同源 CLI），安装/配置/启停/卸载独立进程隔离的插件，并在多步真实任务执行中途热修改插件配置或开关插件，保持已持久化的任务上下文与 Checkpoint 快照连续可续跑；同时通过故障与权限边界探针插件验证宿主故障隔离与应用层守卫行为。
- **Timebox**: 75 min total（门禁 1: 5m ｜ 核心+沙箱+3插件: 20m ｜ Web 控制台与门禁 2: 20m ｜ CLI+自测+排错: 15m ｜ 独立面试官质检+单轮精修: 15m）。
- **P0 (Must Ship)**:
  - 自研 `AgentLoop` 有限状态机（`IDLE / RUNNING / AWAITING_APPROVAL / PAUSED / COMPLETED / FAILED`），支持 `Auto Run`、`Step-by-Step` 与 `Pause/Resume`。
  - SQLite WAL 六表持久化（`sessions`, `checkpoints`, `approvals`, `events`, `plugins`, `runtime_meta`），Step 边界原子提交、单调版本计数与重启自愈。
  - 任务中途热插拔不丢状态：Step 边界重算活跃 Tool Registry / Hook Chain，并向下一轮 LLM 注入 `Runtime Plugin/Policy Update` 上下文同步提示。
  - 双层进程隔离沙箱：独立子进程组（`start_new_session=True`）+ 环境变量严格白名单（零密钥泄漏）+ `rlimit` 资源配额 + 硬超时 `os.killpg(SIGKILL)` + PEP 578 `sys.addaudithook` 路径/网络/子进程守卫 + RPC 通道与 `stdout` 分离。
  - 3 个真实插件包：`workspace-ops`（预装，真实工作区读写搜索）、`policy-guard`（预装，拦截审批/脱敏/限流，`fail_closed`）、`rogue-probe`（位于 `plugin_catalog/` 供演示完整安装/卸载闭环，含 4 个越权/窃密/卡死/崩溃探针）。
  - 单端口本地 Web 控制台（三栏精密工坊布局、SSE 断线重放、审批卡片、插件热控与故障演练面板）+ 精简同源 CLI（`loom`: `serve` / `plugins` / `run` / `verify`）。
  - 一键可复现验证脚本 `verify.sh`。
- **P1 (Stretch)**:
  - 支持在 UI 中指定任意本地路径安装自定义插件包（含 Manifest 校验反馈）。
  - Checkpoint 时间线展示相邻 Step 间的插件配置变更 Diff 摘要。
  - 窄屏响应式适配优化。
- **Non-Goals (Explicitly Excluded & Why)**:
  - **全量多租户容器/VM 沙箱（Docker / Firecracker / seccomp-bpf / PID Namespace / cgroup v2）**：当前已无特权接入 **Linux Landlock LSM（文件系统+TCP 内核白名单）+ `PR_SET_NO_NEW_PRIVS` + `CLONE_NEWUSER|CLONE_NEWNET` 网络命名空间** 作为第一道内核防线，但仍明确不做重型多租户 VM/seccomp/cgroup 编排，并在不支持 Landlock 的内核上诚实回退并披露。
  - **历史 Checkpoint 回滚分叉重跑（Fork/Time-Travel）**：按用户确认放入 P1/Non-Goals，避免状态分叉树挤占核心闭环与测试时间。
  - **在线插件市场 / PKI 签名 / 多租户鉴权 / 多 Agent 并发编排**：本题聚焦单机本地 Harness 核心与插件治理。

## 2. Architecture Overview
```text
Local Web Console (React + TS + SSE) <--> 同源 CLI (`loom`)
                    | HTTP REST + SSE (Last-Event-ID replay)
                    v
      LoomHarness Core (FastAPI + Python 3.12, Zero external Agent Framework)
  +------------------+  Step 边界热刷新 + Context Sync  +--------------------+
  |  AgentLoop FSM   | <------------------------------> |   PluginManager    |
  | Live(gpt-6.1-sol)|                                  | catalog/install/rm |
  | + Deterministic  |                                  | config/toggle/rev  |
  +--------+---------+                                  +---------+----------+
           | before_tool_call -> execute_tool -> after_tool_result|
           v                                                      v
  +------------------+                                  +--------------------+
  | CheckpointStore  | (SQLite WAL: 6 tables)           | PluginSandboxHost  |
  | sessions/steps/  |                                  | - Clean ENV        |
  | approvals/events |                                  | - rlimit + killpg  |
  +------------------+                                  | - NDJSON JSON-RPC  |
                                                        | - sys.addaudithook |
                                                        +--+------+-------+--+
                                                           v      v       v
                                                    workspace  policy   rogue
                                                      -ops     -guard   -probe
```
核心原则是**「宿主持有全部任务状态，插件作为无状态独立子进程」**。每次 Step 边界在单一 SQLite 事务中提交消息历史、挂起队列与插件快照；运行中途修改插件配置或启停插件立即落盘并递增 `config_revision`，下一 Step 入口自动刷新工具集、拦截链并向 LLM 注入简短策略变更提示。

## 3. Key Decisions & Trade-offs (ADR)
| Decision | Chosen Option | Rejected Alternative | Rationale & Trade-off | Human Override / Note |
| :--- | :--- | :--- | :--- | :--- |
| D1: 产品形态 | 本地单端口 Web 控制台（React+TS）+ 精简同源 CLI | 纯终端 TUI | Web 端对审批卡片、实时时间线、插件配置热改与状态灯更直观；同源 CLI 便于脚本验证 | 确认 Option A；要求 CLI 仅保留 4 个核心子命令防止范围膨胀 |
| D2: Agent Loop 与持久化 | 自研 FSM + SQLite WAL 6 表 + 双模式 Planner（`gpt-6.1-sol` + Deterministic） | 纯内存循环 / 外部 LangGraph 框架 | 完全自研零套壳；WAL 支持 SSE 并发读与断线重放；`runtime_meta` 维护单调版本；避开 `gpt-6-luna` 28.7% 漏报工具错误的目录缺陷 | 确认 Option A；补充要求：中途热插拔后向 LLM 注入 `Runtime Plugin/Policy Update` 提示 |
| D3: 插件集合与安装闭环 | `workspace-ops` + `policy-guard` 预装，`rogue-probe` 放 `plugin_catalog/` 按需安装 | 全部预装 / Shell 命令插件 | 真实体现「执行 + 治理 + 故障」三类能力且闭环覆盖安装/卸载；避免 Shell 副作用不可控 | 确认 Option A；Checkpoint 仅做查看快照与 Diff，回滚分叉放入 Non-Goals |
| D4: 插件沙箱隔离 | 无特权 Linux Landlock LSM + `CLONE_NEWUSER\|CLONE_NEWNET` + `PR_SET_NO_NEW_PRIVS` + 独立进程组/Clean ENV/`rlimit`/`killpg` + `sys.addaudithook` + stdout/RPC 分离 | 同进程 `importlib` | 内核层 Landlock+NetNS 拦截原生 C/`libc` 越权文件与网络访问，应用层 PEP 578 做细粒度 `.env`/敏感路径防线与跨平台降级，真实隔离态动态回显到 API/UI | 门禁 1 确认为 Option A，后续在 Option B 中实测宿主 Linux 6.18 支持 Landlock ABI v7 + 无特权 NetNS 后无痛升级接入内核层 |
| D5: 拦截插件故障降级 | 安全拦截类默认 `fail_closed` | `fail_open` | 防止安全门禁在故障/攻击下被静默绕过，同时允许 UI 一键显式禁用解阻 | 用户明确拍板确认 `fail_closed` |
| D6: 审批挂起态改策略 | 保留当前审批卡片 + 高亮策略已更新提示，后续 Step 按新策略生效 | 静默自动批准执行 | 最小惊讶原则与完整审计链 | 用户明确拍板确认 |

## 4. Edge Cases, Security, Privacy & Product Boundaries
- **Edge & Failure Modes**:
  - 插件死循环/阻塞：独立进程组硬超时（默认 3s）后 `os.killpg(pgid, SIGKILL)` + `wait()`，零僵尸/孤儿进程，返回 `PLUGIN_TIMEOUT` 给上下文，会话保持活跃。
  - 插件崩溃/非零退出/畸形协议/超大帧（>1 MiB）：宿主捕获并标记 `CRASHED`，不中断宿主服务与其他插件，历史 Checkpoint 零损坏。
  - 审批等待期间工具插件被热禁用/卸载：恢复执行前二次校验插件活跃态，返回结构化 `PLUGIN_UNAVAILABLE`，让 Agent 感知能力变化。
  - 宿主异常重启：启动恢复将残留 `RUNNING` 会话安全降级为 `PAUSED` 并追加 `RECOVERED_AFTER_RESTART` 事件。
- **Security & Privacy Controls**:
  - 宿主密钥（`OPENAI_API_KEY`、`OPENAI_API_BASE`）仅存在于宿主进程，严禁传入任何子进程 `env`，严禁写入 SQLite 或前端响应。
  - `sys.addaudithook` 在加载插件代码前激活：仅放行 Python stdlib/site-packages、插件自身目录、Manifest 声明的 `workspace_root` 只读；写入仅限 `fs_write` 白名单；显式阻断宿主源码目录、`loom.db`、`.env`、`.secrets`、`/etc/passwd`、`~/.ssh` 以及未声明的网络与子进程调用。
  - `policy-guard` 的 `after_tool_result` 在落盘与喂给 LLM 前实时脱敏 API Key / Bearer Token / 私钥片段 / 邮箱。
- **Honest Product Boundaries**:
  - 在支持无特权 Landlock LSM（Linux 5.13+，本环境实测 Linux 6.18 Landlock ABI v7）的宿主上，插件子进程优先启用 **Linux 内核 Landlock 文件/TCP/ABI v6+ 跨进程信号与抽象 Unix Socket 域隔离（`LANDLOCK_SCOPE_SIGNAL | LANDLOCK_SCOPE_ABSTRACT_UNIX_SOCKET`）+ `PR_SET_NO_NEW_PRIVS` + `CLONE_NEWUSER|CLONE_NEWNET` 网络命名空间**（绕过 Python 审计钩子的原生 `libc.open`/`openat`/`libc.link`/`libc.kill(host_pid, 0)`/raw TCP & UDP 均被内核分别以 `EACCES`/`EXDEV`/`EPERM`/`ENETUNREACH` 拒绝，见 `T15`），再叠加 PEP 578 `sys.addaudithook` 做细粒度敏感文件名守卫与跨平台降级。仍需诚实说明：当前不含 PID namespace、seccomp-bpf 系统调用白名单与 cgroup v2 多进程内存账本；在无 Landlock 的系统上会自动降级为 `App-Layer Guard` 并在 `/api/plugins` 与 UI 中如实显示。
  - 脱敏规则基于正则模式匹配且仅作用于开启 `policy-guard` 时的标准 `AgentLoop` 工具返回路径（不覆盖用户原始输入或显式禁用治理插件的场景），不能保证识别所有未知格式的敏感信息。
  - `/api/probes/run` 仅允许 `kind="probe"` 诊断探针插件（对能力/拦截插件返回 HTTP 403），避免绕过 `AgentLoop` 治理管道。

## 5. AI Workflow & Human Judgment Notes
- Gate 1 方案评审阶段，经人工追问明确了 6 态 FSM 流转与 SQLite DDL（初版 5 表，Gate 3 补充 `runtime_meta` 持久化单调版本共 6 表），并在编码前主动排查并确认了 5 项工程加固与 3 项关键安全/交互取舍（`fail_closed`、审批挂起不静默自动放行、热插拔 LLM 上下文同步、审计钩子精准白名单防自锁、CLI 精简守盒）。
