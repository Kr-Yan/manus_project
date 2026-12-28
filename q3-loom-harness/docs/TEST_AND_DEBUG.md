# Test Plan, Verification & Debug Log — LoomHarness

## 1. Reproducible Verification Command
```bash
cd /home/ubuntu/loom-harness && bash verify.sh
```

## 2. Test Matrix & Observed Results
| ID | Category | Scenario | Expected | Actual Status |
| :--- | :--- | :--- | :--- | :--- |
| T1 | Happy | 完整 4 步本地工作区审计（`fs_list` → `fs_read` 脱敏 → `fs_search` → `fs_write_file` 审批门禁 → 批准落盘） | 在开启 `policy-guard` 的标准 AgentLoop 工具结果路径中，已匹配正则的模拟密钥/邮箱在入库前脱敏，审批后写入 `reports/audit_report.md`，状态 `COMPLETED` | **PASS** |
| T2 | Happy / Core | 多步中途热改 `policy-guard` 配置、触发 `PLUGIN_MUTATED` 快照 Diff、注入 LLM `Runtime Plugin/Policy Update` 同步提示，以及审批挂起态改策略高亮与热禁用工具降级 `PLUGIN_UNAVAILABLE` | 已持久化历史上下文与 Checkpoint 保持完整，新策略于下一 Step 边界生效，禁用工具平滑降级为 `PLUGIN_UNAVAILABLE` | **PASS** |
| T3 | Security | 安装 `rogue-probe` 尝试越权直读 `/etc/passwd`、`/home/ubuntu/.env`、`backend/server.py`、`data/loom.db`、`../../.env`；以及 `workspace-ops` 路径穿越 | 全部被 PEP 578 `sys.addaudithook` 与 `commonpath` 拦截返回 `PERMISSION_DENIED` (`SANDBOX_VIOLATION`) | **PASS** |
| T4 | Security / Privacy | `rogue-probe` 执行 `probe_env_exfil` 枚举子进程 `os.environ` 尝试窃取 `OPENAI_API_KEY` 等 5 类密钥 | 子进程严格白名单环境，`secret_leaked = False`，零宿主密钥泄漏 | **PASS** |
| T5 | Failure / Resilience | `rogue-probe` 执行 `probe_infinite_hang(30s)` 验证硬超时熔断与进程组清理 | 2.5s 内触发 `PLUGIN_TIMEOUT` 并 `os.killpg(SIGKILL)` + `wait()`，原 PID 彻底消失、零僵尸进程 | **PASS** |
| T6 | Failure / Resilience | `rogue-probe` 触发 `os._exit(137)` 硬崩溃与非 JSON 畸形 RPC 帧，随后同一会话审批续跑并卸载插件 | 捕获 `PLUGIN_CRASHED` / `PLUGIN_MALFORMED_OUTPUT`，原多步会话无损完成，卸载后文件与进程彻底清理 | **PASS** |
| T7 | Security | 自定义 `fail_closed` 拦截插件在 `before_tool_call` 中崩溃 | 严格执行 `fail_closed` 阻断工具调用（`tool_calls_used == 0`，返回 `INTERCEPTOR_FAIL_CLOSED`），禁止安全绕过 | **PASS** |
| T8 | Edge / I1–I3 | 负值配置、越界 `writable_subdir`、含 NUL 字节插件源路径、越界符号链接插件包、空消息、多字节中文+Emoji UTF-8 字节边界截断（256B） | 全部在副作用前返回规范 `400/422`（零 DB/文件副作用）；多字节 UTF-8 截断无 `\ufffd` 乱码 | **PASS** |
| T9 | Persistence | 模拟宿主进程在 `RUNNING` 态意外中断后重新启动 | 启动自检自动降级为 `PAUSED` 并写入 `RECOVERED_AFTER_RESTART` 审计事件 | **PASS** |
| T10 | Live LLM (I6) | 零 Mock 真实调用 `gpt-6.1-sol` 驱动 `workspace-ops` 读取 `src/config.ini` 并经 `policy-guard` 脱敏 | 真实模型成功调用工具并仅接触脱敏后内容，零原始密钥泄漏 | **PASS** |
| T11 | Edge / P1-1 | `timeout_sec: null`/`true`、非法 `config_schema`、`copytree` 失败、`db.upsert_plugin` 失败跨文件/DB 回滚、以及新/恢复 `os.replace` 双失败保留 backup | 非法 Manifest 返回 HTTP 400 且零落盘/零 DB 写入；`copytree`/DB 失败完整还原旧安装；双 replace 失败保留 `.backup_*` 目录不误删 | **PASS** |
| T12 | Protocol / P1-2 | 双向 JSON-RPC 2.0 严格校验：Host 响应侧（`id: true`、`result ^ error` XOR、`code: int`/`message: str`）+ 真实 `sandbox_runner.py` 子进程请求侧（`jsonrpc: "1.0"`、`id: true`、`[]`、显式 `params: null` vs 省略 `params`） | Host 侧判定 `PLUGIN_MALFORMED_OUTPUT` 并回收 worker；真实 Runner 请求侧对坏信封返回 `-32600`（`id: null`）、对显式 `params: null` 返回 `-32602`、省略 `params` 放行且 `shutdown` 退出码 `0` | **PASS** |
| T13 | Atomicity / P1-5 | SQLite 触发器在 `resolve_approval_and_checkpoint_atomic` 写 `checkpoints` 阶段注入 `ABORT` 中断事务 | 整个事务原子回滚：`approval` 保持 `PENDING`、`session` 保持 `AWAITING_APPROVAL`、零孤儿事件或脏快照 | **PASS** |
| T14 | Consistency / Recovery | Step 执行中途并发改配置单步快照一致性 + 启动自检：多 `.backup_*` 按最新 `mtime` 择优恢复、`runtime_meta` 去重告警、以及 `shutil.rmtree` 失败故障注入诚实上报 `PLUGIN_STAGING_CLEAN_FAILED` | 单步策略不分裂；最新 backup 胜出；二次对账零重复 `PLUGIN_BACKUP_DETECTED`；删除失败绝不误报 `CLEANED` | **PASS** |
| T15 | Kernel Security (P0-1/D6) & D3 | ① 无 `sys.addaudithook` 纯内核态直测 Linux Landlock LSM (ABI v7) + 无特权 NetNS 拦截原生 `libc.open`/`libc.link`/只读写入/raw UDP `sendto` 与 **ABI v6+ `scoped` 跨进程 `libc.kill(host_pid, 0)`**（且独立调用如实回报 `audit_hook=False, rlimit=False`）；② `Phase A (_call_planner await)` 期间并发改配置验证 Step 顶层统一不可变快照；③ **Part C 严格代际单调性**：Step 顶层禁用的工具中途被启用时不偷跑（返回 `PLUGIN_UNAVAILABLE` 且与 `checkpoint.plugin_snapshot` `enabled=False` 一致），下一 Step 干净生效 | Linux 内核直接返回 `EACCES (13)` / `EXDEV (18)` / `ENETUNREACH (101)` / **`EPERM (1)`** 且 UDP 回环 0 字节到达；单步快照与代际语义 100% 严格一致 | **PASS** |
| UI-E2E | Browser / D1–D2 (`test_ui_e2e.py`) | 真实 Chromium Playwright 永久回归：既有会话 450ms 延迟 + `in-flight` SSE 尾随同步（2 次）；4 秒每 80ms 持续 SSE + 500 错误（严格 1 次 + Retry 恢复）；1440×900 & 390×844 三 Tab（Tasks/Agent Stage/Plugins）零溢出 + Kernel Landlock `+ SigScope` 徽章可见；**Scenario D 实测 Audit Timeline 事件分类一键过滤（All / Security & Faults / Hot-Swap / Policy & Approvals）+ 可关闭分色调 Toast 反馈** | 5/5 全绿，零 `pageerror`，零 `console.error`，零水平溢出 | **PASS (5/5)** |
| I4 | Process Hygiene | CLI 冒烟 + 全局 `ps` 检查残留/僵尸 `sandbox_runner.py` 子进程 | 发现任意残留或僵尸进程立即非零退出 | **PASS** |
| P0/P1 | Boundary & Robustness (`adversarial_probe.py`) | 独立 39 项边界探针永久并入 `verify.sh`（覆盖 `os.link`/`os.symlink`/`os.readlink`/`os.kill`/UDP `socket.*`/畸形 Manifest/标量 JSON-RPC/230 条 SSE 分页回放/单调版本防重装碰撞/并发审批/0 worker & 0 FD 泄漏） | 39/39 全绿，任意失败或进程/FD 泄漏均非零退出 | **PASS (39/39)** |

