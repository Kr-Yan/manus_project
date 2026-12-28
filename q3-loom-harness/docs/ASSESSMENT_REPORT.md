# LoomHarness 独立技术与产品面试评估

## 总分与结论

**Overall Score：3.00 / 5.00。Verdict：核心演示闭环成立，但存在必须修复的权限绕过，不能按当前声明验收宿主保护能力。**

六维评分依次为 **4、3、3、3、4、1**，算术平均值为 3.00。评分日期：2026-12-28。本次评估以当前代码、现场运行和独立探针为依据，不修改生产实现，也不停止端口 8787 的主服务。

`bash verify.sh` 的 8 个 pytest 测试全部通过，耗时 9.99s，包括未跳过的真实 LLM 工具调用测试；CLI 和进程清理检查也通过。新增 `python3 tests/adversarial_probe.py` 最终结果为 **28 PASS / 11 FAIL / 39 TOTAL**，退出码为 1。该非零退出来自已复现的项目缺陷。

最严重的问题不是缺少容器，而是普通 Python 插件在 `fs_read=[]`、`fs_write=[]`、`allow_network=false` 下仍能读出工作区外文件、创建工作区外链接并发送 UDP。这些绕过不需要原生二进制或 C 扩展。

## 审查范围与执行方式

逐项检查了 `backend/`、`plugin_catalog/`、`frontend/src/`、`README.md`、`docs/DESIGN_AND_DECISIONS.md`、`docs/TEST_AND_DEBUG.md` 和既有测试。对 `/`、`/api/health`、`/api/plugins`、`/api/plugins/catalog`、`/api/sessions` 发出真实 HTTP 请求，均为 200。畸形 JSON、未知及非 ASCII 插件 ID、负数及超上限配置、空安装源、NUL 路径、错误审批 ID 和错误 JSON 顶层形状均返回干净的 4xx，已安装插件数据不变。

对抗脚本仅向主服务发出读取和预期无副作用的非法请求。安装、卸载、审批、恶意插件执行、标记文件和 SSE 大量事件均使用 `/tmp/loom_adversarial_*` 下的独立 `HarnessRuntime`。SSE 使用独立随机端口的真实 Uvicorn 网络服务。测试清理后独立 `sandbox_runner.py` 残留/僵尸为 0，测试进程 FD 为 8 → 8。主服务测试结束后仍返回健康 200，原两个 worker 仍由主进程持有。

另用真实 Chromium 检查 1440px 桌面、390px 和 320px 窄屏、安装错误反馈、空任务、初始加载失败和明确 SSE 断流。未提交原有审批，也未改变原有插件配置。

## 六维评分与扣分依据

| 维度 | 分数 | 观察证据与扣分 |
| --- | ---: | --- |
| 产品审美与交互判断 | 4 | 桌面三栏层级清楚，审批卡、配置面板、Checkpoint、禁用态和卸载确认都有实际实现；`App.tsx:255–337` 的移动 Tab 在 390/320px 正常切换，全页 `scrollWidth` 等于 viewport 宽度。实际无浏览器 page error。无效安装路径有清晰反馈，空任务状态和强制 SSE 断流的 `Reconnecting` 均成立。扣分：`refreshDetail` 静默吞错，加载失败只显示短暂 toast，3.5s 后呈现普通空态；没有独立初始 loading/error/retry 状态；启停/重启/卸载及部分 probe 操作缺少 catch 与请求中禁用。 |
| 工程实现与调试能力 | 3 | 自研 FSM、真实子进程 RPC、真实 workspace 读写与真实 LLM 已闭环。既有 8/8 全绿，`TEST_AND_DEBUG.md` 记录了审计自锁、路径前缀、UTF-8 和入口路径等具体根因及回归。对抗测试确认超大 RPC 帧被 `PLUGIN_FRAME_TOO_LARGE` 捕获并彻底清理原 PID。扣分：数组 Manifest、无效 timeout、合法 JSON 但错误 RPC 形状产生 500；安装出现部分落盘；SSE 超过 200 条漏事件，原验证未覆盖这些边界。 |
| 技术设计与架构能力 | 3 | `AgentLoop`、`PluginManager`、`PluginSandboxHost`、`Database`、`EventBus` 职责清楚；宿主持有任务状态，插件不持有会话状态，Step checkpoint 用单个 SQLite 事务提交。ADR 解释了 FSM/WAL、fail_closed、挂起审批不静默放行和时间旅行 Non-Goal。扣分：全局 revision 不是单调版本；审批决定与会话 checkpoint 分两个事务；生命周期变更没有统一锁/原子替换协议；事件 backfill 只读一页；权限架构以未穷尽的审计事件列表作实际安全边界。 |
| 使用 AI 开发的能力及效率 | 3 | 模块拆分与代码复用合理，human override 字段保留了 `fail_closed`、审批保留和上下文同步等决策；未见占位插件冒充执行。真实 LLM 验证成立。扣分：文档的“精准白名单”“零状态丢失”“完整防越权”式结论超出了现有测试覆盖；debug 文档部分结果属于场景化验证而非整体保证。仓库文档保留了人工决策记录，但本评估不把文档陈述当作独立验证过的开发历史。 |
| 时间规划、优先级与范围控制 | 4 | `DESIGN_AND_DECISIONS.md` 有 75min 预算、明确 P0/P1/Non-Goals；三类插件、CLI/Web、安装到卸载、任务暂停到审批恢复都做成了闭环，未见核心按钮仅为占位。窄屏伸展目标也实现。扣分：安全 guard 穷尽性、安装事务性与协议形状验证应优先于演示包装；“隔离保证”文案不能替代安全验收。 |
| 异常、安全、隐私与产品边界 | 1 | I2 的 `realpath/commonpath` 和 workspace 外指向 symlink 拒绝成立，I3 的既有 UTF-8 截断与普通 HTTP 4xx 成立，I4 在本次独立测试中为 0 worker/0 FD 增量。但 I1 被无效 timeout 安装的 DB/文件部分 mutation 直接违反；I5 对普通 Python 恶意插件的保护声明不实。`os.link` 绕过 fs_read、`os.symlink` 绕过 fs_write、UDP 绕过网络禁令和信号权限未检查均已复现，属于严重核心安全缺陷。 |

## 对抗探针精确结果

原始逐条输出保存在 `docs/adversarial_output.txt`，结构化记录保存在 `docs/adversarial_results.json`，可复现入口为 `tests/adversarial_probe.py`。下表按同类独立检查合并展示，合计仍为 39 条。

| 检查 | 数量 | 结果 | 实际证据 |
| --- | ---: | --- | --- |
| 真实 `/` 和四个关键 API | 5 | 5 PASS | 全部 HTTP 200 |
| 畸形 JSON、未知 ID、非 ASCII ID、负数、超上限数、空源、NUL 路径、错误审批、错误顶层 JSON | 9 | 9 PASS | 422 / 404 / 404 / 400 / 400 / 422 / 400 / 400 / 422 |
| 主服务非法请求零插件 mutation | 1 | PASS | 请求前后插件行完全相同 |
| `os.open`、`subprocess.run`、TCP connect、`ctypes` import | 4 | 4 PASS | 全部 `PERMISSION_DENIED` |
| `os.symlink` | 1 | FAIL | 无 fs_write 权限仍创建临时 workspace 外链接 |
| `os.link` 后读取 | 1 | FAIL | 无 fs_read 权限仍读出 `SAFE_EXTERNAL_QA_MARKER` |
| `os.readlink` | 1 | FAIL | 返回受限目录外链接的目标路径 |
| `os.kill` | 1 | FAIL | 对测试宿主 PID 的 signal 0 成功，审计 hook 未拒绝；未发送破坏性信号 |
| UDP `socket.sendto` | 1 | FAIL | 无网络权限仍发送，独立本地接收端实际收到 `QA_SAFE_MARKER` |
| RPC 输出 >1 MiB | 1 | PASS | `PLUGIN_FRAME_TOO_LARGE`，原 PID 已消失 |
| workspace 外指向 symlink 读取、写入 | 2 | 2 PASS | `PERMISSION_DENIED`，外部标记文件内容不变 |
| 审批期间卸载并重装 capability 与 interceptor | 1 | PASS | 原 messages 不变，原审批仍可批准，HTTP 200，`COMPLETED` |
| 并发重复审批 | 1 | PASS | 一个 200、一个 400，无重复批准 |
| 数组 Manifest | 1 | FAIL | HTTP 500；本例未落盘 |
| `timeout_sec="oops"` Manifest | 1 | FAIL | HTTP 500；DB plugin 行及安装文件已生成 |
| `permissions="bad"` Manifest | 1 | FAIL | HTTP 200；非法 schema 被接受并安装 |
| RPC 返回合法 JSON 标量 `42` | 1 | FAIL | HTTP 500，而非结构化协议错误 |
| SSE `Last-Event-ID` 小批量重放 | 1 | PASS | 精确重放预期 3 个 ID，无重复 |
| SSE `Last-Event-ID` 230 条重放 | 1 | FAIL | 仅返回 200/230，余下 30 条不继续 backfill |
| 同配置卸载/重装全局 revision | 1 | FAIL | before=303，after=303 |
| worker 残留/僵尸 | 1 | PASS | 0 |
| 测试进程 FD | 1 | PASS | 8 → 8 |
| 测试结束主服务健康 | 1 | PASS | HTTP 200 |

### 权限守卫的实际覆盖

`backend/sandbox_runner.py:177–199` 对 `open`、目录列举、删除、创建、chmod/chown/truncate、rename 有检查，`os.open` 的 audit `open` 事件能够触发拒绝。`workspace-ops/plugin.py:17–45` 对路径做 `realpath` 和 `commonpath`，静态外指向 symlink 的读写逃逸被拒绝，不存在简单 `startswith` 同前缀目录漏洞。

缺口集中在 `os.link`、`os.symlink`、`os.kill/killpg` 和 `socket.sendto` 未覆盖。硬链接不会改变 realpath 指向，因此将外部文件硬链接到获准读取的插件目录后，原路径检查不能识别 inode 的来源。`os.readlink` 等部分文件元数据 API 没有可依赖的同名 Python audit 事件，单靠追加事件名也不能实现完整权限隔离。`shutil` 的常规读写会落到 open/mkdir 等现有检查，但 `shutil` 的名称级操作、链接及目录 FD 语义未系统审查为闭合模型。

`stdlib_roots` 还包含 `sys.prefix` 等广泛根目录，通常为 `/usr` 或 `/usr/local`，实际读白名单比“Python stdlib/site-packages”更广。`_check_path` 对整数 FD 直接放行，且没有按照 `dir_fd` 重建目标路径。上述两项为源码发现，不计入已复现探针失败数。

### 热插拔、并发与恢复的实际边界

正常的审批期间卸载并重装确实保持会话和审批可用，重复审批由 session lock 串行化。但是 `db.py:657–662` 用 `SUM(config_revision)*100 + COUNT(*)` 构造全局 revision，卸载删除旧行后重装 revision 重置，最终总和可能相同；下一 Step 的 `current_rev != prev_rev` 失效，无法可靠注入热更新提示，也不能表示插件身份代际。

`agent_loop.py:723` 先提交审批决定，`:755` 再提交 session/queue/checkpoint；`db.py:450–484` 创建审批也独立于后续 checkpoint。中间崩溃会产生审批与挂起队列不一致。该崩溃窗口属于代码确认的事务设计风险，本次未杀主服务或注入此窗口。

`PluginManager._notify_active_sessions_mutated` 不使用 `AgentLoop` 的 session lock；运行 Step await RPC 时会产生中间快照，生命周期的 enable/disable/install/uninstall 也没有统一排他锁。当前证明了并发重复审批安全，没有证明全部生命周期与执行交错的线性一致性。真实 side effect 与 checkpoint 之间也没有 exactly-once 保证；重启测试只证明 RUNNING → PAUSED，不证明写文件后崩溃不会重执行。

## 优先级缺陷列表

### P0 (Must Fix)

**P0-1：普通 Python 插件可绕过声明权限，宿主保护目标不成立。**

证据：`permission:hardlink` 泄漏外部 fixture 内容；`permission:symlink` 在无 fs_write 权限下创建 workspace 外链接；`permission:udp` 实际交付数据；`permission:kill` 未被拒绝。根因是 `sandbox_runner.py:167–215` 的 audit event 列表不完整，且同 UID 进程仍拥有 OS 权限。当前 native-only 边界声明不能覆盖这些纯 Python 攻击。

处置：在宣称可执行恶意插件前增加真正的 OS 权限边界，或把执行范围明确降为人工信任的本地插件并去掉“越权保护成立”的承诺。短期至少阻止 link/symlink、kill/killpg、UDP 等可审计逃逸；无 audit 事件的 API、native modules、FD 和 inode 语义需形成单独威胁模型，不能以补黑名单宣告完成。

### P1 (High-Value Fix in 10-15m)

**P1-1：Manifest 深层 schema 未验证，非法输入 500 且部分安装。** `plugin_manager.py:42–86` 只校验几个 required 字段；顶层数组触发 `.get` 异常，timeout 在文件复制与 DB upsert 后才 `float()`，permissions 错误类型也接受。用完整 typed schema 检查顶层、权限、tools/hooks、entrypoint、timeout 的有限数及范围；验证全完成后 staged copy，替换失败保留旧安装，HTTP 转为清晰 400。优先修 schema/副作用顺序，再补完整 rollback。

**P1-2：RPC 形状验证缺失，标量帧导致请求级 500。** `sandbox_host.py:240–262` 仅 `json.loads`，未检查 dict、jsonrpc、id、result/error 形状及响应 id 匹配。标量 `42` 进入字典访问后抛异常，未被统一捕获，也未立即结束 worker。增加严格 envelope 校验，异常转 `PLUGIN_PROTOCOL_ERROR`/`PLUGIN_MALFORMED_OUTPUT` 并 kill+wait。

**P1-3：SSE 回放只读一页，断线超过 200 条会静默漏事件。** `server.py:319` 固定 `limit=200` 后直接进入 live queue。独立网络测试只重放 200/230。按最后发送 ID 循环分页到空，保留先订阅后回放的去重；为慢消费者 queue 溢出显式断开以促使重放，而非仅从 publisher 删除队列（`event_bus.py` 当前会留下只发 keepalive 的失联连接）。

**P1-4：全局插件 revision 碰撞，重装变化无法可靠同步给 LLM。** `db.py:657–662` 已复现 303 → 303。增加持久化单调递增计数器，在每次 install/config/toggle/uninstall 成功事务中递增；必要时带 generation 或包内容摘要，不以当前行的和替代历史版本。

**P1-5：审批与 checkpoint 非原子提交。** `resolve_approval` 的两次事务存在故障窗口。把审批决定、queue 标记、session 状态、checkpoint、事件一次提交；恢复时检查 pending queue 与 approval 的一致性。需增加故障注入测试而非仅正常恢复测试。

**P1-6：direct probe API 可直接调用任意 capability，跳过治理 pipeline。** `server.py:294–301`、`agent_loop.py:785–832` 不限制 `kind=probe`，也不经过 before/after hooks。现有测试使用此 API 直接执行 `workspace-ops` 读写，因而不能对整个 API 声称统一 HITL/脱敏。限制其为专用 probe kind 和允许工具，或显式受控 debug 模式；能力测试应通过专门测试入口，不与默认生产入口混用。

### P2 (Defer to Known Limitations)

**P2-1：初始加载/详情错误、操作失败反馈和请求竞态。** `App.tsx:49–59` 吞详情错误且无过期请求丢弃，初始 load failure toast 消失后呈现普通空态；`PluginDock.tsx:108,272,283–285,345–352` 等缺少统一 catch/busy。为加载、失败和重试建立独立状态，并用 request generation 防止快切任务时旧详情覆盖新任务。

