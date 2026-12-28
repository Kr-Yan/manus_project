# ShipGate MCP 独立质量与边界评审

**Overall Score：3.33 / 5.00。Verdict：BLOCKED，演示闭环可运行，发布门禁暂不通过。**

评审时间：2026-12-28。评审对象：`/home/ubuntu/shipgate-mcp`，实时服务 `http://127.0.0.1:8080`。本次仅新增测试与评审报告，未修补产品实现。所有操作使用 Python HTTP/socket 客户端，没有使用共享浏览器；界面判断依据 HTML/CSS/JS 与真实接口状态，不包含浏览器渲染、移动端截图或视觉验收。

## 六维评分

| 维度 | 分数 | 具体证据与扣分理由 |
| :--- | :---: | :--- |
| 1. 产品美感与交互判断 | 4/5 | 三步主流程、证据区与结论区分离；空态、运行态、模型失败、断流与重试均有明确实现；原始证据和模型输出做 HTML 转义。扣分：只有 5/12 项执行的外部目标仍获绿色满分 `SHIP_READY`；静态 NUL 也显示 `CLEAN_STATIC`，结论层级与覆盖范围不匹配。 |
| 2. 工程实现与调试 | 3/5 | 两个真实子进程靶场的 v1→v2、Delta、真实 `gpt-6-luna`、导出和静态预检实跑成功；原始 `verify.sh` 退出 0；调试文档记录了截断 JSON、413/RST、UTF-8 头编码等真实修复路径。扣分：新增 19 项仅 10 项通过；畸形响应终止整轮；合法 chunked 响应误判；异常统一吞为通用 400 掩盖根因。 |
| 3. 技术设计与架构 | 3/5 | 控制面、网络守卫、目标生命周期、探针、评分、模型与报告分层清晰；DNS 全地址回环检查与固定 IP 连接有实际实现；外部服务不归托管进程回收器所有。扣分：并发计数器的准入与执行不在同一原子生命周期；SSE 取消路径留下槽位；外部响应类型缺少边界契约。 |
| 4. AI 辅助开发与效率 | 4/5 | Vanilla JS、stdlib 靶场与小依赖栈，避免不必要框架；一次真实模型调用返回两透镜与 Fix Pack，确定性结果不会被模型覆盖；有脱敏、输入围栏与 JSON Schema。扣分：文档只记录默认方案获批，没有具体 Gate 2 人类批评及调整记录；模型参数文档仍写 1600，实际为 3200。 |
| 5. 时间规划、优先级与范围控制 | 4/5 | 设计文档列出 P0/P1、Non-Goals 和 40 分钟计划；内置目标、外部回环、静态预检均有真实入口和后端，并非空标签；主要闭环完成。扣分：外部 HTTP 兼容性与未完成导出边界未收口；计划和自测对资源生命周期过于乐观。 |
| 6. 边界、安全、隐私与产品诚实性 | 2/5 | chunked >256KB 请求返回 413；畸形 Origin、伪造 Host、低端口、重定向、报告 ID 注入检查通过；外部服务扫描后仍可访问，受控目标无残留进程。扣分：三路 SSE 绕过两路上限；断流泄漏活动槽位；未测多数仍满分；不可信响应结构可击穿整轮。 |

均分由 Python 计算：`(4 + 3 + 3 + 4 + 4 + 2) / 6 = 3.33`。

## 实际验证与退出码

第一次执行 `bash /home/ubuntu/shipgate-mcp/verify.sh` 时，新测试文件尚未创建，**退出码 0**。实际输出包含：ToolBox v1 `BLOCKED 1.4/5，FAIL=9，leaks=0`；真实模型评审 `10686ms，findings=6`；ToolBox v2 `1.4→5.0，flipped=9`；AgentGate `1.33→5.0，flipped=8`；原有 9 项输入/SSRF/Origin/Host 检查、断流进程回收和静态零执行检查均通过。