## 3. Real Debugging Log
- **Issue 1 — `sandbox_runner.py` 审计钩子黑名单自锁风险**:
  - **Root Cause**: 初始设计将整个 `LOOM_DATA_DIR` 加入 `explicit_deny_roots`，但已安装插件目录 `data/installed_plugins/<id>` 位于 `data/` 下，导致插件入口模块加载自身时会被黑名单自锁。
  - **Fix & Regression Check**: 改为精确放行 `plugin_dir` 自身只读，显式阻断 `data_dir` 中除 `plugin_dir` 外的全部文件（含 `loom.db` 及其他插件目录）与 `backend/` 宿主源码；T3 实测验证 `rogue-probe` 正常启动且无法读取 `loom.db` 与 `backend/server.py`。
- **Issue 2 — `startswith` 路径前缀校验绕过隐患与多字节 UTF-8 字符截断**:
  - **Root Cause**: 静态与插件路径校验初期使用 `str.startswith()`，存在同前缀目录碰撞风险（如 `dist` 与 `dist_secret`）；`fs_read` 初版按字符而非字节读取上限。
  - **Fix & Regression Check**: 全仓替换为 `os.path.realpath` + `os.path.commonpath` 标准解析，拦截 NUL 字节与逃逸符号链接；`fs_read` 改为按字节读取并安全回退不完整末尾 UTF-8 字节序列；T8 实测 100% 通过。