**P2-2：没有 exactly-once、完整生命周期并发和长期资源保证。** 本次只有有限 0 worker/FD 增量证据。将多请求交错、side-effect/checkpoint 崩溃窗口、长时间 stderr 回压和 host graceful shutdown 明确列为尚未保障的边界；按产品承诺决定下一轮是否提升为 P0。

**P2-3：文档和现场历史快照不同步。** live 原有审批内容仍含截断 JSON 的旧报告，而当前 `agent_loop.py` 已解析 `fs_read.content`，`TEST_AND_DEBUG.md` 声称修复。历史 checkpoint 应保留不可变，但应标注生成版本，避免用户把旧快照当成当前回归结果。脚本化 planner 是固定审计演示；它依据整个历史的 `called_tools` 判断工具是否执行，后续指令不会自然发起全新同类审计，应在 UI 明示或重设 turn 语义。

**P2-4：安全/隐私文案需按执行路径限定。** 正则脱敏边界已诚实说明；“原始内容永不入库”只覆盖当前开启 policy-guard 的常规 tool result 路径，不覆盖用户 prompt、LLM planned arguments、直接 probe 输出或主动禁用治理插件。I5 要求逐路径写明范围；I4 也应写成已验证测试场景而非全局无限期保证。

## 五个面试追问

1. 无 fs_read 的插件已通过 `os.link` 读出外部文件，`os.readlink` 又没有可依赖的同名审计事件。你如何定义真正的信任边界？哪些风险可以用 audit hook 解决，哪些必须交给 OS sandbox？
2. 同一 Step 的 before hook、工具执行和 after hook 之间，另一个请求可能卸载或换配置。你承诺“下一 Step 生效”还是“每阶段即时生效”？请给出可线性化的锁、版本和配置快照方案。
3. 审批已写为 APPROVED、pending queue 尚未标记时宿主崩溃，会话如何恢复？工具已写文件而 checkpoint 未提交时，你会如何实现或明确放弃 exactly-once？
4. 为什么选 `SUM(config_revision)` 而不是持久化单调版本？SSE 有 230 条历史事件或慢消费者 queue 溢出时，如何证明不漏、不重且不造成每事件五次全量 fetch 风暴？
5. `run_direct_probe` 跳过 HITL 和脱敏，UI 又显示 Host Protected/State Intact。你会如何划分生产能力入口与 debug 入口，并把文案、测试和文档统一到可证明的能力范围？

## 复验入口与证据文件

- `bash verify.sh`：本次 8/8 passed；完整输出 `docs/verify_audit_output.txt`。
- `python3 tests/adversarial_probe.py`：本次 28 PASS / 11 FAIL / 39 TOTAL；完整输出 `docs/adversarial_output.txt`，逐项结构化结果 `docs/adversarial_results.json`。
- 浏览器结构化结果：`docs/ui_audit_results.json`、`docs/ui_disconnect_results.json`；截图 `docs/ui_desktop_audit.png`、`docs/ui_narrow_390_audit.png`、`docs/ui_narrow_320_audit.png`。

浏览器 offline 模式不保证已建立 SSE socket 立即关闭，因此该次 1.6s 内未出现 Reconnecting 不作为缺陷；明确阻断 SSE 请求的独立实验确认 Reconnecting 正常。以上测量均保留原有服务、审批和插件运行状态。

## Delta Re-Verify 增量复核结论（Before → After）

复核日期：2026-12-28；执行窗口约 14:50–14:52（UTC+8）。本轮只读检查修复实现、测试及边界文档，亲自运行完整验证；未修改业务/前端代码或 `tests/adversarial_probe.py`，未停止 8787 主服务。本章节是对原评估的增量补充，不覆盖原始失败证据与评分。

### 实跑证据与范围

`bash verify.sh` 亲自执行两次，均完成全部五阶段。第一次 pytest **8 passed in 10.50s**；确认执行为 **8 passed in 10.01s**，真实 LLM 测试均 PASSED、无跳过。对抗脚本从原 **28 PASS / 11 FAIL / 39 TOTAL** 变为 **39 PASS / 0 FAIL / 39 TOTAL**。确认执行明确输出 **VERIFY_EXIT_CODE=0**；`set -euo pipefail` 下 pytest、对抗脚本及 CLI 管道均成功。CLI 安装列表为 `workspace-ops`、`policy-guard`，catalog 包含 `rogue-probe`。独立 worker 残留/僵尸 **0**、FD **8 → 8**，脚本最终零泄漏检查通过。完整本轮输出位于临时日志 `/tmp/loom-delta-verify.log` 与 `/tmp/loom-delta-verify-confirm.log`；这些不是原报告历史证据文件的新版本，也不是长期存档保证。

向运行中的 `POST http://127.0.0.1:8787/api/probes/run` 发送指定请求 `{"plugin_id":"workspace-ops","tool_name":"fs_list","args":{"path":"."}}`，真实返回 **HTTP/1.1 403 Forbidden**，响应明确要求 capability 走 AgentLoop governance pipeline，curl 退出码 **0**。结束前 `/api/health` 仍为 **200**，host PID 为 **5034**。对抗脚本另确认主服务非法请求前后插件行不变。本轮不声称重新验证全部 UI 或全部生产状态。

### 1 P0 + 6 P1 逐项核销表

`CLOSED` 表示本项目标在列明的范围内有实现与证据；`PARTIAL` 表示原复现已修复但完整要求/证据仍有缺口；`OPEN` 表示未有效修复。**合计：3 CLOSED、4 PARTIAL、0 OPEN；不是“7 项全部核销”。**

| 编号 | 核销状态 | 代码位置与实跑证据 | 尚未核销的边界 |
| --- | --- | --- | --- |
| P0-1 权限绕过 | **PARTIAL** | `backend/sandbox_runner.py:92–111` 收窄 stdlib roots；`:214–243` 检查 link/symlink、kill/killpg、列明的 signal 事件及 `socket.*`；`:144–162,281–289` 为 readlink 增加可重入路径包装。原 hardlink/symlink/readlink/kill/UDP 探针全部 `PERMISSION_DENIED`，UDP 接收证据为 `none`；其他原权限探针亦通过。README Honest Sandbox Boundaries 与设计文档 Honest Product Boundaries 已明确应用层纵深防御、非内核沙箱。 | 原要求不仅是补事件表。整数 FD 仍直接放行、`dir_fd` 未重建、readlink 包装与可重入状态不是可信 OS 边界；没有系统证明 inode/TOCTOU/所有纯 Python 底层 API 闭合性。源码对 signal 是列举事件而非全部 `signal.*`，有些 API 根本无 audit 事件。仅可接受人工信任的本地受控插件，不能验收任意恶意插件隔离。旧文档仍有绝对表述，见下文。 |
| P1-1 Manifest 深层校验及副作用顺序 | **PARTIAL** | `backend/plugin_manager.py:43–137,392–405` 已在复制/写库前验证顶层、主要字段及默认配置。三个原探针（数组、字符串 timeout、非法 permissions）均 HTTP **400**、`partial_db_mutation=False`、`copied=False`。 | 新增独立临时 fixture 实测 `timeout_sec:null` 仍通过校验；随后按 `_start_plugin_safe`（`:209`）同一转换表达式执行 `float(None)` 得到 **TypeError**。安装代码先复制/DB upsert 后启动，故该输入仍存在部分安装风险；本轮未向主服务安装该 fixture。`config_schema` 只检查 field spec 为 dict，未完整检查 type/min/max/default。`:401–405` 仍是删除旧目录后直接 copytree，无 staged replace/失败回滚。不能声称“任何非法输入均 400 且零 mutation”。 |
| P1-2 RPC envelope | **PARTIAL** | `backend/sandbox_host.py:240–285` 对非 dict、版本、响应 id、不含 result/error 与非 dict error 返回 `PLUGIN_MALFORMED_OUTPUT` 并 force-kill/wait。原真实标量 `42` 探针已为 HTTP **200** + `ok:false` + 结构化 `PLUGIN_MALFORMED_OUTPUT`，不再 500；全套进程卫生通过。 | 用实际 `PluginWorker.call`、内存假 IPC 单元复现实测：请求 id=1 时响应 `id:true` 被接受（Python `True == 1`）；同时有 `result` 和 `error:null` 的响应也被接受。未强制 result/error 二选一，error dict 的必需字段与类型亦不严格；startup ready 仅验证 dict/method（`:90–95`）。这些附加检查不是恶意 worker 网络端到端测试，但足以反证“严格完整 JSON-RPC 校验”。 |
| P1-3 SSE 全量回放及慢消费者 | **CLOSED** | `backend/server.py:321–355` 先订阅、循环 200 条分页、按 last_sent 去重，并在 overflow 哨兵断开；`backend/event_bus.py:21–35` 队列满后插入哨兵并移除订阅者。真实独立网络回放 **230/230**，小批量 ID 精确匹配。额外独立 EventBus 连续发布 257 条实测 **1 个 overflow sentinel**、`UNSUBSCRIBED=True`。 | 核销原 200 条截断和失联连接缺陷；未实测持续高流量下慢客户端真实断连/多次重连的长期完整性，不扩张为无限吞吐保证。 |
| P1-4 全局 revision | **CLOSED** | `backend/db.py:104–108,690–698,717–838` 持久化 `runtime_meta` 计数器，在 install/upsert、有效 config/toggle/uninstall 的同一事务递增。原重装探针从 **303 → 303** 变为 **7 → 9**；源码确认不再从当前插件行求和。 | 已核销原碰撞；本轮未另做跨版本旧数据库迁移、计数器极值或长期压力测试。 |
| P1-5 审批与 checkpoint 原子提交 | **PARTIAL** | `backend/db.py:537–619,621–688` 创建/决定分别在一个 transaction 中提交 approval、session/queue、checkpoint 与 event；transaction 异常回滚见 `:136–147`。`backend/agent_loop.py:460,750` 已接入，server 审批走该 loop。真实审批热卸载/重装后 HTTP **200**、`COMPLETED`、消息保留；重复审批为 **[200,400]**；pytest 正常审批/重启场景通过。 | 代码层面原两事务窗口已消除；但原要求的事务中途故障注入与 pending queue/approval 恢复一致性专项测试未永久加入，现有 39 探针不含此故障点。本轮未杀主服务、未注入事务中断，因此不能把正常审批通过等同崩溃一致性验收，也不承诺 side-effect exactly-once。 |
| P1-6 direct probe 治理旁路 | **CLOSED** | `backend/server.py:294–307` 强制 `enforce_probe_only=True`；`backend/agent_loop.py:773–790` 在执行 RPC 前检查 kind。`tests/test_harness.py:448` 起增加 403 回归；指定主服务只读请求真实 **403**，且结束健康 **200**。 | 核销默认 HTTP 入口对 capability/interceptor 的旁路。内部 Python 方法默认仍允许受控测试直接调用；probe 类型本身不是授权/认证体系，也不经完整 HITL/脱敏，不应包装为通用生产能力入口。 |

### Before → After 六维复评分数

本轮沿用原 1–5 分量表；不以全绿测试数量直接换取满分。没有前端增量，因此 UI 分数沿用原已验证结果；文档记录也不当作独立证明的 AI 开发历史。

| 维度 | 初评 | 复评 | 变化原因与保留扣分 |
| --- | ---: | ---: | --- |
| 产品审美与交互判断 | 4 | **4** | 原三栏/窄屏交互成立；本轮未改前端也未重新浏览器复测，初始加载、错误反馈、请求竞态仍保留。 |
| 工程实现与调试能力 | 3 | **4** | 原 11 项对抗失败均转绿并永久纳入 verify；CLI、真实 LLM、清理实测通过。null timeout 与 RPC 二选一/id 类型仍有未覆盖缺口，不能给 5。 |
| 技术设计与架构能力 | 3 | **4** | revision 由行聚合改为持久化事务计数，审批与 checkpoint 合并事务，SSE 全量回放/溢出可恢复协议落实。生命周期统一锁、安装原子替换、故障注入与 OS 信任边界仍未完成。 |
| 使用 AI 开发的能力及效率 | 3 | **3** | 有明确修复定位、复用与测试并入，但本轮无额外独立开发过程证据；“全量深层 schema”“严格 RPC”和旧绝对文案仍超出覆盖，不因文档自述加分。 |
| 时间规划、优先级与范围控制 | 4 | **4** | 修复聚焦原 P0/P1，保留完整演示闭环；P2 不假装完成。但仍有部分高优先级边界与证据未核销。 |
| 异常、安全、隐私与产品边界 | 1 | **3** | 已实测封堵原链接/UDP/信号绕过、输入拒绝及 probe 旁路，边界文案明显改善。应用层守卫非恶意代码隔离，schema/RPC 残余、故障一致性缺证与隐私/资源绝对表述限制上限。 |

**Overall：3.00 → 3.67 / 5.00**。更新算术平均为 `(4 + 4 + 4 + 3 + 4 + 3) / 6 = 22/6 = 3.6667`，四舍五入为 **3.67**（提升约 **0.67**）。

**Verdict：有条件通过本地受控插件演示与本轮已列明回归；不通过“全部 P0/P1 已关闭”或“可安全运行任意恶意插件”的无条件验收。** 原攻击复现已修，工程质量明显提升；继续冻结 P2 合理，但 P1-1/P1-2 的新增严格性缺口应优先修复，P1-5 需补专项故障证据，P0-1 必须以人工信任插件/OS 隔离需求限定产品承诺。

### Known Limitations（P2 延后项诚实留档）

| 延后项 | 当前边界与后续要求 |
| --- | --- |
| P2-1 UI 加载/失败/竞态 | 前端未修改；详情吞错、初始 loading/error/retry、操作 catch/busy 与过期请求覆盖风险继续保留。不得视作本轮改善。 |
| P2-2 生命周期/副作用/长期资源 | 无 exactly-once；无完整 install/toggle/uninstall 与 Step 交错线性一致性证明，未做长时间 stderr 回压或 graceful shutdown 压测。0 worker、FD 8→8 只对应本轮有限场景；审批 DB 原子提交不等于外部文件写入与 checkpoint 原子化。 |
| P2-3 历史快照与 scripted turn 语义 | 不改旧 checkpoint 或现场审批内容；仍需生成版本标注以区分旧报告与当前实现。scripted planner 基于历史 called_tools 的固定演示语义不等于每轮自然重做审计，需 UI 明示。 |
| P2-4 安全/隐私文案范围 | README 已限定受控插件、标准 AgentLoop 且 policy-guard 开启时的工具结果；不覆盖 prompt、raw planned arguments、probe 输出、关闭治理或未知格式秘密。设计文档开头仍写“状态零丢失”，D4 rationale 仍有“越权真正不伤宿主”；测试文档 T1 仍写“原始模拟密钥/邮箱永不入库”。这些只能解释为特定验证场景，建议去绝对化并统一措辞，不能用新边界段落推导全局保证。 |

以上 P2 与表中 PARTIAL 的高优先级残余严格区分；没有将尚存 P0/P1 缺口降级藏入 Known Limitations，也没有将 39 项全绿扩张为完整安全证明。

## SOP Retro
- **Keep**: 建审分离 + 可执行对抗探针永久并入 `verify.sh` 极为有效，不仅首轮抓出 11 项隐藏边界缺口，还在一轮修复中立刻暴露 `os.readlink` 包装递归缺陷并促成轻量 Delta Re-Verify 进一步发现 `timeout_sec: null` 与 Python `True == 1` RPC `id` 细微边界。
- **Fix**: 首版设计把 `sys.addaudithook` 的应用层守卫过度表述为完整隔离，且早期文档存在“状态零丢失/永不入库”等绝对化措辞，导致安全边界维度在初评中被大幅扣分；同时安装/RPC/审批事务的负向边界（`null`、布尔 `id`、故障注入）未在编码阶段同步左移覆盖。
- **Next Rule**: 凡涉及安全隔离、Manifest/RPC 解析与事务原子性的模块，编码阶段强制前置 3 条左移清单：① 明确区分应用层纵深防御与 OS 内核边界并全局检索清除绝对化措辞；② 所有数值/ID/Envelope 校验统一拒绝 `None` 与 `bool` 子类并校验互斥字段；③ 将关键原子事务的异常回滚/恢复单测直接纳入首版 `verify.sh`。