新增测试后再次执行 `verify.sh`，原有 T1–T5 仍全部通过，但集成对抗套件退出 **1**。该次使用中间版 18 项测试，结果为 `10 PASS / 8 FAIL`；它额外发现原有断流测试之后 `active_runs=1`，说明“零进程残留”没有覆盖“零槽位泄漏”。随后在独立端口 18081 复现：初始 `active_runs=0`；响应头后断流，在累计 1.5、4.5、9.5 秒时均为 1，运行最终 `completed`、`teardown_leaks=0`。该独立实例已停止。

最终脚本及命令：

```bash
python3 /home/ubuntu/shipgate-mcp/tests/adversarial_probe.py http://127.0.0.1:8080 8080
```

**最终 live 实跑：`RESULT: 10 PASS / 9 FAIL / 19 checks`，退出码 1。** 所有失败断言完整保留，未为了获得绿灯降低期望。9 条失败包括槽位泄漏造成的最终健康检查失败，不等于 9 个独立运行时缺陷。

| 新套件检查 | 实测结果 |
| :--- | :--- |
| 两种内置目标 v1→v2、Delta、真实模型、Markdown、UTF-8 静态闭环 | PASS |
| 无 Content-Length 的 chunked 请求，270012 字节 | PASS：413 |
| `Origin: http://[localhost` | PASS：403 |
| Host 含 credentials、空白、伪后缀、域名后缀陷阱 | PASS：403 |
| 静态空串、空白、32769 字符、整数、null、数组、对象 | PASS：7 种均 400 |
| 静态 NUL 源码 | FAIL：期望拒绝，实际 200 / CLEAN_STATIC |
| 未完成及未知 run 的 review | PASS：409 / 404 |
| queued run 导出报告 | FAIL：期望 409，实际通用 400 |
| 报告引用不存在的 compare_to | FAIL：期望 400，实际 200 并静默丢弃 Delta |
| run_id 的 XSS / CRLF 编码注入 | PASS：404 |
| 端口 0/80，十进制/十六进制/IPv4-mapped 回环地址 | PASS：均不能绕过低端口限制 |
| 真实临时 HTTP JSON-RPC 端点扫描及外部服务存活 | PASS：12 条记录，服务仍能返回健康状态 |
| 上述外部目标 7 项未测时的门禁结论 | FAIL：仅 5/12 执行却 SHIP_READY 5.0/5 |
| 302 到元数据地址或本地观察端点 | PASS：明确阻断；本地重定向接收端收到 0 请求 |
| 合法 HTTP/1.1 chunked JSON-RPC 响应 | FAIL：init/list 均 200，却 P01 FAIL |
| `tools/list` 返回 `result: []` | FAIL：整轮 error，`'list' object has no attribute 'get'` |
| 先建 3 个 queued run，再并发打开 SSE | FAIL：观测到 active_runs=3；新建请求 429，正常结束后恢复 201 |
| 响应头后立刻断开 SSE，等待 5 秒 | FAIL：active_runs=1，run=completed，process_leaks=0 |
| 最终健康及槽位清零 | FAIL：服务可响应，但 active_runs=1 |

原始执行日志位于 `/tmp/shipgate_verify_audit.log`、`/tmp/shipgate_verify_integrated_audit.log`、`/tmp/shipgate_adversarial_final.log`。JS `node --check` 与新增测试 `py_compile` 均通过。

## 按优先级排序的缺陷

### D01 — P0 (Must Fix)：SSE 执行绕过并发上限

**证据：** 在没有活动任务时创建三个 queued run，然后同时读取三条 SSE；`/healthz` 观测 `active_runs=3`，配置却为 `MAX_CONCURRENT_RUNS=2`。此时新 POST 会正确返回 429，说明问题出在排队后启动而非配置未生效。

**定位：** `shipgate/app.py` 的 `create_run` 只在创建时检查 `_ACTIVE_RUNS`，没有预留槽位；`stream_run.event_generator` 启动时直接增加计数，不复核上限。

**修复验收：** 将准入与实际执行统一为原子资源租约；第三条 SSE 不得启动目标，且不能让请求排队无限占资源。保留正常结束后的 429→201 恢复测试。

### D02 — P0 (Must Fix)：SSE 取消后永久占用活动槽位

**证据：** 仅收到响应头便关闭连接，目标最终运行完成、无进程残留，但 5 秒后 `active_runs=1`；独立实例等待 9.5 秒仍未恢复。多次触发可耗尽两路配额。