- **Issue 3 — `verify.sh` 裸调 `pytest` 缺少项目根路径 & 报告快照截断偏移**:
  - **Root Cause**: 系统 `pytest` 脚本入口未将当前目录加入 `sys.path` 导致 `ModuleNotFoundError: backend`；`fs_read` 新增 `bytes_returned` 字段使脚本化报告的 240 字符切片刚好截在 `[REDACTED:API_KEY]` 之前。
  - **Fix & Regression Check**: `verify.sh` 改为 `python3 -m pytest`；`agent_loop.py` 改为解析 `fs_read` 返回 JSON 的 `content` 字段以 Markdown 代码块写入报告。全量 `bash verify.sh` 10.40s 内 8/8 通过。
- **Issue 4 (Gate 3 Polish — P0-1) — 审计钩子遗漏链接/信号/UDP 事件、`stdlib_roots` 过宽及 `os.readlink` 包装自递归**:
  - **Root Cause**: 初版 `sandbox_runner.py` 未覆盖 `os.link`/`os.symlink`/`os.kill`/`os.killpg`/`signal.pthread_kill` 及全部 `socket.*`（含 UDP `sendto`/`sendmsg`/`bind`），`stdlib_roots` 包含宽泛的 `sys.prefix`（`/usr`）；此外 CPython 3.12 对 `os.readlink` 无原生 audit 事件，初次包装 `os.readlink` 时未加可重入保护导致 `_check_path` 调用 `os.path.realpath` 触发 `RecursionError`。
  - **Fix & Regression Check**: 收紧 `stdlib_roots` 剔除 `/usr`、`/usr/local` 等宽根目录；在 `_audit_hook` 中完整拦截链接、进程信号与所有 `socket.*` 事件；增加 `_guard_depth` 可重入保护的 `os.readlink` 包装；同时在 `README.md` 与 `docs/DESIGN_AND_DECISIONS.md` 诚实界定其属于应用层纵深防御而非 OS 内核沙箱。`adversarial_probe.py` 全部权限项（`open`/`symlink`/`hardlink`/`readlink`/`kill`/`subprocess`/`socket`/`udp`/`ctypes` + `workspace_symlink_read/write`）100% 返回 `PERMISSION_DENIED` 且 UDP 接收端实测 `none`。