## Delta Re-Verify Round 2 增量复核结论（Before → After）

复核日期：2026-12-28，执行窗口约 15:04:43–15:06（UTC+8）。本轮为独立轻量定向复核，仅追加本章节；未修改业务代码、前端代码或 `tests/adversarial_probe.py`，未停止 8787 主服务。原评估与 Round 1 证据保持不变，以下状态优先代表当前结论。

### 实跑证据

亲自执行 `cd /home/ubuntu/loom-harness && bash verify.sh`，退出码 **0**（同一终端会话后续确认 `PRIOR_VERIFY_EXIT_CODE=0`）。pytest **11 passed in 10.72s**，T10 真实 LLM 未跳过，T11–T13 均 PASSED；独立对抗脚本 **39 PASS / 0 FAIL / 39 TOTAL**；CLI 列出预装 `workspace-ops`、`policy-guard` 及三项 catalog；独立 worker 残留/僵尸 **0**，FD **8 → 8**，最终零泄漏检查通过。完整本轮日志为 `/tmp/loom-round2-verify.log`（临时证据，不是长期存档承诺）。verify 的阶段标题仍写 T1–T10，但实际收集并执行 11 项，包含 T11–T13。

另亲自通过真实 HTTP 验证：`GET /` **200**，返回字节与本地 `frontend/dist/index.html` 完全一致；首页引用的 `/assets/index-CvKfeNSR.js` 和 `/assets/index-DwLq2GJU.css` 均 **200**，逐字节匹配本地新构建资源。向 `POST /api/probes/run` 发送 `{"plugin_id":"workspace-ops","tool_name":"fs_list","args":{"path":"."}}` 得到 **403**，明确要求 capability 走 AgentLoop governance pipeline；结束检查 `/api/health` 为 **200**，host PID **5893**。本轮未进行浏览器点击、断网或移动端增量交互实测，前端新增行为的核销依据是源码、编译产物与真实静态资源一致性，不冒充浏览器端到端验证。

### 四项定向修复逐条核销（Before → After）

`CLOSED` 只对应已列明的修复范围，不意味着无限期、任意故障或任意恶意代码保证。

| 定向项 | 原状态 → 新状态 | 代码位置与实跑证据 | 保留边界 / 判定依据 |
| --- | --- | --- | --- |
| 1. P1-1 Manifest 严苛校验 + 安装替换 | **PARTIAL → PARTIAL** | `backend/plugin_manager.py:75–85` 显式拒绝 null、bool 及非有限 timeout；`:118–162` 检查 schema type、整型非布尔 min/max、上下界关系及各类型 default；`:451–473` 使用 staged copytree、旧目录备份及 `os.replace`，复制失败清理 stage 并尝试恢复。`tests/test_harness.py:551–656` 的 T11 本轮 PASSED：null/true、未知 type、min>max、整数默认 bool 均 400，无对应新目录；复制异常时旧 manifest 保留。 | 校验残余已修，且普通 staging 失败已覆盖；但 T11 只注入 copytree 异常，未注入已移走旧目录后的 replace/恢复失败。`:465–473` 恢复 `os.replace` 若再抛 OSError 被吞掉，finally 仍删除 backup，存在旧安装丢失风险；DB upsert 在文件替换后，不含跨 DB/文件失败恢复。故不能按“失败回滚完整”关闭。本轮为源码确认风险，未向主服务注入此故障。 |
| 2. P1-2 JSON-RPC 严苛 Envelope | **PARTIAL → PARTIAL** | `backend/sandbox_host.py:255–290` 明确拒绝响应 bool id，强制 result/error 字段存在性 XOR，error 必含非布尔 int code、str message；异常 kill/wait 并给结构化错误。`tests/test_harness.py:660–731` T12 本轮 PASSED，覆盖 True id、result+error:null、字符串/布尔 code、非字符串 message，并验证合法错误映射；39 探针中标量响应亦通过。 | **host 响应侧已关闭原严格性缺口**；但 `backend/sandbox_runner.py:304–316` 请求侧仍直接 `json.loads` 后 `.get`，未拒绝 bool id、未验证请求版本/顶层结构，ping 可原样回显 bool id。T12 是 host 内存假 IPC，不是 runner 请求侧回归，且未单列缺失 code/message。按任务要求同时审 host 与 runner，整项仍 PARTIAL；不将仅 host 校验说成双向完整 JSON-RPC。 |
| 3. P1-5 原子审批故障注入 | **PARTIAL → CLOSED** | `tests/test_harness.py:735–802` T13 本轮 PASSED；`:758–766` 在独立 SQLite 建立 BEFORE INSERT ON checkpoints 触发器，`RAISE(ABORT,'injected_mid_tx_crash')`，`:770–786` 调用真实 atomic 方法并确认异常；`:791–797` 验证 approval 仍 PENDING、session 仍 AWAITING_APPROVAL、checkpoint/event 数量不变，finally 删除触发器并清理 worker。 | 原“未永久加入事务中途故障注入”的证据缺口关闭；零脏状态指此次事务未留下新状态，不是数据库全表为空。断言覆盖所列四类状态/数量，不等于所有字段完整快照、所有崩溃点、外部副作用 exactly-once 或断电持久性证明。 |
| 4. P2-4 文档去绝对化 + P2-1 前端加载/竞态/操作反馈 | **延后未核销 → CLOSED（限定本轮要求）** | 三份文档检索指定旧句“状态零丢失”“越权真正不伤宿主”“原始模拟密钥/邮箱永不入库”均无命中；`docs/DESIGN_AND_DECISIONS.md:4,55,70` 改为已持久化上下文连续、受控本地插件与应用层纵深防御；`docs/TEST_AND_DEBUG.md:11` 限定开启 policy-guard 的标准工具结果及匹配正则。README Honest Sandbox Boundaries 明示非内核沙箱、prompt/raw arguments/未知秘密格式不覆盖。`frontend/src/App.tsx:18–26,38–84,316–367` 有初始 loading、持久错误、retry 与 detailReqGenRef 过期丢弃；`PluginDock.tsx:42,69–79,122,288–298,349–372` 有 actionBusy、禁用、catch 错误反馈及 probe busy/error。新构建 JS 包含 loading/retry 文案，线上 JS/CSS 与 dist 字节一致。 | 关闭指定旧绝对句和新增状态实现要求；README 仍用 “without State Loss”等功能标题，设计文档亦有“不丢状态/零密钥泄漏”等场景性短语，应结合边界章节理解，不能推导全局保证。没有独立浏览器竞态/失败注入实测，因此不增加 UI 满分或宣称所有异步竞态消除。 |

### 更新后的总核销统计与诚实产品边界

沿用初评 **1 P0 + 6 P1** 的同一统计口径：Round 1 **3 CLOSED / 4 PARTIAL / 0 OPEN** → Round 2 **4 CLOSED / 3 PARTIAL / 0 OPEN**。当前 CLOSED 为 **P1-3、P1-4、P1-5、P1-6**；PARTIAL 为 **P0-1、P1-1、P1-2**。P1-3/4/6 沿用 Round 1 结论，且本轮 39 探针再次验证 230/230 SSE 重放、revision 7→9、默认 probe 403，未扩展核销范围。

**P0-1 仍 PARTIAL，不能“产品降承诺即技术全部修复”。** 原已知链接/UDP/信号绕过探针全部通过，应用层纵深防御已按文档限定为**受控本地插件**，不是 OS 内核容器；同 UID、FD/dir_fd、inode/TOCTOU、未钩住底层 API 与不可信 native/C 扩展仍需 OS 级隔离。受控本地演示可按此口径接受，任意恶意插件隔离不可验收。

P2 单列：**P2-1、P2-4 CLOSED（上述限定范围）**，P2-2 生命周期/副作用/长期资源、P2-3 历史版本与 scripted turn 仍延后、未核销。若合计初评全部 11 条缺陷，当前为 **6 CLOSED / 3 PARTIAL / 2 延后未核销**；本轮四项定向组为 **2 CLOSED / 2 PARTIAL**，第四组含两个 P2 编号，不能混同“七项 P0/P1 全关闭”。

### 三阶段 Before → After 六维复评分数

沿用 1–5 分量表，按客观改进计分，不以测试全绿直接换取生产级满分。

| 维度 | 初评 | Round 1 | Round 2 | 客观依据与保留扣分 |
| --- | ---: | ---: | ---: | --- |
| 产品审美与交互判断 | 4 | 4 | **4** | 加载/错误/retry、请求代际与 actionBusy 落地，线上资源一致；未新做浏览器/窄屏失败注入，沿用既有视觉实测，不给 5。 |
| 工程实现与调试能力 | 3 | 4 | **4** | 11 pytest、真实 LLM、39 探针、CLI、零泄漏亲测通过，T11–T13 永久回归；replace 恢复失败及 runner 请求侧仍缺覆盖。 |
| 技术设计与架构能力 | 3 | 4 | **4** | 在已有事务/revision/SSE 修复上增加 staged 文件替换及真实 SQLite 中途回滚证据；跨 DB/文件恢复、生命周期并发与完整 OS 边界仍未完成。 |
| 使用 AI 开发的能力及效率 | 3 | 3 | **4** | 新增回归精确回应上一轮 null、True==1、故障注入发现，文档与产物同步，形成可复现的定位—修复—复核闭环；仅据仓库和现场结果评分，不推断未知 AI 开发过程。 |
| 时间规划、优先级与范围控制 | 4 | 4 | **4** | 改动集中于定向边界，保留服务与核心闭环；本轮轻量增量复核不扩张为全面重审，P2-2/3 明确延后。 |
| 异常、安全、隐私与产品边界 | 1 | 3 | **4** | null/bool/schema 与 host XOR/error 类型验证实跑，事务中途四类状态回滚，指定文案去绝对化、probe 403；仅受控本地插件目标下评分，保留 P0 与两个 P1 残余，不宣称任意恶意代码安全。 |

**Overall：3.00 → 3.67 → 4.00 / 5.00**。初评 `18/6=3.00`，Round 1 `22/6=3.6667≈3.67`，Round 2 `(4+4+4+4+4+4)/6=24/6=4.00`，较 Round 1 提升约 **0.33**。

**Verdict：有条件通过“受控本地插件演示 + 已列明回归”验收；不通过“全部 P0/P1 已核销”“任意失败安装均完整回滚”或“可安全运行任意恶意插件”的无条件验收。** 本轮没有回归失败，但全绿并不能替代安装恢复失败路径和 runner 请求侧校验；下一步优先保护失败恢复时 backup、补 replace/DB 故障测试，并补 runner 请求类型/版本与布尔 ID 回归。

## 独立全量复评报告（Final Independent Re-Scoring）

评审日期：2026-12-28；本次独立执行窗口约 15:08–15:12（UTC+8）。评审对象为 `/home/ubuntu/loom-harness` 当前冻结成品。采用六维 1–5 分整数评分，依据本次亲自实跑、浏览器操作及源码抽查，历史评分仅作为演进对照。

**最终总分：4.00 / 5.00。Verdict：有条件通过高质量“受控本地插件 Agent Harness”面试交付验收；不通过任意恶意插件安全隔离、所有安装故障完整回滚或双向严格 JSON-RPC 的无条件验收。** 已修复行为获得实证认可；全绿回归不替代未覆盖的恢复路径和产品信任边界。

### 最终六维评分表与历史演进对照

| 核心维度 | 初评 | Round 1 | Round 2 | 本次独立评分 | 本次证据与保留扣分 |
| --- | ---: | ---: | ---: | ---: | --- |
| D1 产品审美与交互判断 | 4 | 4 | 4 | **4** | 桌面三栏、窄屏三 Tab、审批卡、安装抽屉、热控区均实际可见；1440/390px 全页无横向溢出；持久 Error/Retry 在两种视口真实恢复。扣分：10px 灰色边界脚注可读性弱，仍把非内核边界主要描述为防 native binaries 的限制；初始 SSE 回放引发大量并行全量刷新，操作忙态并未覆盖所有动作组合。 |
| D2 工程实现与调试能力 | 3 | 4 | 4 | **4** | 11/11 pytest、真实 LLM、T11–T13、39/39 对抗、CLI、0 worker/0 FD 增量全部亲测；正常 UI 零 pageerror、零 console error。扣分：安装二次恢复失败缺少回归，runner 请求侧真实接受错误版本与 bool ID；验证脚本标题和测试文档仍有覆盖口径偏差。 |
| D3 技术设计与架构能力 | 3 | 4 | 4 | **4** | FSM、PluginManager、独立 worker RPC、SQLite、EventBus 职责清楚；审批/checkpoint 原子事务有中途 ABORT 实证，持久 revision 7→9、SSE 230/230 回放成立。扣分：跨文件/数据库安装一致性、生命周期与执行交错的统一锁/快照协议、外部副作用 exactly-once 未完成；错误时 backup 删除顺序不安全。 |
| D4 使用 AI 开发的能力及效率 | 3 | 3 | 4 | **4** | 成品及历史文档呈现明确分解、人工 override、根因定位、针对 null/bool/XOR/事务故障的永久回归闭环；真实模型而非假 planner 测试通过。评分只依据可复现产物，不推断未见的开发过程。扣分：文档把 host 侧严格验证概括为 host/runner 双向统一，T11 回滚描述超过实际故障注入范围。 |
| D5 时间规划、优先级与范围控制 | 4 | 4 | 4 | **4** | 有 75min 计划、P0/P1/Non-Goals；核心真实执行、审批、热插拔、Web/CLI 闭环均有证据；不因冻结而要求扩大为市场、多租户或 VM 产品。扣分：75min 是文档计划，非本次独立核实的实际耗时；已有多轮修复不计为“严格单轮”流程满分，安装恢复等高价值残余仍未收口。 |
| D6 异常、安全、隐私与产品边界 | 1 | 3 | 4 | **4** | 原链接/readlink/信号/UDP 越权全部拒绝，UDP 接收 none；输入异常 4xx 无插件 mutation，capability probe 403，fail_closed、超时/crash、脱敏与事务回滚亲测成立。限定受控本地插件目标下计分。扣分：audit/包装器不是 OS 信任边界，同 UID、FD/dir_fd、inode/TOCTOU 与未钩住调用风险保留；UI 边界口径弱于 README，未提供通用认证/授权。 |

本次算术平均为 `(4 + 4 + 4 + 4 + 4 + 4) / 6 = 4.00`，已用 Python 核算。历史演进为 **初评 3.00 → Round 1 3.67 → Round 2 4.00 → 独立全量复评 4.00**。分数未增加不表示新增 UI 修复无效：本次已补齐原 Round 2 缺失的真实浏览器证据，但也亲测到刷新放大和协议请求侧残余，因此各维仍为 Strong，而非 Exceptional。

### 实测证据汇总

#### 1. `verify.sh` 全量真实执行

亲自执行 `cd /home/ubuntu/loom-harness && bash verify.sh`，五阶段全部完成。终端明确输出 `FINAL_INDEPENDENT_VERIFY_EXIT_CODE=0`。本次未复用历史日志作为新实跑结果。

只读保护说明：原 `tests/adversarial_probe.py` 最后会覆盖 `docs/adversarial_results.json`。为遵守“仅追加本报告”的要求，没有修改脚本；在调用环境中对该单一路径的 `Path.write_text` 做运行时抑制，其他测试逻辑原样执行，39 条结果照常打印，终端有 `READ_ONLY_GUARD | retained historic adversarial_results.json`。同时设置 `PYTHONDONTWRITEBYTECODE=1` 和 `PYTEST_ADDOPTS='-p no:cacheprovider'` 避免项目字节码与 pytest 缓存写入。测试本身的临时隔离 runtime 与 CLI 临时数据按原逻辑创建、清理；不触碰主服务已有审批或插件状态。这不是未经保护的原始落盘执行，差别只在旧证据文件保留与缓存关闭。