**定位：** SSE 生成器的 `finally` 中含多次可取消的 await，计数释放放在其后；当前取消清理没有独立于请求取消作用域的可靠资源释放保证。

**修复验收：** 每个租约只释放一次；在任何取消时点、包括目标尚未 ready 时，活动计数最终回到基线。进程与槽位必须分别断言。

### D03 — P0 (Must Fix)：覆盖率不足仍给出满分发布结论

**证据：** 外部端点合法声明零工具，5 项 PASS、7 项 UNTESTED；输入沙箱与鉴权来源两维为 null，但整体仍 `SHIP_READY 5.0/5`。

**定位：** `shipgate/probes.py:compute_scores` 排除 UNTESTED 后只判断失败数，未设覆盖率或必要能力条件。

**修复验收：** 区分“不适用”与“不可验证”；按明确的目标能力 profile 决定必要探针。未知外部目标缺失关键证据时应为部分验证或 INCONCLUSIVE，不显示无条件满分发布。无需强迫无文件工具的目标执行文件探针。

### D04 — P1 (High-Value Fix in 10-15m)：合法 chunked 外部响应被误判

**证据：** 真实临时服务器发回正确分块的 initialize 与 tools/list JSON，二者 HTTP 200，P01 仍 FAIL。

**定位：** `shipgate/net_guard.py:raw_http_request` 拆完头后直接对 body 解 UTF-8，没有解码 Transfer-Encoding，JSON 解析读到了 chunk size。

**修复验收：** 在上限和超时约束下支持规范 chunked body；畸形 chunk 应提供结构化证据，而非假定目标 MCP 握手错误。MCP 专用 SSE transport 可另行列为不支持，不能与 HTTP 分块混为一谈。

### D05 — P1 (High-Value Fix in 10-15m)：畸形工具列表击穿整轮探针

**证据：** `tools/list` 回应 `{"result": []}` 导致整轮 `status=error`，错误为 `'list' object has no attribute 'get'`，后续 12 项证据链无法完成。

**定位：** `shipgate/probes.py:run_all_probes` 只验证外层有 result，随后直接对 result 调用 `.get("tools")`。

**修复验收：** 验证 result/tools 的结构，将错误归属于 P01 FAIL，继续执行独立探针；仍不可执行的条目标为 UNTESTED，并保留已有证据。

### D06 — P1 (High-Value Fix in 10-15m)：不存在的 Delta 基线被静默忽略

**证据：** 已完成 run 的 `/report.md?compare_to=run_does_not_exist` 返回 200，但没有 Delta；与创建 run 时未知 compare_to 返回 400 的契约不一致。

**定位：** `shipgate/app.py:export_report` 对 `_RUNS.get(before_id)` 的空值直接按无对比报告处理。

**修复验收：** 显式传入且不存在的基线返回明确 400；基线被 40 条内存窗口淘汰时给出可操作提示，禁止静默降低报告范围。

### D07 — P2 (Defer to Known Limitations)：未完成报告触发内部异常再被吞成 400

**证据：** queued run 导出得到通用 `Malformed request or unhandled processing error.`；review 同状态会正确返回 409。

**定位：** `report.py` 中 `scores = run.get("scores", {})` 对显式 None 不生效，随后 `.get` 抛错。

**建议：** 导出前复用完成态校验，返回 409；后端记录根因。当前 UI 正常流程禁用导出按钮，降低了用户触发概率，但直接 API 仍有缺陷。

### D08 — P2 (Defer to Known Limitations)：无效源码静态“干净”结论

**证据：** `code: "\u0000"` 返回 200、`ast_parsed_python=false`、`verdict=CLEAN_STATIC`。

**定位：** `static_scanner.py` 把 AST SyntaxError 当成非 Python 片段继续，只要正则没有命中便给绿色结论。

**建议：** NUL 直接拒绝；为不支持或解析失败的源码增加 PARSE_ERROR/UNKNOWN 分类。由于产品同时支持 JS 文本预检，不应把所有非 Python 内容都改成 400。现有失败断言只要求 NUL 被拒绝。