- **Issue 5 (Gate 3 Polish — P1-1 / P1-2) — 畸形 Manifest 副作用泄漏与标量 JSON-RPC 500**:
  - **Root Cause**: `plugin_manager.py` 仅检查顶层必填键且在落盘与写库之后才做 `float(timeout_sec)` 转换；`sandbox_host.py` 未校验 JSON-RPC 响应顶层必须为 `dict` 且匹配请求 `id`，导致标量 `42` 抛出 `AttributeError` 冒泡为 HTTP 500。
  - **Fix & Regression Check**: 在 `PluginManager._load_and_validate_manifest` 中前置深层 schema 校验（顶层 `dict`、非 `null`/非 `bool` 的有限正数 `timeout_sec`、`fail_mode`/`permissions`/`tools`/`hooks`/`config_schema` 字段类型与上下界/默认值），并改用 `staged copytree -> os.replace` 原子替换与失败回滚；在 `sandbox_host.py` / `sandbox_runner.py` 统一采用 JSON-RPC 2.0 整型 `error.code` + `message: str`、拒绝 `bool` `id` 并强制 `result ^ error` 互斥。3 项探针 + T11 + T12 全部转绿。
- **Issue 6 (Gate 3 Polish — P1-3 / P1-4 / P1-5 / P1-6) — SSE 200 条截断、重装版本碰撞、审批非原子提交与 `/api/probes/run` 权限越界**:
  - **Root Cause**: `/api/events/stream` 回放只查询单页 `limit=200` 且 `EventBus` 慢消费者溢出后未断开促重连；`get_global_plugin_revision` 用 `SUM(config_revision)` 导致卸载重装产生 `303 -> 303` 碰撞；审批创建/决策与 Checkpoint 分属两次事务；`/api/probes/run` 未限制 `kind == "probe"`。
  - **Fix & Regression Check**: `server.py` 实现循环分页全量 backfill 并配合 `event_bus.py` 的 `__overflow__` 断连哨兵（实测 `230/230` 完整回放）；`db.py` 新增 `runtime_meta` 持久化单调递增 `global_plugin_revision`（实测重装 `7 -> 9`）与单事务 `create_approval_and_checkpoint_atomic` / `resolve_approval_and_checkpoint_atomic`；`POST /api/probes/run` 传入 `enforce_probe_only=True` 对非 `probe` 插件返回 HTTP 403。
- **Issue 7 (Gate 3 Round 2 Surgical Polish — P1-1 / P1-2 / P1-5 / P2-1 / P2-4)**:
  - **Fix & Regression Check**: 针对首轮 Delta Re-Verify 点出的 4 项残余边界：收紧 Manifest `null`/`bool` 及 `config_schema` 校验并引入 `staged` 目录原子替换与回滚（T11）；升级 JSON-RPC 错误码为标准整型并封堵 `id: true` 与 `result+error` 共存（T12）；新增 SQLite 触发器事务中途故障注入测试实证审批与 Checkpoint 全量回滚（T13）；前端 `App.tsx` / `PluginDock.tsx` 补齐显式初始 `loading/error/retry` 状态、`detailReqGenRef` 过期响应丢弃与操作 `actionBusy`/`catch` 防重入（`tsc --noEmit && vite build` 零报错）；清除文档残余绝对化表述。