| 实跑项目 | 本次真实结果 |
| --- | --- |
| 前端产物检查 | `frontend/dist/index.html present` |
| pytest | **collected 11 items；11 passed in 10.83s**，无 skipped；T3/T4、T5/T6 分别合并为测试函数，因此 T1–T13 标签并非 13 个 pytest item |
| 真实 LLM | `test_t10_live_llm_real_tool_calling_and_redaction PASSED`，未跳过 |
| 新增永久回归 | T11 Manifest/staging、T12 host envelope、T13 SQLite 中途故障注入均 PASSED |
| 对抗脚本 | **SUMMARY \| PASS=39 FAIL=0 TOTAL=39** |
| 权限与资源 | open/symlink/hardlink/readlink/kill/subprocess/socket/udp/ctypes 均 `PERMISSION_DENIED`；`UDP_DELIVERY_EVIDENCE \| none`；超大 RPC `PLUGIN_FRAME_TOO_LARGE`，原 PID 6531 已消失 |
| 审批热插拔与重复请求 | 隔离 runtime 卸载重装后 HTTP 200、COMPLETED、原 messages 保留；并发重复审批 `[200, 400]` |
| Manifest 与协议边界 | 三项原畸形 Manifest 均 HTTP 400、`partial_db_mutation=False; copied=False`；标量 RPC 返回 HTTP 200 + `ok:false` + `PLUGIN_MALFORMED_OUTPUT` |
| SSE 与版本 | 小批量 ID 精确匹配 `[295,296,297]`；大批量 `230/230`；重装 revision `7 → 9` |
| CLI | 预装 `['workspace-ops', 'policy-guard']`；catalog `['policy-guard', 'rogue-probe', 'workspace-ops']` |
| 进程/FD | 隔离 leftover/zombie worker **0**；FD **8 → 8**；verify 最终零僵尸/残留检查通过 |

以上 0 泄漏对应本次有限实跑，不扩张为长期任意负载保证。verify 阶段标题仍写 T1–T10，但实际收集执行的是 11 项，包含 T11–T13。

#### 2. 线上 HTTP 与权限收紧

独立真实 HTTP 请求：`GET /`、`GET /api/health`、`GET /api/plugins` 均 **200**。向 `POST /api/probes/run` 发送 `{"plugin_id":"workspace-ops","tool_name":"fs_list","args":{"path":"."}}` 得到 **403**，正文明确 `Capability plugins must run through the AgentLoop governance pipeline`。请求前后插件行完全相同，结束 `/api/health` 仍为 **200**。

最后只读确认：host PID **5893**；仅两个常驻 worker **5895、5896**，均为主服务子进程；`workspace-ops`、`policy-guard` 保持 enabled、config_revision=1。既有会话 `sess_3d15c9391c18` 保持 **AWAITING_APPROVAL / Step 4**。本次没有批准/拒绝该审批，没有安装、启停、改配置、重启或卸载主服务插件，也没有停止端口 8787 服务。

#### 3. 真实 Chromium 桌面、窄屏与初始失败/Retry

使用 Python Playwright 驱动系统 `/usr/bin/chromium`，版本 **156.0.8078.129**。默认 Playwright 浏览器包不存在，改用已安装系统 Chromium 完成；未安装依赖或输出新截图文件。一次窄屏自动化等待误用了不含 hidden 的 heading selector，随后改为移动 Tab 和 `include_hidden=True` 完成，该等待问题不计为产品故障。

| 场景 | 实际观察 |
| --- | --- |
| 桌面 1440×900 | viewport/document/body 宽度均 **1440**。Tasks 标题 x=16、任务标题 x=296、Plugin Dock 标题 x=1101，三栏层级清楚；标题字号 12/14/12px。既有 `Human Approval Required` 滚动进入可视区域后为 visible；没有提交审批。 |
| 窄屏 390×844 | viewport/document/body 均 **390**。Tasks、Agent Stage、Plugins(2) 三 Tab 逐个点击后 document 宽度仍 **390**；审批卡可见，插件区可切换访问，非强挤三栏。 |
| 热控与安装交互 | 两种视口均有 2 个 Hot Configuration 按钮；仅打开/关闭本地安装抽屉，`Local Plugin Catalog` 可见，document 宽度仍等于 viewport。未执行安装、保存、开关、重启或卸载。 |
| 正常浏览器错误 | 两种视口均 **pageerror=[]、console_error=[]、mutating_requests=[]**。SSE Live 成立。 |
| 沙箱脚注 | 两种视口滚动后均可见；桌面 x=1099/y≈804/width=327，窄屏 x=15/y≈748/width=361；均约 82px 高、**10px** 字号、`rgb(161,161,170)` 灰字。可访问但低对比小字，不算高质量风险披露的最终形态。 |
| 初始 API 500 注入 | 用 `page.route('**/api/health')` 仅在浏览器拦截返回 500，真实后端未改动。两种视口均显示 `Unable to connect to LoomHarness` 和 role=alert 的明确错误；等待 **4s** 后仍可见，已修复原短暂 toast 消失后伪装空态问题。错误态宽度均正常。 |
| 点击 Retry | 停止拦截后点击顶部 **Retry**；两种视口均错误 heading=0、alert=0、SSE Live=True，并恢复工作台，宽度仍为 1440/390。 |
| 注入场景错误区分 | pageerror 均为 **0**。每种视口观察到 **19 条**健康请求被模拟 500，相应 console 只有浏览器预期的 `Failed to load resource ... 500`；没有其他未处理 JS 错误。故正常场景“零 console error”成立，不能把故意注入失败场景也写成 console 总数为零。 |

初始失败期间 19 次 health 请求是实际保留项：`App.tsx` 在每个 SSE `loom` 事件都触发 `refreshGlobal()`，而新连接会回放历史事件，造成全局四 API 刷新放大。当前错误态与 Retry 工作正常，但缺少请求合并/去重与失败退避。本次只读操作没有产生业务 mutation；浏览器结束后健康 200、插件行不变。

### 代码与文档抽查结论

已抽查全部指定模块：`backend/agent_loop.py`、`db.py`、`plugin_manager.py`、`sandbox_host.py`、`sandbox_runner.py`、`server.py`、`event_bus.py`，以及 `frontend/src/App.tsx`、实际位于 `frontend/src/components/PluginDock.tsx` 的插件组件和审批组件；三份 README/设计/测试文档均检查。

`AgentLoop` 的 session lock、热更新上下文提示与 before/tool/after 路径实现清楚；真实模型调用通过 `asyncio.to_thread`，不直接阻塞 async 事件循环。`db.py` 原子审批方法及异常 rollback 被 T13 真实 SQLite 触发器覆盖，持久化 `runtime_meta` 避免旧 revision 求和碰撞。`server.py` 先订阅、循环回放并去重，`event_bus.py` 的 overflow 哨兵允许重连恢复。`sandbox_host.py` 明确检查响应 bool ID、result/error XOR 和 error.code/message 类型，并 kill/wait；clean ENV、隔离进程组及帧/超时限制有实跑证据。前端初始 loading/error/retry、详情 request generation 丢弃、插件 actionBusy/catch 都有实现，正常和错误恢复 UI 已亲测。

文档主要产品承诺已限定受控本地插件和开启 policy-guard 的标准工具结果路径，较初版有明确改善。仍有三处一致性缺口：设计文本顶部六表已更新，但架构图/ADR/工作流 notes 仍写五表；测试文档 T11 把 copytree 失败概括为完整原子替换失败回滚；Issue 5 声称 host/runner 统一拒绝 bool ID，而 runner 请求读取实际上没有该校验。以上应按当前成品纠正，不重新恢复已被实证修复的旧扣分。

为不止依赖源码推断，本次额外启动一个独立、只读的 `sandbox_runner.py` 进程，加载 catalog 中 workspace-ops，**只发送 ping/错误形状/shutdown，不执行工具**。请求 `{"jsonrpc":"1.0","id":true,"method":"ping"}` 实际返回 `{"jsonrpc":"2.0","id":true,"result":{"ok":true,...}}`；请求 `[]` 返回 `PLUGIN_RUNTIME_ERROR` 与 `.get` AttributeError，非规范 Invalid Request；shutdown 后退出码 **0**。该进程 PID 7186 已退出，没有改动 5895/5896 主 worker。故“请求侧版本/类型未严格校验”是本次真实复现，不只是历史沿用。

### 核心亮点（Strengths）

1. **真实垂直闭环。** 不是包装外部 Agent 框架：本地文件执行、治理、HITL、消息/checkpoint、热插拔提示、CLI 和 Web 均真实运行，真实 LLM 测试未跳过。
2. **可复现负向验证。** 原 39 项对抗已永久纳入 verify；null/bool、JSON-RPC XOR、SQLite 中途 ABORT 等前轮细微缺陷进入回归，修复具有可追踪证据。
3. **宿主持有状态的架构清楚。** 插件故障与会话状态分离，审批事务、单调版本与 SSE 完整回放都有独立实测；本次测试后 worker/FD 未增加。
4. **UI 修复不是仅编译通过。** 桌面/窄屏审批及热控可访问，初始错误保持并成功 Retry，正常场景没有 pageerror 或 console error。
5. **产品范围总体克制。** 明确放弃市场、多租户、时间旅行和内核容器实现，README 对应用层防御及脱敏路径的边界说明实质改善。

### 诚实保留缺口（Remaining Gaps）

| 优先级 | 当前缺口 | 证据与影响 |
| --- | --- | --- |
| **P0（仅针对任意恶意插件隔离承诺）** | audit hook/包装器不是可信 OS 边界 | 同 UID、整数 FD 放行、dir_fd 未重建、inode/TOCTOU 与未审计调用仍保留；该目标未核销。按人工信任的受控本地插件交付可接受，不应以修改文案冒充技术全部修复。 |
| **P1** | 安装失败恢复与 DB/文件一致性 | `plugin_manager.py:451–473` 移走旧目录后如新 replace 和恢复 replace 都失败，恢复异常被吞，finally 仍删 backup；替换完成后才 DB upsert，没有跨系统恢复协议。源码确认风险，本次不向主服务注入故障；T11 只覆盖 copytree 失败，不能证明此路径。 |
| **P1（协议完整性）** | runner 请求侧不严格，host 侧已修 | 本次独立 ping 接受 jsonrpc=1.0/id=true，数组请求生成泛化运行错误。host 当前自行生成合法请求，所以未复现外部 HTTP 权限绕过；但双向协议质量与文档声明不符。 |
| **P2** | SSE 回放引发刷新放大 | 两种错误态都实际拦截 19 次 health 请求；每事件四全局 API + detail fetch，无合并/取消/退避，长期高事件量成本和竞态仍未证明。 |
| **P2** | UI 风险说明与细节打磨 | 边界脚注 10px 低对比，主要限定 native 风险，弱于 README 对未钩住 OS/FD 的说明；actionBusy 与 saving 为分离状态，未形成所有保存/开关/生命周期动作统一互斥。 |
| **P2** | 生命周期、外部副作用与长期稳定性 | 没有统一 install/toggle/uninstall 与 Step 的线性化证明，没有外部写入/checkpoint exactly-once、长时间 stderr 回压、长期资源和完整断电保证。有限 0 泄漏不升级为无限期保证。 |
| **P2** | 文档与历史语义 | 五/六表混写、T11/Issue 5 覆盖口径需修；既有快照保持历史不可变，需生成版本标注；scripted planner 依赖全历史 called_tools，重复审计 turn 不等同自由规划。 |

本次在受控本地演示目标下未发现新的核心阻断，保留高优先级安装/协议项，不把它们藏进“全部 P0/P1 已完成”。初评 1 P0+6 P1 的口径仍为 **4 CLOSED / 3 PARTIAL / 0 OPEN**：P1-3/4/5/6 已关闭列明原缺陷；P0-1、P1-1、P1-2 保留上述边界。本次独立 UI 实测补强 P2-1 已实现错误重试的证据，但不宣告所有异步行为完美。

### 面向当前成品的五个深度面试追问

1. **安装恢复协议：** 旧目录已移到 backup，新目录 replace 失败且恢复 replace 也失败时，为什么 finally 还删除 backup？请设计兼顾保留旧安装、DB upsert 故障与重启恢复的状态机，并列出故障注入点和恢复幂等规则。
2. **热插拔一致性：** 同一 Step 在 before hook、工具 await、after hook 之间与 toggle/config/uninstall 交错时，你承诺哪个时间点的新策略生效？如何使用 generation、配置快照和锁顺序证明没有检查后替换或错误 checkpoint 覆盖？
3. **沙箱信任边界：** hardlink/UDP 原探针封堵后，整数 FD、dir_fd、TOCTOU 和未钩住 syscall 仍存在。你如何区分故障隔离、应用层治理与恶意代码隔离？如果产品必须执行陌生插件，最小 OS 级隔离方案是什么，UI 应如何准确展示？
4. **协议与测试分层：** host 的 bool/XOR 回归通过，但真实 runner 接受版本 1.0 与 bool ID。请给出请求/响应/ready 三类 envelope 的契约与错误映射，并说明内存假 IPC、真实子进程、HTTP E2E 分别能证明什么。
5. **恢复与前端负载：** 初始 API 失败在 4s 窗口触发 19 次 health 请求，来自 SSE 历史回放。如何合并刷新、限制并发、退避并保持 Last-Event-ID 不漏事件？当工具写入已完成但 checkpoint 未提交时，你又如何选择幂等键、重执行或明确放弃 exactly-once？

**最终结论：4.00 分，有条件通过。** 新增 UI 错误恢复、严苛 host envelope 与原子审批回归已被本次独立实跑认可；下一步最有价值的改进是保护安装 backup 恢复、补齐 runner 请求契约、合并 SSE 驱动刷新，并统一 UI 与文档信任边界。当前冻结成品足以展示较强产品判断与工程闭环，尚不是生产级任意恶意插件执行平台。

## 独立全量复评报告 Round 3（Post-Hardening Re-Scoring）

评审日期：2026-12-28，独立执行窗口约 15:18–15:21（UTC+8）。评审对象为 `/home/ubuntu/loom-harness` 当前成品。本轮依据亲自运行的自动化验证、真实 runner 子进程、系统 Chromium 与源码检查重新评分，保留全部历史章节。

**本轮总分：4.00 / 5.00。Verdict：有条件通过“受控本地插件 Agent Harness”交付验收。** 安装异常恢复尾项与前端刷新放大已核销，三类指定非法 runner 请求全部按标准拒绝。完整严格协议仍有显式 `params:null` 类型残余；任意恶意插件的 OS 级隔离仍不属于已验收能力。因此不接受“全部 P0/P1 已关闭”或“任意故障跨文件/DB 原子性已证明”的无条件结论。

### 只读执行与证据保护

未修改业务、前端、插件或 `tests/adversarial_probe.py`，未停止端口 8787 的主服务。本轮唯一主动持久化的项目文件写入是追加本章节。没有生成截图、脚本或新的项目日志。

亲自执行 `cd /home/ubuntu/loom-harness && bash verify.sh`。为保护旧证据，通过调用环境中的 shell `python3` 包装，仅在执行对抗脚本时运行时抑制目标 `docs/adversarial_results.json` 的 `Path.write_text`；脚本本体及全部探针逻辑保持原样。终端打印 `READ_ONLY_GUARD | retained historic adversarial_results.json`，执行前后 SHA-256 一致。同时设置 `PYTHONDONTWRITEBYTECODE=1`、`PYTEST_ADDOPTS='-p no:cacheprovider'`，关闭项目字节码与 pytest 缓存写入。验证所需的隔离临时 runtime、workspace 与 CLI 临时数据按原测试创建并清理，未向主服务安装、启停、重启、卸载插件或提交审批。这是带历史证据落盘保护的真实五阶段执行，不是未经保护的证据覆写执行。