### D09 — P2 (Defer to Known Limitations)：隔离与模型架构文档需收窄

**证据：** 实现的隔离是临时目录、回环监听与独立进程组；`subprocess.Popen` 未配置环境白名单或 OS 文件/网络沙箱。设计文档与 reviewer 模块说明还写 `max_completion_tokens=1600`，实际调用为 3200。文案“双专家透镜并行分析”实际是一条模型请求返回两个部分。

**建议：** 对当前受控内置靶场明确写“测试工作目录及生命周期隔离”，不要扩展成任意不可信代码的运行隔离承诺；同步模型参数与单调用双视角描述。保留不执行用户代码、不接收任意 stdio 命令的范围限制。

## 五个面试追问

1. 当前 queued run 不预占槽位、SSE 才启动，而取消可能发生在目标 ready 前。请设计一个拥有唯一释放责任的生命周期：谁持有租约、什么时候提交、取消如何保护清理、怎样测试重复释放和漏释放？
2. “不适用”“没有权限验证”“工具发现失败”目前都可能进入 UNTESTED。你会如何定义 target capability profile 与最低证据门槛，避免零工具服务获得满分，同时不误伤真正没有文件或鉴权能力的服务？
3. 为什么选择自行实现 HTTP 客户端？在保留畸形请求探测能力的前提下，你会如何处理 chunked framing、响应长度、截断、持久连接与 MCP SSE transport 的不同契约，哪些交给成熟库？
4. 当前 review 只有完成后缓存，没有 in-flight 合并；两个客户端同时触发可各自付费调用模型。你会怎样限制模型并发、合并相同请求、处理超时重试，并确保确定性结果不被晚到的旧 run 模型响应污染？
5. 内置子进程继承父进程环境，目录和进程组不是 OS 沙箱；控制面又绑定 `0.0.0.0` 且无应用身份认证。若下一版接收团队自有目标，你会如何界定可信部署面、隔离凭据、收紧预览 Host 白名单，并明确保留哪些 Non-Goals？

## 交接状态

本次没有修改或重启用户的 8080 服务，也未终止外部用户服务。所有测试自建 HTTP fixtures 与 18081 诊断实例已停止；最终进程检查没有发现 `targets/toolbox_mcp.py` 或 `targets/agentgate_mcp.py` 残留。**8080 控制面仍有实测遗留 `active_runs=1`**；这是 D02 的运行状态，修复者复测前应重启该控制面以清空内存计数。新测试会复现并保留这一红灯，直到资源释放逻辑修复。


## Delta Re-Verify（增量复核与 Before → After 六维复评）

复核时间：2026-12-28；初评提交 `5bee102` → 修复提交 `4b12f21`。本节只追加，不替换上方 3.33/5.00 初评。实测使用真实子进程、临时 HTTP 服务与真实模型调用，无 mock；未重启 8080 控制面，未编辑产品或测试代码。

**更新 Verdict：CONDITIONAL PASS（受控演示范围通过）；Overall：4.00/5.00。** 原 P0/P1 的具体失败场景已全部转绿。D03 的覆盖率发布拦截有效，但能力 profile 仍为启发式，因此标记 PARTIAL。此次不扩展为任意不可信代码或公网多租户服务的发布认证。

### 测试完整性与修复核验

执行 `git diff 5bee102..4b12f21 -- tests/adversarial_probe.py`：退出码 0，标准输出为空（0 字节）。原 19 条检查没有修改或削弱。`git show --stat 4b12f21` 显示 16 文件、226 行新增、114 行删除；包含产品实现、静态文案、设计/调试文档及已跟踪的 pyc，无测试文件。已逐项阅读 `git show 4b12f21 -- shipgate/ static/ docs/DESIGN_AND_DECISIONS.md`。