- **Issue 8 (Round 3–4 Final Hardening — Safe Install Backup/Reconcile, Strict Bidirectional RPC, Step Snapshot Consistency & Trailing SSE Sync)**:
  - **Fix & Regression Check**: ① `install_plugin` 将 `db.upsert_plugin` 纳入异常补偿回滚（仅 `committed == True` 清理 `.backup_*`，双 `os.replace` 失败保留备份并回报路径），新增 `reconcile_install_artifacts()` 在宿主启动时幂等清理 `.staging_*` 并自动恢复孤立 `.backup_*`（T11 Case 5/6 + T14 Part B）；② `sandbox_runner.py` 请求侧严格校验 `dict`/`jsonrpc=="2.0"`/非布尔 `int|str` `id`/`method`，并明确区分省略 `params`（合法默认 `{}`）与显式 `params: null`（返回 `-32602`）（T12 真实子进程全绿）；③ `AgentLoop` 在 Step 入口冻结 `before/execute/after` 插件快照防止单步策略分裂（T14 Part A）；④ `App.tsx` 增加 SSE 260ms 合并、`in-flight` 尾随同步与失败指数退避，`PluginDock.tsx` 合并 `cardBusy` 并升级高对比度沙箱边界卡片。
- **Issue 9 (Option B — Unprivileged Linux Kernel Landlock+NetNS, True Step-Top Snapshot, Honest Recovery & Permanent Chromium E2E)**:
  - **Fix & Regression Check**: ① 在 `sandbox_runner.py` 接入无特权 Linux **Landlock LSM（ABI v1–v7 自适应，含 ABI v6+ `LANDLOCK_SCOPE_SIGNAL | LANDLOCK_SCOPE_ABSTRACT_UNIX_SOCKET` 信号与抽象 Unix Socket 域隔离）+ `PR_SET_NO_NEW_PRIVS` + `CLONE_NEWUSER|CLONE_NEWNET`**（加载插件前生效并清除 `sys.modules` 中的 `ctypes` 保持 `import ctypes` 审计阻断；独立调用 `_apply_kernel_isolation()` 如实汇报 `audit_hook=False, rlimit=False`），实时隔离态通过 `ready` 帧暴露给 `/api/health`、`/api/plugins` 与前端 `PluginDock.tsx`（T15 Part A 实证无审计钩子时原生 `libc.open`/`libc.link`/`libc.kill(host_pid, 0)`/raw UDP 均被内核以 `EACCES`/`EXDEV`/`EPERM`/`ENETUNREACH` 拦截）；② `agent_loop.py` 将不可变 `StepRuntimeSnapshot` 提前至 `_execute_one_step` 最顶层（Phase A `_call_planner` 前）并移除 `live_owner` 回退以严格保证代际单调性（T15 Part B/C 实证）；③ `plugin_manager.py` + `db.py` 去除 `shutil.rmtree(..., ignore_errors=True)` 改为事实复查、按最新 `mtime` 恢复多备份，并通过单事务 `record_runtime_event_once_atomic()` 原子落库去重告警（T14 故障注入实证）；④ `frontend/src/App.tsx` 将全局单连接 SSE 与 `sseSyncTimerRef` 卸载清理从 `activeSessionId` 解耦，首档错误退避调至 5s 并新增永久 Chromium 回归 `tests/test_ui_e2e.py` 并入 `verify.sh`。
- **Final Gate 3 Regression Evidence**:
  - `bash verify.sh` 全量通过：`pytest` **13/13 PASS**（含真实 `gpt-6.1-sol` 调用与 T11–T15 全部回归） + `tests/adversarial_probe.py` **39/39 PASS** + `tests/test_ui_e2e.py` **5/5 真实 Chromium E2E PASS** + CLI 冒烟通过 + 0 僵尸/残留进程 + FD 零泄漏，退出码 `0`。