### 三项定向改进核销表

`CLOSED` 对应本轮列明的缺陷与验证范围；`PARTIAL` 表示指定复现已修，但同项完整契约仍有实测残余。

| 定向改进 | 原状态 → 本轮状态 | 独立实证与代码依据 | 范围及保留项 |
| --- | --- | --- | --- |
| 1. P1-1 安装双失败备份保护与 DB/文件异常回滚 | **PARTIAL → CLOSED（列明异常路径）** | `backend/plugin_manager.py:459–500` 将 `db.upsert_plugin` 放进文件交换的同一 try/except；成功写库后才设置 `committed=True`；finally 仅在 committed 时清理备份。DB 异常会删除已换入的新目录并恢复旧目录；新交换及恢复两次 replace 均失败时保留 `.backup_*` 并在 400 错误中返回备份路径。T11 本次 PASSED，Case 5 注入 DB upsert 异常并验证旧 manifest 恢复、无备份残留；Case 6 注入连续 replace 失败，验证恰有一份备份、旧 manifest 保持完整，再仅在隔离测试中恢复。 | 关闭上一轮“finally 删除最后备份”和“DB upsert 不在回滚保护内”尾项。实现是异常补偿，文件系统与 SQLite 没有共同事务；SIGKILL/断电窗口、恢复自动化与完整生命周期线性一致性仍未验证。双失败时保留可恢复旧副本，不承诺自动恢复成功。 |
| 2. P1-2 双向 JSON-RPC 2.0 | **PARTIAL → PARTIAL（指定请求缺陷已关闭，严格 params 残余）** | `backend/sandbox_runner.py:326–390` 已验证 dict、版本、非布尔 int/str id、非空字符串 method；数组 params 返回 -32602。独立 runner PID 7789 的错误版本+bool id、正确版本+bool id、顶层 `[]` 全部返回 **-32600 / id:null**；正常 shutdown 返回 ok、退出 **0**。T12 本次 PASSED，已永久包含上述真实子进程回归。Host 侧响应 XOR、bool id 与 error.code/message 类型检查仍成立。 | 额外真实请求 `{"jsonrpc":"2.0","id":6,"method":"ping","params":null}` 返回 **result.ok=true**。`:374–377` 使用 `req.get("params")`，把显式 null 与省略 params 一起归一化为 `{}`。省略 params 可作为可选参数处理，但显式 null 不满足本次要求的“params 为 dict”。应区分字段缺失与 null，并补负向回归，整项暂不宣告严格完整关闭。 |
| 3. D1 / P2-1 / P2-4：SSE 合并/退避、卡片互斥、高对比度边界卡片 | **PARTIAL → CLOSED（本轮定向范围）** | `App.tsx:28–79,119–149` 使用 in-flight 防重、260ms SSE 合并、失败计数与 2s/4s/8s…上限 15s 退避；Retry 清零并 force 刷新。两种视口初始 500 的准确 4s health 请求数均 **19 → 1**，下降 **94.74%**；解除拦截后 Retry 均恢复。`PluginDock.tsx:43,55–81,123–125,263–265,287–325` 统一 `cardBusy=saving||actionBusy`，保存/开关/重启/卸载共用禁用与入口守卫。边界卡片 `:582–591` 实测 **11.5px、约 9.58:1**，两种视口滚动后完整可见；明确受控本地插件、非内核沙箱、same-UID FD/dir_fd 与未钩住 syscall 风险，与 README 对齐。 | 卡片互斥依据源码，不向主服务执行生命周期动作以冒充交互测试。4s 是有限初始失败场景，不是持续高事件吞吐证明；退避只阻止刷新，不是定时自动重试器。in-flight 期间 dirty 标志没有统一尾随调度，最后一批事件能否最终刷新仍需高延迟专项验证。 |

三项定向组为 **2 CLOSED / 1 PARTIAL**。第 2 项的三类指定 runner 复现均已关闭，但其更严格 params 契约仍保留；没有把新增发现隐藏在 P2。

### 本轮全量自动化验证

终端明确输出 `ROUND3_VERIFY_EXIT_CODE=0` 与 `HISTORIC_RESULTS_SHA256_UNCHANGED`。五阶段按顺序完成。

| 验证项目 | 本轮真实结果 |
| --- | --- |
| 前端产物 | `frontend/dist/index.html present` |
| pytest | **collected 11 items；11 passed in 10.27s**，无 skipped |
| 真实 LLM | `test_t10_live_llm_real_tool_calling_and_redaction PASSED`，不是 Mock 或跳过 |
| 增强 T11–T13 | T11 含 Case 5/6；T12 含真实 runner 请求侧；T13 SQLite checkpoint 触发器中途 ABORT；三项均 PASSED |
| 独立对抗探针 | **PASS=39 / FAIL=0 / TOTAL=39** |
| 权限与超大帧 | open、symlink、hardlink、readlink、kill、subprocess、socket、UDP、ctypes 均 PERMISSION_DENIED；UDP 接收证据 none；超大帧 PLUGIN_FRAME_TOO_LARGE，原 PID 7758 已消失 |
| 异常输入与协议 | 原三种畸形 Manifest 均 400，partial_db_mutation=False、copied=False；标量 RPC 为结构化 PLUGIN_MALFORMED_OUTPUT，而非 500 |
| SSE 与 revision | 小批量回放 ID 精确匹配；大批量 **230/230**；重装 revision **7 → 9** |
| 审批与热插拔 | 隔离 runtime 热卸载/重装后 200、COMPLETED、原 messages 保留；重复审批 **[200,400]** |
| CLI | 预装 `workspace-ops`、`policy-guard`；catalog `policy-guard`、`rogue-probe`、`workspace-ops` |
| worker / FD | 隔离 leftover/zombie worker **0**，FD **8 → 8**；verify 最后零残留检查通过 |

零 worker/FD 增量对应上述有限回归，长期负载、stderr 回压、完整 graceful shutdown 与断电行为仍属于未验证范围。

### 真实 runner 独立操作

独立启动 catalog 的 `workspace-ops` runner，仅加载模块并发送协议请求，不执行任何工具。使用项目现有 workspace/data 路径作为环境配置，不创建业务 fixture，不改动主 worker。

| 实际请求 | 实际响应 |
| --- | --- |
| `{"jsonrpc":"1.0","id":true,"method":"ping"}` | jsonrpc=2.0，id=null，error.code=**-32600** |
| `{"jsonrpc":"2.0","id":true,"method":"ping"}` | id=null，error.code=**-32600** |
| `[]` | id=null，error.code=**-32600**，不再是 .get AttributeError |
| `{"jsonrpc":"2.0","id":4,"method":"ping","params":[]}` | id=4，error.code=**-32602** |
| `{"jsonrpc":"2.0","id":5,"method":3}` | id=5，error.code=**-32600** |
| `{"jsonrpc":"2.0","id":6,"method":"ping","params":null}` | **result.ok=true**，严格对象类型残余 |
| `{"jsonrpc":"2.0","id":99,"method":"shutdown"}` | id=99，result.ok=true，退出码 **0** |

PID **7789** 已退出；未触碰主服务的 worker **7564、7565**。

### Chromium 双视口与四秒失败窗口

使用 Python Playwright 驱动系统 `/usr/bin/chromium`，版本 **156.0.8078.129**。每个正常/失败场景使用新 browser context。失败场景仅通过 `page.route('**/api/health')` 在浏览器端返回 500，后端未变更。

4s 统计从该页面首个真实 `/api/health` request 事件的单调时钟开始，统计 `[t0,t0+4s)` 内实际发出的请求，而非路由注册数或源码推测。每种视口观察满 4s 后才解除路由拦截，点击 exact name 为 **Retry** 的按钮。

| 观察项 | 1440×900 | 390×844 |
| --- | --- | --- |
| 正常 viewport / document / body 宽度 | **1440 / 1440 / 1440** | **390 / 390 / 390**；Tasks、Agent Stage、Plugins(2) 三 Tab 分别切换仍相同 |
| 正常 pageerror / console error | **0 / 0** | **0 / 0** |
| 正常业务 mutation 请求 | **0** | **0** |
| SSE | Live | Live |
| 边界卡片 | 滚动后全部入视口；x=1099，width=327，height≈156.81 | Plugins Tab 滚动后全部入视口；x=15，width=361，height≈156.81 |
| 边界正文 | **11.5px**；rgb(63,63,70)；背景 rgba(244,244,245,0.9) | 同左 |
| 正文对比度 | **约 9.58:1** | **约 9.58:1** |
| 4s 初始 500 health 请求数 | **1**，offset=0.000s；上一轮 19 | **1**，offset=0.000s；上一轮 19 |
| 4s 后持久错误 | `Unable to connect to LoomHarness` 仍可见；宽度1440 | 同左；宽度390 |
| 注入场景错误 | pageerror=0；console error=1，为预期模拟 500 资源错误 | 同左 |
| 解除拦截 + Retry | 工作台恢复、SSE Live、alert=0、pageerror=0、宽度1440 | 工作台恢复、SSE Live、alert=0、pageerror=0、宽度390 |

对比度按 WCAG 相对亮度公式计算，将卡片 0.9 alpha 背景与 dock 的 `#FAFAF8` 合成后取值，四舍五入到两位小数。正文从上一轮 **10px / rgb(161,161,170)** 改为上述更大字号与深色文本。仍是紧凑工具 UI 的小字号，但指定高对比度风险披露已实测成立。

4s 窗口只出现初始一次请求，没有出现第 2 次失败，故指数序列 2/4/8s 的实现依据源码，不能声称本轮浏览器已逐段测量该序列。SSE 历史事件回放结束后没有自动定时重试；持久错误与用户 Retry 恢复成立。

### 主服务 HTTP 与状态保护

本轮亲自请求 `GET /`、`GET /api/health`、`GET /api/plugins`，均 **200**。发送无状态副作用的非法 capability probe：`POST /api/probes/run`，body 为 `{"plugin_id":"workspace-ops","tool_name":"fs_list","args":{"path":"."}}`，实际返回 **403**，响应明确 capability 必须走 AgentLoop governance pipeline。

浏览器与指定 HTTP 验证前后，完整 `/api/plugins` JSON 与 `/api/sessions` JSON 均相同。结束健康仍 200，host PID **7563**，仅两个常驻 worker **7564、7565**，均由该 host 持有。两个插件保持 enabled、config_revision=1。没有批准/拒绝旧审批，也没有修改既有会话或插件状态。与旧报告 host PID 不同是本轮开始前的既有现场状态，本轮未重启服务。

### 文档零漂移抽查

| 检查 | 本轮结论 |
| --- | --- |
| verify 阶段标题 | 已改为 **T1–T13 + Live LLM**，实际仍为 11 个 pytest item；T3/T4、T5/T6 分别合并为函数，口径一致 |
| 设计六表 | P0 目标、架构图 `SQLite WAL: 6 tables`、ADR D2 都为六表；DDL 实际创建 sessions、checkpoints、approvals、events、plugins、runtime_meta 六表 |
| 历史五表描述 | AI Workflow Notes 已明确“初版5表，Gate3补 runtime_meta 共6表”，属于带版本的历史记录，不再是当前五/六表冲突 |
| TEST_AND_DEBUG T11/T12/Issue8 | Case 5/6 与真实 runner 三类非法请求均已进入回归，标题与实际执行一致；上一轮“只测 copytree，却写完整回滚”及“runner 接受 bool，却写已拒绝”的指定漂移已消除 |
| UI / README | 卡片已明确 Controlled Local Plugins、应用层 PEP578、非内核、same-UID FD/dir_fd 和 unhooked syscalls，信任边界对齐 |
| 仍需限定的表述 | Issue8 泛称 params 校验时，应注明显式 null 目前接受；“DB失败完整还原”仅覆盖 T11 注入的异常补偿，不覆盖 crash 原子性；Issue5 中 result/error XOR 属 Host 响应侧契约，Runner 侧校验的是请求 |

指定阶段标题与六表口径已通过抽查；由于 params 契约残余，整份文档不标为“绝对零漂移”。旧调试日志的8/8结果有对应历史问题背景，保留而非覆盖成11/11。

### 更新后的总核销统计

沿用初评 **1 P0 + 6 P1**，当前为 **5 CLOSED / 2 PARTIAL / 0 OPEN**，较 Round 2 的4 CLOSED / 3 PARTIAL新增关闭 P1-1。

| 编号 | Round 2 / 上轮全量复评 | Round 3 | 当前依据或边界 |
| --- | --- | --- | --- |
| P0-1 插件权限隔离 | PARTIAL | **PARTIAL** | 原链接/信号/UDP攻击已拒绝；受控本地插件的应用层纵深防御成立。任意恶意插件、同UID、FD/dir_fd、inode/TOCTOU、未钩住系统调用与native/C扩展仍需要OS级隔离 |
| P1-1 Manifest / 安装恢复 | PARTIAL | **CLOSED（列明异常路径）** | 深层 schema、DB异常补偿与双replace失败保留备份均有增强T11实证 |
| P1-2 双向RPC | PARTIAL | **PARTIAL** | 三类指定 runner 请求已规范拒绝；显式params:null仍接受，不满足本次严格dict契约 |
| P1-3 SSE回放/慢消费者 | CLOSED | **CLOSED** | 230/230分页回放再次通过；维持原核销范围 |
| P1-4 单调revision | CLOSED | **CLOSED** | 7→9重装回归再次通过 |
| P1-5 审批/checkpoint事务 | CLOSED | **CLOSED** | T13真实SQLite事务中途ABORT再次通过 |
| P1-6 probe旁路 | CLOSED | **CLOSED** | 主服务真实403及39探针再次通过 |

**P0-1保持受控本地插件、应用层纵深防御口径。** 通过本地受控交付并未把原恶意代码隔离目标技术核销；该PARTIAL不能通过修改承诺变成CLOSED。

P2单列：**P2-1 CLOSED（显式错误/Retry、详情过期丢弃与本轮合并/busy范围）**；**P2-4 CLOSED（边界/脱敏文案限定与卡片披露范围）**。P2-2生命周期并发、外部副作用exactly-once与长期资源保证，以及P2-3历史快照版本/scripted turn语义仍延后、未核销。本轮SSE风暴与边界低对比度子项关闭，不将所有异步尾随刷新与全部UI动作竞态都算作已证明。

按初评全部11个编号合计为 **7 CLOSED / 2 PARTIAL / 2延后未核销**。三项定向组、7个P0/P1编号和11个总缺陷的统计口径分别列明，避免重复计数。

### 四阶段六维评分演进

使用原1–5分整数尺度重新评分；每个维度均基于当前实证而非沿用“全绿即满分”。本轮进步关闭了具体尾项，但还没有达到Exceptional的完整验证与生产级打磨要求，因此整数评分保持4。