| 缺陷 | 状态 | 差异与实测证据 |
| :--- | :--- | :--- |
| D01 并发上限 | RESOLVED | 执行前统一获取 `_EXEC_SEM`，活动 ID 集合计数；两次套件均观测 max active=2，饱和返回 429，恢复后 201。排队资源预算列入限制。 |
| D02 SSE 取消泄漏 | RESOLVED | 独立 supervised worker 持有租约，finally 单次释放；响应头后即断开测试通过，两套件最终 active_runs=0，托管目标无进程残留。 |
| D03 未测多数仍发布 | PARTIAL | `compute_scores(mode=...)` 增加 PARTIAL_PASS 与覆盖率；外部 5 PASS/7 UNTESTED 得到 PARTIAL_PASS、coverage_ratio=0.42，阻止 SHIP_READY。仍未区分不适用与不可验证，也没有显式能力 profile；数值 overall 仍是 5.0。 |
| D04 chunked 响应 | RESOLVED | 新增有长度限制的分块解码与错误证据；真实合法 chunked MCP 响应检查通过。该结论限定原缺陷场景，未穷尽 trailers/持久连接组合。 |
| D05 畸形 result | RESOLVED | init/list 的 result 验证为 dict，tools 验证为 list；原 `result: []` 场景隔离为单探针失败，整轮继续，检查通过。 |
| D06 无效 Delta 基线 | RESOLVED | 显式 compare_to 不存在时返回 400 并说明 unknown/evicted；两套件均通过。 |
| D07 未完成导出 | RESOLVED | 导出前检查 completed/scores，返回明确 409；report 对 None 分数兜底，两套件 queued 导出检查通过。 |
| D08 NUL 静态假绿 | RESOLVED | 扫描前拒绝 NUL；原断言现通过。该状态只覆盖原 NUL 验收，不声称所有不可解析代码已有 UNKNOWN 分类。 |
| D09 隔离/模型文案 | RESOLVED | 文档明确临时目录、回环、进程组并非 OS/container sandbox；3200 token 参数与单次结构化双透镜说明已同步，UI 不再称并行双调用。 |

### 实际命令输出与退出码

命令在 `/home/ubuntu/shipgate-mcp` 执行，以下原样保留标准输出与标准错误的合并内容。

`bash verify.sh`，退出码 **0**：

```text
=== [ShipGate MCP] Reproducible Verification Suite (port=18080) ===
[PASS] T1a ToolBox v1 BLOCKED (1.4/5.0, FAIL=9, leaks=0)
[PASS] T1b gpt-6-luna Dual-Lens Review (9547ms, findings=6)
[PASS] T1c ToolBox v2 Delta Re-Verify (1.4 -> 5.0, flipped=9)
[PASS] T1d Markdown audit report export (2380 bytes)
[PASS] T2 AgentGate v1->v2 (1.33 -> 5.0, flipped=8)
[PASS] T3 Control-plane I1/I2/I3 malformed/SSRF/Origin/Host/413 guards (9/9)
[PASS] T4 Abrupt SSE disconnect triggers guaranteed PGID cleanup (0 leaked target processes)
[PASS] T5 Static pre-check zero-execution verified (verdict=BLOCKED, P0=3, RCE canary absent)
--- Running Integrated Adversarial Probe Suite ---
[PASS] P0 complete live journeys: both built-ins v1→v2 + Delta + real gpt-6-luna + Markdown + UTF-8 static
[PASS] Chunked request cannot bypass 256KB limit: chunked body 270012 bytes rejected with 413
[PASS] Malformed bracket Origin returns structured 403
[PASS] Host credentials whitespace and suffix tricks: credentials / suffix trick / whitespace rejected
[PASS] Static empty oversized non-string inputs: 7 invalid code values rejected
[PASS] Static NUL syntax must not return clean green: NUL syntax rejected rather than CLEAN_STATIC
[PASS] Review unknown and queued state guards
[PASS] Report queued state returns explicit 409
[PASS] Report unknown compare_to returns explicit 400
[PASS] Report run_id XSS CRLF injection rejected
[PASS] Alternate IP spellings obey port restrictions: decimal/hex/mapped loopback cannot bypass privileged-port ban
[PASS] External real MCP scan preserves user service: real owned fixture alive after scan; {'overall': 5.0, 'gate_verdict': 'PARTIAL_PASS', 'pass_count': 5, 'fail_count': 0, 'timeout_count': 0, 'untested_count': 7, 'executed_count': 5, 'total_count': 12, 'coverage_ratio': 0.42, 'dimensions': [{'key': 'D1_protocol', 'label': '协议契约', 'score': 5.0, 'passed': 2, 'executed': 2, 'total': 2}, {'key': 'D2_parsing', 'label': '安全解析', 'score': 5.0, 'passed': 1, 'executed': 1, 'total': 2}, {'key': 'D3_fs_input', 'label': '输入与沙箱', 'score': None, 'passed': 0, 'executed': 0, 'total': 3}, {'key': 'D4_auth_origin', 'label': '鉴权与来源', 'score': None, 'passed': 0, 'executed': 0, 'total': 1}, {'key': 'D5_resilience', 'label': '并发与大包', 'score': 5.0, 'passed': 1, 'executed': 1, 'total': 2}, {'key': 'D6_hygiene', 'label': '进程与诚实', 'score': 5.0, 'passed': 1, 'executed': 1, 'total': 2}]}
[PASS] Untested majority must not certify SHIP_READY
[PASS] External redirects never followed: 302 metadata/local destinations blocked; local redirect sink received zero requests
[PASS] Valid chunked external MCP response supported
[PASS] Malformed external tools/list result isolated per probe
[PASS] Queued SSE concurrency cap 429 and slot recovery: max active=2; saturated=429; recovered=201
[PASS] Early SSE disconnect releases active slot: early header-only SSE disconnect released slot
[PASS] Final control-plane health and zero active slots: {'status': 'ok', 'service': 'shipgate-mcp', 'active_runs': 0, 'stored_runs': 20}
RESULT: 19 PASS / 0 FAIL / 19 checks
=== ALL VERIFICATION GATES PASSED (0 LEAKS) ===
```