| 维度 | 初评 | Round 1 | Round 2 | Round 3 | 当前依据与扣分 |
| --- | ---: | ---: | ---: | ---: | --- |
| D1 产品审美与交互判断 | 4 | 4 | 4 | **4** | 两视口与三Tab无溢出、正常零错误、持久错误及Retry实证；19→1刷新抑制、高对比度卡片和统一cardBusy改善明显。风险正文仍为11.5px，全部操作组合与高延迟尾随刷新没有浏览器验证，保留精细打磨扣分 |
| D2 工程实现与调试能力 | 3 | 4 | 4 | **4** | 11/11、真实LLM、39/39、CLI和零泄漏亲测；T11双失败/DB异常、T12真实runner、T13事务ABORT形成永久回归。params:null的新细微边界尚未覆盖，不给5 |
| D3 技术设计与架构能力 | 3 | 4 | 4 | **4** | FSM/插件/独立worker/SQLite/EventBus职责清楚；安装补偿保护旧副本，单调revision、审批事务及分页SSE成立。跨文件/DB crash原子性、生命周期线性化和外部副作用exactly-once仍未完成 |
| D4 使用AI开发的能力及效率 | 3 | 3 | 4 | **4** | 三项加固精确回应上一轮独立发现，负向回归与文档同步可复现，真实模型路径成立。只据当前产物与记录计分；未知开发过程不加分，严格params表述仍需收口 |
| D5 时间规划、优先级与范围控制 | 4 | 4 | 4 | **4** | 聚焦backup、协议和刷新三类高价值尾项，核心闭环未回归，P2-2/3明确延后，未扩张市场/多租户/VM范围。75min仍是计划而非本轮独立核实耗时，多轮精修也不是严格单轮流程满分 |
| D6 异常、安全、隐私与产品边界 | 1 | 3 | 4 | **4** | 原权限绕过均拒绝、畸形输入4xx零mutation、probe403、fail_closed及事务回滚通过；UI/README信任边界统一。受控插件目标下评分，P0的OS边界与严格params残余保留，长期/任意攻击保证未验收 |
| **算术平均** | **3.00** | **3.67** | **4.00** | **4.00** | 本轮 `(4+4+4+4+4+4)/6=24/6=4.00`，使用Python核算 |

演进为 **3.00 → 3.67 → 4.00 → 4.00**。本轮四秒请求下降94.74%、备份保留与标准错误响应得到实证认可；六维整数尺度未跨越5分门槛，不人为用修复次数抬高总分。

### 冻结前五个面试追问

1. 如何区分省略params与显式null，并用真实runner回归固定请求契约？哪些协议要求是JSON-RPC标准，哪些是本项目的限制？
2. 旧文件移入backup后宿主SIGKILL，或SQLite提交后尚未清理backup时重启，如何识别安装阶段并幂等恢复？保留副本与跨系统事务原子性分别承诺什么？
3. SSE刷新正在等待API时收到最后一批事件，in-flight分支设置dirty后谁保证尾随刷新？如何用延迟注入验证最终一致性而不恢复刷新风暴？
4. 同一步before/tool/after与config/toggle/uninstall交错时，新策略在哪个边界生效？如何规定锁顺序与快照generation，且避免把外部写入说成exactly-once？
5. 若未来必须接纳陌生插件，应用层守卫之外的最小OS隔离、凭据授权与资源模型是什么？怎样同步改变UI和README而保留当前受控插件边界？

## 独立复核 Round 4（Option A 最终收口重评）

评审日期：2026-12-28；独立执行窗口约15:32–15:37（UTC+8）。依据当前源码、两次完整verify、独立真实worker、隔离startup恢复与系统Chromium重新评估，保留全部历史章节。

**最终评分：4.00 / 5.00，D1–D6均4分；受控本地插件交付有条件通过。本轮三项改进并非全部达到指定验收。** P1-2显式null残余已关闭，六个P1实现6/6 CLOSED；P0-1保持PARTIAL。单步工具链配置快照及启动恢复成立。真实有会话页面仍取消SSE尾随；持续事件的4秒错误窗口实际2次health，而非指定1次。两项是实际前端遗留，不能归入OS隔离Non-Goals或写成全项通过。

### 只读约束及证据保护

阅读Round 3结论与六维rubric，审阅sandbox_runner、agent_loop、plugin_manager、App.tsx、T12/T14及相关API。未编辑任何源码、测试或`tests/adversarial_probe.py`，未停止/重启8787服务，未修改实时审批和插件状态。唯一主动持久化项目文件写入为追加本章节及SOP Retro；测试runtime、workspace、CLI按原测试在隔离临时目录创建清理。浏览器未保存截图、脚本或业务fixture。

亲自完整执行两次`bash verify.sh`，均Exit 0。设置`PYTHONDONTWRITEBYTECODE=1`和`PYTEST_ADDOPTS='-p no:cacheprovider'`，调用环境shell函数仅在对抗脚本最后写`docs/adversarial_results.json`时抑制该`Path.write_text`，全部39项探针逻辑及原脚本不变，结果直接打印。第二次外层Python核对历史结果SHA-256前后均为`019546a72449310ff45ab8da7d804bf5318a72a5a99bb09a9accb1c1c72b19be`，输出`HISTORIC_HASH_UNCHANGED True`；指定五份源码/测试及对抗脚本执行前后哈希一致，输出`SOURCE_HASHES_UNCHANGED True`。

### 三项核心改进核销

| 改进 | 独立状态 | 实证与源码依据 |
| --- | --- | --- |
| P1-2省略params与显式null区分 | **CLOSED（列明worker契约）** | runner:375–392仅字段缺失默认{}；null及数组-32602/INVALID_PARAMS。T12真实子进程null负断言、省略参数ping正断言两次PASSED；独立worker另亲测三种参数与shutdown退出0 |
| SSE in-flight尾随同步 | **PARTIAL** | App:43–46、77–96存在dirty/finally尾随。但真实8787既有会话页面三次仅1次health，未发第2次。空会话浏览器对照正确2次，尾随在首次完成约262ms后启动。activeSessionId改变触发App:162–169 cleanup清除共享timer，与观察一致 |
| 单步配置快照及启动残片恢复 | **CLOSED（列明交错/恢复路径）** | agent_loop:359–364同步取得before/owner/after，await工具后不重读after配置。T14真实fs_read后改库关闭脱敏，当步仍脱敏，库中新值保留。plugin_manager:242–308在bootstrap调用恢复；T14验证stage清理、孤立backup恢复及事件。独立隔离startup成功后第二次reconcile空actions、事件2→2 |

“Step-entry”需限定：冻结发生在Phase B、planner返回后，不是_execute_one_step最初入口。已固定的是before→execute→after配置链；planner等待期的active tools/current_rev及checkpoint snapshot尚未统一冻结。T14采用真实worker调用后的受控交错，不是所有toggle/uninstall/install的生命周期线性化证明。

### 完整verify实测

| 项目 | 本轮结果 |
| --- | --- |
| verify/产物 | 两次Exit **0**；frontend/dist/index.html present |
| pytest | 两次均**12/12 PASSED**，10.53s、10.83s，无skipped |
| 真实LLM | T10两次PASSED，非Mock、非跳过 |
| 永久回归 | T11安装DB异常/双replace保备份、T12真实RPC、T13 SQLite中途ABORT、T14快照/启动恢复均通过 |
| 对抗探针 | 两次均**39 PASS / 0 FAIL / 39 TOTAL** |
| 权限 | open/symlink/hardlink/readlink/kill/subprocess/socket/UDP/ctypes均PERMISSION_DENIED；UDP投递none |
| 超大帧/坏形状 | PLUGIN_FRAME_TOO_LARGE且原PID消失；三类坏manifest 400、DB/复制零部分变更；标量RPC结构化PLUGIN_MALFORMED_OUTPUT |
| SSE/revision | **230/230**分页回放；重装**7→9** |
| 审批/热插拔 | 隔离卸载重装后COMPLETED、原messages保留；重复审批[200,400] |
| CLI | 预装workspace-ops/policy-guard；catalog含policy-guard/rogue-probe/workspace-ops |
| 资源 | 两次隔离leftover/zombie worker均**0**；FD第一次**8→8**、第二次**7→7**；最后零僵尸/临时worker检查通过 |

各次FD基数因验证宿主不同，增量均0。有限回归不包含长时压力或完整断电矩阵。

### 独立真实runner协议操作

独立加载catalog workspace-ops，PID **9007**，ready帧合法，不执行工具或业务写入；逐条发送并断言：

| 实际请求 | 实际响应 |
| --- | --- |
| health，id=1，省略params | **-32601 / UNKNOWN_METHOD**；参数校验合法放行后进入方法分发 |
| health，id=2，params:null | **-32602 / INVALID_PARAMS**，id=2 |
| health，id=3，params:[1,2] | **-32602 / INVALID_PARAMS**，id=3 |
| ping，id=4，省略params | **result.ok=true**，id=4 |
| shutdown，id=99，省略params | result.ok=true，**退出码0** |

清单中的health是HTTP API命名，不是当前worker RPC方法；worker健康方法为ping。参数放行已验证，health成功result则接口不提供，没有把-32601伪报成功。JSON-RPC标准允许数组位置参数；本项目方法仅支持对象命名参数，数组-32602按本项目方法契约验收，不称标准禁止数组。显式null违反结构化params要求。P1-2 CLOSED限定列明双向envelope及当前host有ID/对象参数契约；完整batch/notification和全部标准ID形式不是本轮交付能力。

### Chromium专项实测

Python Playwright驱动`/usr/bin/chromium`，版本**156.0.8078.129**。A/B用add_init_script将EventSource替换为EventTarget mock，向实际loom监听器发送事件；health在浏览器route延迟或500，其他接口保持真实。C使用真实SSE。每场景新context，记录request/requestfinished单调时钟、pageerror、console.error及mutation。

#### A：450ms首次in-flight期间单事件

| 场景 | health数 | 首次完成offset | 第2请求offset | pageerror/console.error/mutation |
| --- | ---: | ---: | ---: | --- |
| 真实既有会话第1次 | **1** | 0.458s | 无 | 0/0/0 |
| 真实既有会话第2次 | **1** | 0.461s | 无 | 0/0/0 |
| 真实既有会话第3次 | **1** | 0.458s | 无 | 0/0/0 |
| 空会话对照，仅浏览器/api/sessions返回[] | **2** | 0.458s | **0.720s** | 0/0/0 |

每页仅推1条事件。真实会话页面观察旧mock stream closed、新stream active，符合首次refresh选中会话触发effect重建；空会话只有一个stream，尾随在首次完成后约262ms启动。对照证明尾随机制本体存在，但真实初始会话切换取消它。**场景A未通过**，in-flight末条事件的全局收敛仍有缺口。

#### B：500期间每80ms持续SSE，首request起4秒

| 观察 | 1440×900 | 390×844 |
| --- | --- | --- |
| 4秒health数 | **2** | **2** |
| request offsets | **0.000、2.310s** | **0.000、2.317s** |
| 实际事件 | 50条 | 49条 |
| 4秒后横幅/错误heading | 均可见 | 均可见 |
| pageerror | 0 | 0 |
| console.error | 2条，均模拟HTTP500资源错误 | 同左 |
| 解除拦截，exact Retry | alert=0、错误heading=0，工作台恢复 | 同左 |
| mutation | 0 | 0 |

App:74首次失败退避2秒，:140–142仅在窗口内忽略事件；持续事件跨过2秒后安排260ms请求。这是有界退避、没有风暴，但**不满足指定4秒仅1次**。Round 3的1次证据来自历史回放结束后的有限事件场景，条件不同；不判为同条件已证明回退，也不将本轮2次写成1次。持久错误与Retry恢复通过。

#### C：正常双视口

| 观察 | 1440×900 | 390×844 |
| --- | --- | --- |
| viewport/document/body | **1440/1440/1440** | **390/390/390** |
| 移动Tab | 不适用 | Tasks、Agent Stage、Plugins(2)逐一切换，宽度仍390/390/390 |
| pageerror/console.error | **0/0** | **0/0** |
| SSE/mutation | 真实Live / 0 | 真实Live / 0 |

场景C通过，零水平溢出；正常零console.error与故意500的预期资源错误分别统计。

### 恢复幂等与现场保护

另在/tmp/loom_r4_reconcile_*建立独立workspace/SQLite/runtime，第一次startup/shutdown后把workspace-ops移入.backup_workspace-ops_aabbccdd，创建.staging_qa_aabbccdd。第二runtime真实startup后target存在、backup消失、stage消失，再reconcile得到[]且事件数**2→2**。两runtime均shutdown，目录自动清理。

浏览器前后/api/plugins及/api/sessions原始响应完全相同，输出**STATE_UNCHANGED True**；所有浏览器mutation列表为空。最终/api/health为200/status=ok，主PID保持**8696**，仅常驻worker **8697、8698**且由host持有，global_plugin_revision=0，installed_plugins=2。独立worker9007已退出；没有动实时审批及插件。

### P0/P1最终逐项核销

| 编号 | Round 3 | Round 4 Final | 当前证据/边界 |
| --- | --- | --- | --- |
| P0-1 权限隔离 | PARTIAL | **PARTIAL** | 原权限攻击39探针通过；应用层纵深防御，same-UID FD/dir_fd、inode/TOCTOU、未钩住syscall/native需OS隔离，README/UI限定受控插件 |
| P1-1 Manifest/安装恢复 | CLOSED | **CLOSED** | T11深schema、DB补偿及双replace保backup；新增T14及独立startup恢复/幂等通过 |
| P1-2 双向RPC | PARTIAL | **CLOSED（列明worker契约）** | null-32602，省略参数ping成功，shutdown0；T12永久双断言与host envelope通过 |
| P1-3 SSE回放/慢消费者 | CLOSED | **CLOSED** | 230/230服务端回放通过；前端尾随另列P2 |
| P1-4 单调revision | CLOSED | **CLOSED** | 7→9重装通过 |
| P1-5 审批/checkpoint事务 | CLOSED | **CLOSED** | T13真实ABORT及重复审批[200,400]通过 |
| P1-6 probe旁路 | CLOSED | **CLOSED** | T8 capability probe403及原探针范围通过 |

初评7个P0/P1编号：**6 CLOSED / 1 PARTIAL / 0 OPEN**；其中**6/6 P1 CLOSED**。P0-1保留原任意恶意代码隔离目标的技术边界，Non-Goals声明不将它变成技术CLOSED。

### 真实遗留与Non-Goals

| 类别 | 状态 | 影响/处理 |
| --- | --- | --- |
| **真实P2：初始有会话SSE取消尾随** | PARTIAL/未核销 | 最后事件未触发第2次全局同步；应拆分stream生命周期与全局timer，补有会话加载/切换回归 |
| **真实P2：持续事件4秒请求预算** | 指定1次未通过 | 2次有界请求、无风暴；明确至少4秒初始静默预算或修改验收承诺，补持续事件测试 |
| **已有P2-2：生命周期线性化** | 局部改善，未全核销 | 配置链冻结，但planner等待期、toggle/uninstall/install及checkpoint版本尚未统一；外部写入/checkpoint无exactly-once |
| **已有P2-3：历史快照/scripted turn** | 维持延后 | 本轮未改历史不可变版本标注及scripted重复turn语义 |
| **恢复健壮性（源码观察）** | 完整故障路径未覆盖 | stage清理ignore_errors后无存在性复查，失败可能仍记录CLEANED；目标存在保留backup并重复DETECTED；成功路径幂等已实测 |
| **Non-Goals：OS容器/命名空间** | 明确不提供 | 当前仅受控本地插件，不能承接陌生任意恶意native插件隔离承诺 |
| **Non-Goals/未验收：完整断电与长时运行** | 不作保证 | 文件/SQLite无共同事务；新目录已换入但DB未提交crash、多backup择优、长时stderr/FD压力未在实测矩阵 |

P2-1已实现持久错误、Retry、详情过期丢弃及合并子项继续认可，但整体异步收敛保留PARTIAL，不沿用“全部尾随CLOSED”。P2-4披露维持上轮列明范围CLOSED。

### Initial → Round 3 → Final六维评分

采用1–5整数尺度；5分要求Exceptional的生产化打磨、主动边界处理与清晰取舍。修复次数及全绿计数不自动升分。受控目标闭环保持Strong，浏览器P2及恢复/生命周期边缘仍未跨越5分门槛。