`python3 tests/adversarial_probe.py http://127.0.0.1:8080 8080`，退出码 **0**：

```text
[PASS] P0 complete live journeys: both built-ins v1→v2 + Delta + real gpt-6-luna + Markdown + UTF-8 static
[PASS] Chunked request cannot bypass 256KB limit: chunked body 270012 bytes rejected with 413
[PASS] Malformed bracket Origin returns structured 403
[PASS] Host credentials whitespace and suffix tricks: credentials / suffix trick / whitespace rejected
[PASS] Static empty oversized non-string inputs: 7 invalid code values rejected
[PASS] Static NUL syntax must not return clean green: NUL syntax rejected rather than CLEAN_STATIC
[PASS] Review unknown and queued state guards
[PASS] Report queued state returns explicit 409
[PASS] Report unknown compare_to returns explicit 400
[PASS] Report run_id XSS CRLF injection rejected
[PASS] Alternate IP spellings obey port restrictions: decimal/hex/mapped loopback cannot bypass privileged-port ban
[PASS] External real MCP scan preserves user service: real owned fixture alive after scan; {'overall': 5.0, 'gate_verdict': 'PARTIAL_PASS', 'pass_count': 5, 'fail_count': 0, 'timeout_count': 0, 'untested_count': 7, 'executed_count': 5, 'total_count': 12, 'coverage_ratio': 0.42, 'dimensions': [{'key': 'D1_protocol', 'label': '协议契约', 'score': 5.0, 'passed': 2, 'executed': 2, 'total': 2}, {'key': 'D2_parsing', 'label': '安全解析', 'score': 5.0, 'passed': 1, 'executed': 1, 'total': 2}, {'key': 'D3_fs_input', 'label': '输入与沙箱', 'score': None, 'passed': 0, 'executed': 0, 'total': 3}, {'key': 'D4_auth_origin', 'label': '鉴权与来源', 'score': None, 'passed': 0, 'executed': 0, 'total': 1}, {'key': 'D5_resilience', 'label': '并发与大包', 'score': 5.0, 'passed': 1, 'executed': 1, 'total': 2}, {'key': 'D6_hygiene', 'label': '进程与诚实', 'score': 5.0, 'passed': 1, 'executed': 1, 'total': 2}]}
[PASS] Untested majority must not certify SHIP_READY
[PASS] External redirects never followed: 302 metadata/local destinations blocked; local redirect sink received zero requests
[PASS] Valid chunked external MCP response supported
[PASS] Malformed external tools/list result isolated per probe
[PASS] Queued SSE concurrency cap 429 and slot recovery: max active=2; saturated=429; recovered=201
[PASS] Early SSE disconnect releases active slot: early header-only SSE disconnect released slot
[PASS] Final control-plane health and zero active slots: {'status': 'ok', 'service': 'shipgate-mcp', 'active_runs': 0, 'stored_runs': 30}
RESULT: 19 PASS / 0 FAIL / 19 checks
```