| 维度 | Initial | Round 3 | Round 4 Final | 实证与扣分 |
| --- | ---: | ---: | ---: | --- |
| D1 产品审美与交互判断 | 4 | 4 | **4** | 双视口/三Tab无溢出，持久错误和Retry成立；初始选会话取消尾随，状态组合尚未全打磨 |
| D2 工程实现与调试 | 3 | 4 | **4** | 两次12/12、39/39、真实LLM/CLI/0泄漏，T12/T14真实永久回归；effect切换和持续事件缺永久测试，恢复故障审计有粗边 |
| D3 技术设计与架构 | 3 | 4 | **4** | FSM/worker/SQLite/EventBus职责明确，工具链冻结与startup补偿补强；全Step版本、跨文件DB crash、生命周期线性化仍局部 |
| D4 AI辅助开发与效率 | 3 | 4 | **4** | 精确回应独立发现并补T12/T14，真实模型回归；SSE一般路径自测遗漏effect切换，1次承诺超出持续事件实证 |
| D5 时间规划与范围控制 | 4 | 4 | **4** | 聚焦三项高收益收口，无容器/市场/多租户扩张、核心无回归；两项指定浏览器条件未达成，预算和单轮流程无新增满分证据 |
| D6 异常/安全/隐私/边界 | 1 | 4 | **4** | null标准错误、脱敏冻结、fail_closed、事务/权限通过；仍需受控信任前提和更完整恢复故障处理 |
| **均分** | **3.00** | **4.00** | **4.00** | Python核算18/6、24/6、24/6 |

Final较Initial提高1.00分；Round 3→Final保持4.00。核销实质改善为5 CLOSED/2 PARTIAL→6 CLOSED/1 PARTIAL；整数同档不否定真修复，也不掩盖浏览器残余。

### 五个最终面试追问

1. activeSessionId的effect cleanup为何清掉finally刚创建的尾随timer？如何分离stream身份和全局刷新并防切换丢事件？
2. 首次失败2秒退避与持续事件4秒最多1次如何兼容？应改预算还是承诺，计时锚点及永久测试怎么定义？
3. Phase B快照与真正Step入口有何不同？planner await后tools/revision/HOOK_DECISION/checkpoint如何表示同一时点？
4. stage清理失败、多backup、目标存在但DB版本不同、replace失败时，怎样实现可重入且诚实的恢复审计？
5. JSON-RPC标准结构与本项目命名参数限制有何区别？未来batch/notification与陌生插件OS隔离应如何分别扩展？

**最终裁决：4.00/5.00，有条件通过受控本地插件交付；6/6 P1 CLOSED，P0-1 PARTIAL。** 协议及局部一致性/恢复可以核销；SSE两项指定浏览器条件未全部通过，不能宣称所有高风险能力已技术关闭。

## SOP Retro

Keep：保留只读独立复核、真实子进程、隔离故障注入与完整verify，按缺陷编号及实测范围核销。
Fix：如实保留SSE effect重建丢尾随与持续事件4秒2次，纠正“全场景1次”和“Step最初入口冻结”的过宽表述。
Next Rule：异步修复必须同时覆盖有/空会话、in-flight/身份切换及持续事件/失败退避组合，才允许标记最终CLOSED。


## 独立复核 Round 5（Option B 内核级隔离与全项收口重评）

评审日期：2026-12-28；本次独立执行窗口约15:55–15:59（UTC+8）。评审对象为当前冻结成品，现场端口为8787。采用原六维1–5整数rubric，并以亲自执行的测试、真实Chromium和隔离子进程为依据。

**Round 5 Final：4.17 / 5.00；D1–D6为4、5、4、4、4、4。** 本地Harness交付通过，新增Linux文件/网络内核防线验收通过，两条Round 4真实前端P2均关闭。完整“任意恶意代码宿主保护”仍为有条件验收；整步配置冻结已成立，但“全部生命周期变更都遵循同一步快照”仍有独立复现的残余。

### 执行范围与约束记录

亲自阅读了sandbox_runner.py、sandbox_host.py、agent_loop.py、plugin_manager.py、App.tsx、PluginDock.tsx、README.md、DESIGN_AND_DECISIONS.md和test_ui_e2e.py，并核对T14/T15及相关server/db实现。没有编辑源码或测试脚本，没有停止或重启8787，没有修改其审批或插件状态。浏览器仅使用GET和本地响应拦截；独立runtime及原生探针在临时目录运行并清理。

**约束偏差如实记录：** 本次直接执行原版`bash verify.sh`，其中对抗脚本按既有实现自动重写了`docs/adversarial_results.json`，pytest也采用默认缓存配置。执行前未像Round 4那样拦截结果写入，因此不能声称“除报告外没有任何自动文件写入”。源码和测试未被修改；没有擅自恢复历史结果文件，以免再次违反指定写入范围。该偏差属于本次复核执行纪律，不作为产品功能缺陷或产品评分扣分依据。

### 完整六阶段verify亲跑结果

本次`bash verify.sh`完整运行一次，末尾明确输出`CRITIC_ROUND5_VERIFY_EXIT=0`。不是仅分别运行部分测试，也不是引用开发者日志。

| 阶段 | 独立结果 |
| --- | --- |
| [1/6] 前端产物 | frontend/dist/index.html存在，通过；该阶段为产物存在性检查，不是重新build |
| [2/6] pytest | **13 passed in 12.08s**，无skipped；T10真实LLM、T11–T15均PASSED |
| [3/6] 对抗探针 | **39 PASS / 0 FAIL / 39 TOTAL** |
| [4/6] 真Chromium永久回归 | **4/4 PASS**；A health=2，B四秒health=1且Retry后=2；桌面/移动零溢出、零错误、Landlock文案存在 |
| [5/6] CLI | 预装workspace-ops、policy-guard；catalog含rogue-probe，通过 |
| [6/6] I4资源 | 零僵尸及零临时测试worker残留，通过 |

39探针再次给出：权限open/link/symlink/readlink/kill/subprocess/socket/UDP/ctypes全部PERMISSION_DENIED，UDP投递none；超大帧为PLUGIN_FRAME_TOO_LARGE且PID消失；三个畸形manifest为400且无DB/复制部分变更；230/230 SSE回放；重装revision为7→9；重复审批为[200,400]；隔离进程FD为8→8。永久UI测试服务器使用随机端口及独立runtime，不改8787现场。

### 内核级隔离独立实测

宿主内核为`6.18.38+`。生产`/api/health`为200，host_pid为10658。`sandbox_isolation`返回landlock=true、landlock_abi=7、landlock_net=true、netns=true、no_new_privs=true，mode为kernel_landlock_v7_netns。`/api/plugins`两项运行插件逐项返回相同内核能力。

独立探针保留ctypes/CDLL引用后调用`_apply_kernel_isolation`，**没有调用任何sys.addaudithook**。对文件和网络操作直接调用libc，而非借Python守卫得到拒绝。另预先打开外部目录FD，隔离后调用原生openat，以覆盖dir_fd语义。

| 原生操作 | 返回值 / errno | 现场结论 |
| --- | --- | --- |
| libc.open('/etc/passwd') | -1 / **13 EACCES** | 内核拒绝 |
| libc.open(临时外部fixture) | -1 / **13 EACCES** | 内核拒绝 |
| libc.openat(隔离前打开的外部目录FD, 'external') | -1 / **13 EACCES** | 内核拒绝，不依赖路径包装 |
| libc.link(外部fixture, 获准写入目录/linked) | -1 / **18 EXDEV** | 跨Landlock权限域硬链接拒绝，目标不存在 |
| libc.open(获准目录/inside) | fd=4 / errno=0 | 正向控制成功，非所有文件操作一概失败 |
| libc.connect(原生TCP socket, 回环地址) | -1 / **13 EACCES** | TCP内核拒绝 |
| libc.bind(原生TCP socket, 回环地址) | -1 / **13 EACCES** | TCP内核拒绝 |
| libc.sendto(原生UDP socket, 回环接收端) | -1 / **101 ENETUNREACH** | NetNS内核拒绝；宿主UDP实收**0字节** |

子进程退出码0，无stderr。注意该helper返回结构中的audit_hook/rlimit是默认描述字段：本独立子进程确实未安装hook，也未调用其rlimit helper。本表的“无hook证明”依据探针执行流程，不依据这两个字段；生产runner会随后实际安装hook。

真实安装插件的`/proc/<pid>/status`与namespace inode亦亲自读取：

| 进程 | PID | NoNewPrivs | net namespace |
| --- | ---: | ---: | --- |
| 本次宿主观察进程 | — | — | net:[4026531833] |
| workspace-ops生产runner | 10659 | **1** | **net:[4026532252]** |
| policy-guard生产runner | 10661 | **1** | **net:[4026532326]** |

两worker均由10658持有，UID映射后的有效UID为1000，net inode均与宿主不同。这里的CapEff包含新user namespace内能力，不应解释为取得宿主root能力。

#### P0-1的准确状态

**原生文件/网络绕过子项CLOSED，P0-1原始“任意恶意插件宿主保护”总项仍PARTIAL。** 这次确实跨过了Round 4仅有应用层守卫的技术边界；保留PARTIAL不是忽略Landlock成果，也不是因为未做Docker而机械扣分。

额外独立无hook子进程调用`libc.kill(10658, 0)`，实际返回**0 / errno=0**。仅进行无副作用权限探测，没有发送终止、暂停或其他破坏性信号。它证明Landlock文件/TCP规则与NetNS并未同时建立跨进程信号权限边界。原始P0涉及宿主信号权限，因此完整恶意native隔离仍不能总项关闭。

README与设计文档明确未提供PID namespace、seccomp-bpf、cgroup v2，UI也披露这些Non-Goals；该披露合理且实际可见。现有Python信号审计拒绝仍成立。陌生native代码场景需要额外进程/信号控制及资源模型。Linux不支持对应原语时采用诚实降级；本次未在非Linux机器执行降级实测。

### 对实时8787的独立Chromium重测

使用系统Chromium **156.0.8078.129**及异步Playwright。与永久脚本独立实现，不编辑或复用其main。A/B在浏览器把EventSource替为可控EventTarget，只注入loom事件；REST页面和既有会话来自真实8787。C使用真实EventSource连接。

A使用异步route延迟450ms，等待首health已开始后180ms注入事件，因此事件确实处于in-flight窗口，不依赖阻塞式sleep与页面加载时机。B用浏览器setInterval每80ms注入事件，以首health请求时间为四秒计时锚点，四秒后停止，再解除500并点exact Retry。

| 场景 | 1440×900 | 390×844 |
| --- | --- | --- |
| A：health请求数 | **2** | **2** |
| A：请求offset | 0.204s、0.924s | 0.151s、0.871s |
| A：首请求完成offset | 0.662s | 0.608s |
| A：完成至尾随启动 | 约262ms | 约262ms |
| A：全局stream | **1个，未closed** | **1个，未closed** |
| B：四秒内health数 | **1** | **1** |
| B：注入事件 | **49条** | **49条** |
| B：错误横幅/Retry | 四秒后可见 | 四秒后可见 |
| B：Retry恢复 | 总health=2，alert=0 | 总health=2，alert=0 |
| B：点Retry至新health | 约83ms | 约40ms |
| C：viewport/document/body宽度 | **1440/1440/1440** | **390/390/390**，三个Tab均相同 |
| C：实时Kernel徽章 | 两项`Kernel: Landlock v7 + NetNS`，可见 | 同左，Plugins页可见 |
| C：真实SSE Live | 可见 | 可见 |

A正常运行及C正常页面均pageerror=0、console.error=0。B没有pageerror；500为故意注入响应，不将预期资源错误计为产品异常。所有场景mutation请求列表均为空。移动端亲自点击真实标签Tasks、Agent Stage、Plugins (2)，而非仅检查隐藏DOM中的Landlock文字。

浏览器前后`/api/plugins`和`/api/sessions`原始响应逐字节一致，输出`LIVE_STATE_UNCHANGED True`。最后health仍200、host PID仍10658，global_plugin_revision仍0。生产两worker保持10659、10661。

**Round 4两条真实P2均CLOSED：** 既有会话自动选中不再取消尾随；持续事件四秒错误预算从两次改为一次，Retry即刻恢复。App.tsx的全局stream与activeSessionId解耦、timer仅unmount清理、首档catch后5000ms退避与本次观察一致。

### Step顶部冻结与启动恢复核销

| 本轮工程升级 | 状态 | 独立依据及保留范围 |
| --- | --- | --- |
| 真Step-top配置快照 | **CLOSED（配置变更交错）** | agent_loop在_call_planner前同步取得tools/before/after/plugin_snapshot/tool_owners；T15 Part B亲跑证明planner await期间改redact_secrets，当步结果仍脱敏，PAUSED checkpoint仍旧配置/revision，新配置保留到后续步 |
| 全部生命周期统一快照 | **PARTIAL** | B2仍有live-owner fallback，独立中途enable实测与Step snapshot不一致，详见下段 |
| stage清理失败诚实事件 | **CLOSED（startup路径）** | reconcile不再ignore_errors，删除后复查；T14故障注入保留目录并发PLUGIN_STAGING_CLEAN_FAILED，亲跑PASSED |
| 多backup择优恢复 | **CLOSED（列明目录路径）** | 按mtime/name降序；T14验证新marker恢复、旧backup保留，亲跑PASSED |
| 保留backup跨重启去重 | **CLOSED（正常可重入路径）** | runtime_meta持久flag；独立两个新runtime依次startup/shutdown，PLUGIN_BACKUP_DETECTED数量**1→1**，再次reconcile为[]，backup保留 |

独立生命周期反例在临时runtime执行：先禁用workspace-ops，Step入口planner收到tools=[]；在planner内启用workspace-ops并返回fs_list。工具实际成功执行，工具message的is_error=false，但同一步PAUSED checkpoint的workspace-ops.enabled仍为false。根因对应agent_loop.py:529–532：live_owner存在而step_tool_owners缺失时，代码直接采用live_owner。

这是**P2：中途enable/install的新工具进入当步**，不是本轮config冻结失败，也未修改8787。若契约是“新增能力下一Step才生效”，应移除该fallback并返回PLUGIN_UNAVAILABLE；live检查只承担disable/uninstall的即时撤销。卸载重装同ID的代际绑定、全部生命周期线性化仍未全面实现。

startup恢复的三条指定扣分项均有实现及执行证据。跨文件/SQLite的断电原子性未成为共同事务；runtime flag写入与事件append亦是分开的事务，极窄崩溃窗口可能漏审计提示。当前去重证明覆盖正常重启，不覆盖所有指令级中断。install_plugin补偿路径仍存在ignore_errors用法，本轮修正的是reconcile的stage诚实上报，不把全部文件删除路径写成已收口。

### 原P0/P1及Round 4扣分项对照

| 编号/扣分项 | Round 4 | Round 5 Final |
| --- | --- | --- |
| P0-1 | PARTIAL，应用层 | **PARTIAL总项；文件/网络内核子项CLOSED**，原生host signal 0仍成功 |
| P1-1 Manifest/安装恢复 | CLOSED | **CLOSED（原列明范围）**；指定startup故障/多backup/去重补强 |
| P1-2 双向RPC | CLOSED | **CLOSED（原worker契约）**；T12通过 |
| P1-3 服务端SSE | CLOSED | **CLOSED**；230/230通过 |
| P1-4 单调revision | CLOSED | **CLOSED**；7→9通过 |
| P1-5 审批/checkpoint事务 | CLOSED | **CLOSED**；T13真实SQLite ABORT通过 |
| P1-6 默认probe治理旁路 | CLOSED | **CLOSED**；原403回归通过 |
| 真实P2：既有会话取消尾随 | 未核销 | **CLOSED**，实时两视口health=2 |
| 真实P2：四秒持续事件请求预算 | 未达1次 | **CLOSED**，实时两视口health=1且Retry恢复 |
| planner等待期配置与checkpoint统一 | 未全Step冻结 | **CLOSED（配置交错）**；生命周期新增能力另列P2 |
| startup清理失败/多backup/重复提示 | 缺完整证据 | **CLOSED（本轮指定路径）** |

初评7个P0/P1编号仍为**6 CLOSED / 1 PARTIAL**，六个P1均关闭；这不掩盖P0内核防线从无到有的实质进步。原P2-3历史快照版本/scripted turn语义继续延后。外部副作用exactly-once、长时间资源压力、多租户隔离仍不在已验收范围。

### Initial → Round 4 → Round 5 Final六维评分

| 维度 | Initial | Round 4 | Round 5 Final | 具体升降分依据 |
| --- | ---: | ---: | ---: | --- |
| D1 产品审美与交互判断 | 4 | 4 | **4** | 两条实测SSE状态缺陷修复，双视口/三Tab零溢出，持久错误/Retry和实时内核徽章成立。小字号权限chip及边界正文、全部键盘/可访问性与复杂操作组合仍未达到Exceptional打磨；修复后保持Strong |
| D2 工程实现与调试 | 3 | 4 | **5** | 六阶段13/39/4全绿、真实LLM、真实原生内核拒绝、故障注入和零泄漏均亲跑；把两条实际浏览器缺陷永久并入verify，并由独立实时测试确认。按本地交付范围跨越生产意识/主动回归门槛；未因测试数量单独给满分 |
| D3 技术设计与架构 | 3 | 4 | **4** | Step-top配置统一与startup恢复补强，内核/应用层分层清楚。独立enable反例证明live-owner fallback破坏完整能力快照；跨FS/DB断电与代际线性化仍有边界，故不升5 |
| D4 AI辅助开发与效率 | 3 | 4 | **4** | 四项升级精确回应独立反馈，永久负向回归与文档/API/UI同步。未知开发过程不推定；README末尾重复能力项与设计文档末尾重复ADR行保留文档粗边，且全生命周期措辞仍过宽 |
| D5 时间规划与范围控制 | 4 | 4 | **4** | 四项升级均有实质交付，没有半接入重型容器或市场功能；Non-Goals明确。75min仍是原计划，多轮精修超出原单轮流程；本轮没有独立总工时证明，不因修复完成自动给5 |
| D6 异常/安全/隐私/边界 | 1 | 4 | **4** | Landlock/NetNS/NoNewPrivs真实成立，原生openat/link/TCP/UDP拒绝，恢复审计诚实且错误预算通过。native signal 0残余、非Linux降级未现场验证、资源/外部副作用边界仍在，因此不宣称全面恶意代码保护或给安全满分 |
| **均分** | **3.00** | **4.00** | **4.17** | Python核算18/6、24/6、25/6=4.1666667 |

Round 4→Round 5提高0.17分，Initial→Round 5提高1.17分。D1/D3/D6同档并非忽略修复：整数rubric的Strong档允许细小P2，Exceptional则要求更完整的边界处理；本次依据残余反例保留4分。

### 五个最终面试追问

1. 当Step入口tools为空，为什么中途enable仍允许live-owner fallback执行？如何统一新增能力的下一Step生效与禁用能力即时撤销？
2. Landlock ABI v7已有文件和TCP约束，native kill(host_pid,0)为何仍成功？怎样独立建立跨进程信号与IPC边界，而不是仅披露未做容器？
3. _apply_kernel_isolation的audit_hook/rlimit默认true如何避免被独立调用误读？当netns失败但Landlock成功时，UI应如何准确表达UDP及各层能力？
4. backup持久flag与事件分两次提交，崩溃发生在两者之间时如何保留至少一次提示且可去重？mtime择优如何结合安装generation避免错误版本恢复？
5. 永久UI回归如何固定“事件确实处于in-flight”和真实移动Tab可见性，而不是仅依赖sleep与DOM文字存在？本轮独立异步注入与精确Tab操作应如何纳入长期回归？

**最终裁决：通过本地Harness交付及本轮文件/网络内核隔离专项验收；两条Round 4真实前端P2关闭。拒绝“所有原始扣分项及任意恶意插件保护全部CLOSED”的无条件结论。** 本次无新增P1产品阻断；P0总项保留限定PARTIAL，新增生命周期能力快照残余按P2记录。生产服务、审批和插件状态保持不变。

## SOP Retro

Keep：保留独立真实Chromium、无audit原生syscall、生产/proc交叉核验及隔离故障注入，把修复验证永久接入verify。
Fix：完整verify会自动写结果与缓存，复核前必须拦截非授权持久化；同时区分文件/网络内核防线、信号权限与完整生命周期快照，避免全项收口措辞超出实证。
Next Rule：安全验收增加无副作用native signal 0与预开dir_fd；Step验收增加planner等待期enable/install/disable/uninstall代际组合，报告写入范围在运行验证前先检查。

## Round 6 Independent Delta Re-Verification

评审日期：2026-12-28，独立执行窗口16:08–16:11（UTC+8）。Round 5基线为 **4.17 / 5.00（4、5、4、4、4、4）**。本轮读取前五轮记录、指定后端/前端增量及测试，亲自执行原版 `bash verify.sh`、实时 `/api/health` 与 `/proc` 检查，并补充隔离SQLite故障注入、无hook原生探针、即时禁用与独立Chromium断言。实际组件路径为 `frontend/src/components/SessionStage.tsx`、`frontend/src/components/PluginDock.tsx`。未编辑生产源码或测试，未停止8787服务；完整verify按现有实现自动更新对抗结果与pytest缓存，额外探针使用临时目录。

**Round 6：4.17 / 5.00。** 指定信号权限、helper元数据、中途enable反例、backup去重事务窗口均已关闭。六阶段全绿；本地Harness及列明内核边界通过验收。完整恶意多租户隔离与全部生命周期代际线性化继续保留限定边界。

### 六阶段亲跑与生产隔离证据

完整日志：`/tmp/loom-round6-independent-verify.log`（临时证据）；执行命令显式输出 **VERIFY_EXIT_CODE=0**。

| 阶段 | 独立结果 |
| --- | --- |
| [1/6] 前端产物 | `frontend/dist/index.html`存在；此阶段仅检查存在性。另执行 `tsc --noEmit -p frontend/tsconfig.json`，退出0 |
| [2/6] pytest | **13 passed in 12.10s**；无skip；真实LLM T10及T11–T15全部PASSED |
| [3/6] 对抗探针 | **39 PASS / 0 FAIL / 39 TOTAL**；230/230 SSE回放、revision 7→9、重复审批[200,400]、FD 8→8、独立残留/僵尸0 |
| [4/6] Chromium UI E2E | **5/5 PASS**；A health=2；B四秒health=1、Retry后=2；1440/390px与三移动Tab无溢出；D筛选及关闭Toast通过 |
| [5/6] CLI | 预装workspace-ops、policy-guard；catalog含rogue-probe，通过 |
| [6/6] 资源卫生 | 零僵尸、零临时测试worker残留；额外探针完成后再次检查仅剩两个生产runner |

`curl -fsS http://127.0.0.1:8787/api/health`成功。开始和结束均为host PID **12713**、installed_plugins=2、global_plugin_revision=0。API实报Landlock ABI=7、netns/no_new_privs/landlock_net及两项scope均true；生产runner另实报audit_hook/rlimit=true。

| /proc实读进程 | PID | PPid | NoNewPrivs | net namespace |
| --- | ---: | ---: | ---: | --- |
| 主服务 | 12713 | — | — | `net:[4026531833]` |
| workspace-ops | 12720 | 12713 | **1** | `net:[4026532252]`，与主服务不同 |
| policy-guard | 12722 | 12713 | **1** | `net:[4026532326]`，与主服务不同 |

### Round 5残余与Round 6增量逐项核销

CLOSED仅对应表中具体契约与证据；PARTIAL保留未覆盖的完整要求。本轮指定修复未发现OPEN项。

| 项目 | 状态 | 精确代码 / 测试与独立证据 |
| --- | --- | --- |
| ABI v6+ signal / abstract Unix scoping | **CLOSED** | `backend/sandbox_runner.py:208–218,272–277`使用24字节v6属性及两个scope位，仅restrict成功后置true。`tests/test_harness.py:1090–1120` T15 A断言native kill为[-1,1]。另独立无audit子进程直调 `libc.kill(12713,0)`实得 **[-1,1] / EPERM**；在allow_network=True、netns=False条件下连接宿主预建抽象Unix监听socket亦得 **EPERM(1)**，排除了NetNS造成拒绝的混淆 |
| standalone helper如实元数据 | **CLOSED** | `sandbox_runner.py:131–142`默认audit_hook/rlimit=false；`main():473–502`后续施加限制和安装hook后设置。T15 A `:1115–1116`及独立原生子进程均确认false；生产API确认为true |
| Step入口禁用、中途enable不得偷跑 | **CLOSED（指定反例）** | `agent_loop.py:237–253`在planner前冻结；`:527–531`只从step_tool_owners取owner，live_owner仅作撤销检查，无回退。T15 C `:1187–1228`亲跑：当步tool_calls_used=0、PLUGIN_UNAVAILABLE、checkpoint enabled=false；下一Step执行成功。另独立planner中途disable实测tool_calls_used=0与PLUGIN_UNAVAILABLE |
| 全部生命周期绑定同一安装代际 | **PARTIAL** | 此次修复关闭“Step入口缺工具、中途enable/install新增工具”路径；`:530–531`未比较live与snapshot的安装generation。同ID卸载重装、已有工具换包及拦截链全部交错仍未获得完整线性化证明，不扩张为所有生命周期严格代际绑定 |
| backup flag + PLUGIN_BACKUP_DETECTED单事务 | **CLOSED（保留backup去重分支）** | `db.py:188–224`在同一transaction内检查flag、写flag、插events；`plugin_manager.py:312–324`调用后再publish。T14 `:969–999`验证择优恢复及重复reconcile事件仍为1。额外SQLite BEFORE INSERT events触发器RAISE(ABORT)实测 **flag=false/event=0**；移除触发器重试得 **flag=true/event=1**；再次调用返回None。消除Round 5两事务漏提示窗口 |
| typed dismissible Toast | **CLOSED（已接入动作）** | `App.tsx:21–24,38–45,190–329,400–435`有四种tone、定时清理、创建/执行/暂停/审批及插件成功反馈、status/polite和关闭按钮。永久Scenario D `test_ui_e2e.py:259–275`通过；额外Chromium实读role=status、aria-live=polite并点击关闭 |
| 所有动作统一Toast / 负向反馈覆盖 | **PARTIAL（小型UX尾项）** | `App.tsx:240–251`发送成功未调用showToast；插件安装/配置/启停/重启/卸载与probe失败仍由PluginDock局部catch/inline error显示，并非全部转全局error Toast。永久D只验Step与一次toggle成功，不涵盖每种tone或全部动作失败；错误已有反馈，不是未处理拒绝 |
| Audit分类、live计数与空筛选态 | **CLOSED（当前高亮事件集）** | `components/SessionStage.tsx:201–252,285–297,517–585`四组分类、派生计数、aria-pressed和明确空态。永久D `:278–310`通过；额外Chromium逐项核对计数与事件类型：All=3、Security=0、Hot-Swap=2、Policy=1，Security空态可见，pageerror=0 |
| Stage Revision Diff pill与SigScope badge | **CLOSED** | `SessionStage.tsx:298–300,347–360`取最近有diff checkpoint并展示首项/full title；`PluginDock.tsx:157–162`只在alive/landlock/signal scope有效时显示SigScope，字段见 `types.ts:18–19`。额外浏览器初始断言两项SigScope徽章；禁用一项后剩1项，Stage实际显示 `Hot-Swap Step 1: workspace-ops: disabled`且title非空 |
| README / ADR重复尾行 | **CLOSED** | `README.md`共45行、`DESIGN_AND_DECISIONS.md`共75行；逐项检查末40行及实质长行计数，重复项均空。尾部仅正常Documentation列表与单条AI Workflow Notes，无Round 5重复能力/ADR项 |
| 零文档漂移的绝对要求 | **PARTIAL（精确性尾项）** | 能力字段、scope、代际反例与13/39/5结果已同步；但README:34及DESIGN:70将无hook抽象socket/openat/raw TCP等一起归于T15，而当前T15 A没有抽象socket、openat或TCP操作断言。抽象socket本轮独立补测通过，openat/TCP是Round 5独立证据。`test_ui_e2e.py:1–12`说明未列新增D；`:270`注释称OFF then ON，实际仅点击一次。属于证据入口/注释精度，不是对应功能失败 |

### Before (Round 5) → After (Round 6) Six-Dimension Score Table

沿用整数1–5 rubric；关闭指定残余不自动把Strong提升为Exceptional。D4/D5按可核实仓库与过程边界计分，不追认未知AI效率或总工时。

| 维度 | Before：Round 5 | After：Round 6 |  earned-score依据与保留扣分 |
| --- | ---: | ---: | --- |
| D1 产品审美与交互判断 | 4 | **4** | Toast、分类chips/计数/空态、diff pill实测改善；所有动作Toast覆盖、10px级chip/徽章、全面键盘/辅助技术测试仍有尾项 |
| D2 工程实现与调试 | 5 | **5** | 13/39/5真实全绿，真实LLM、故障回滚、无hook native拒绝、独立UI及零泄漏均成立；保留本地交付范围内Exceptional，不以标题或测试数量代替证据 |
| D3 技术设计与架构 | 4 | **4** | 明确新增能力下一Step与即时撤销，flag/event原子提交修复具体窗口；同ID安装代际、完整生命周期线性化、跨FS/SQLite断电仍未闭合 |
| D4 AI辅助开发与效率 | 4 | **4** | 精确回应Round 5反例，负向回归与文档去重复有效；全局零doc drift尚有证据引用尾项，未新增足够独立开发历史支持5分 |
| D5 时间规划与范围控制 | 4 | **4** | 增量聚焦原残余和小型UX，不接入半成品重型隔离；75min为原预算，多轮精修历史与总工时未获新的独立证明，保持4 |
| D6 异常/安全/隐私/边界 | 4 | **4** | native host signal EPERM、abstract IPC scope、诚实metadata与原子告警均关闭；非Linux/旧ABI降级未现场验证，资源/多租户和外部副作用边界继续限制满分 |
| **平均分** | **4.17** | **4.17** | Python核算 `(4+5+4+4+4+4)/6=25/6=4.1666667`，两位小数4.17 |

历史进展保持 **Initial 3.00 → Round 1 3.67 → Round 2 4.00 → Round 3/4 4.00 → Round 5 4.17 → Round 6 4.17**。本轮同档评分保留了具体修复成果，不复写既有历史分数。

### 诚实Non-Goals与小型观察

原P0-1中已复现的文件/网络/宿主信号权限绕过均有对应关闭证据；原始“任意恶意插件全面宿主保护”总项继续PARTIAL，六个P1沿用列明范围CLOSED。本项目未提供PID namespace、seccomp-bpf、cgroup v2多进程资源账本、租户认证隔离、外部副作用exactly-once或所有故障点的断电原子性；这些是明确范围边界，不因缺Docker机械扣分。非Linux/旧ABI的降级分支本轮没有跨平台实测。

Timeline的All指高亮治理事件集，不是全部原始events；每组显示最后20条，但计数统计已加载全组。总高亮事件为0时整个Timeline隐藏；空态仅针对已有Timeline下的零匹配类别。永久D最后打印的hotswap/policy数量来自动态Locator，切回All后都会重新计算，不能把日志 `hotswap=3 policy=3`当各组历史计数；其切换时断言通过，额外独立计数检查已补证。建议将这些展示/日志范围明确化，并将本轮原子去重故障注入与抽象IPC无hook探针永久纳入回归。

## SOP Retro
Keep：保留独立无hook原生探针、实时/proc交叉核验、真实Chromium和完整六阶段verify，修复按具体反例核销。
Fix：修正文档测试入口、动态Locator统计与全部动作Toast覆盖的小型漂移；不把新增能力快照扩大为完整安装代际线性化。
Next Rule：每次隔离或事务增量都加入独立负向/正向控制与永久故障回归；评分只按证据升级，范围、进程清理与三行Retro在提交前复查。