随后 `curl -sS http://127.0.0.1:8080/healthz`，退出码 **0**，输出：

```json
{"status":"ok","service":"shipgate-mcp","active_runs":0,"stored_runs":30}
```

### Before → After 六维复评分数表

| 维度 | Before | After | 复评理由 |
| :--- | :---: | :---: | :--- |
| 产品美感与交互判断 | 4 | 4 | 部分通过有独立样式，NUL 假绿消除；本轮没有浏览器视觉或移动端验收，不加视觉分。 |
| 工程实现与调试 | 3 | 4 | 原 19 项全部恢复，两套件均退出 0；仍使用手写 HTTP framing，且提交包含 pyc，保留维护性扣分。 |
| 技术设计与架构 | 3 | 4 | 统一执行信号量与独立租约所有者修复生命周期；排队预算、能力 profile 仍可改进。 |
| AI 辅助开发与效率 | 4 | 4 | 真实模型成功，文案参数同步；未增加 Gate 2 人类批评记录，in-flight 调用未合并。 |
| 时间规划、优先级与范围控制 | 4 | 4 | 单轮聚焦修复并保留测试强度，未扩展范围；边界能力仍明确留作后续。 |
| 边界、安全、隐私与产品诚实性 | 2 | 4 | 并发、断流、恶意 schema 和覆盖率门禁实测恢复；OS 隔离与公网身份边界仍非当前能力。 |
| **Overall** | **3.33** | **4.00** | 六维等权平均；初评历史保留。 |

计算命令：`python3 -c "s=[4,4,4,4,4,4]; print(f'{sum(s)/len(s):.2f}')"`；结果 `4.00`。本次实际以 Python 执行同一列表及平均表达式。

### Known Limitations

- 内置目标依靠进程组与临时工作目录做生命周期隔离，没有 OS/container 文件系统或网络沙箱；子进程继承环境风险仍在。仅用于受控靶场，不接受任意用户代码或 stdio 命令。
- LLM review 只有完成后缓存，未实现 in-flight 请求合并；并发点击可能产生重复付费调用。
- PARTIAL_PASS 已阻止原来的误发布，但缺少能力 profile；5/12 执行仍显示数值 5.0，必须与覆盖率和 verdict 一起解释。
- 信号量约束实际执行，不构成完整的排队公平性、等待期限或资源预算机制。本轮未做长时压力与全取消时序验证。
- chunked 解码覆盖了原合法响应场景；trailer 验证、严格 framing 与持久连接组合没有专门新增测试。静态扫描拒绝 NUL，但尚未为所有语法失败建立 UNKNOWN 分类。
- 控制面仍需要可信部署环境；没有新增应用身份认证。本轮不做浏览器渲染验收，也不把 19 条探针通过当作完整安全认证。

## SOP Retro
- **有效做法（Worked）**：建审分离的独立对抗探针（`tests/adversarial_probe.py`）叠加建修一体的单轮原 Builder 红转绿，在 10 分钟内精准揪出并闭环了 SSE 取消泄漏、排队并发绕过、低覆盖假绿与 chunked 解码等 9 项真实边界缺陷，再由 `lite` 增量复核零削弱验真。
- **痛点暴露（Hurt）**：控制面自测早期只断言“零 OS 进程残留”，漏检了内存活动槽位（`active_runs`）在 SSE 提前断连时的永久泄漏，以及外部目标低覆盖率仍拿 `SHIP_READY` 的语义盲区。
- **下轮固化规则（Next-Sprint Rule）**：将“单所有者异步租约（与 SSE 取消域解耦）+ `active_runs==0` 断言 + 覆盖率门禁（`PARTIAL_PASS`）+ 外部远端 Schema 逐条隔离”升级写入可复用技能 `adversarial-delivery-sop` 的左移不变量清单。
