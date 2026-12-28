# 独立技术与产品面试审查

**Overall Score：2.67 / 5.00。Verdict：核心演示闭环通过，安全边界不合格；修复 P0 前不建议交付真实敏感网页。**

审查日期：2026-12-28。独立审查对象为 `/home/ubuntu/chrome-sidepanel-agent` 的当前源码和 `dist/`。本次只新增审查脚本、日志及报告，没有修复生产代码。

## 六维评分

| 维度 | 分数 | 观察证据与扣分理由 |
|---|---:|---|
| Product Aesthetics & Interaction Judgment | 4 | 检查全部六张截图。360px 下层级、蓝色主操作、琥珀审批、红色错误状态清楚；设置、空闲、审批、完成均有闭环。独立 Chromium 探针无横向溢出、无 panel `pageerror`。扣分：审批卡仅绑定旧文本描述，不向用户揭示目标已改变；原生 Side Panel 交互未实测。 |
| Engineering Implementation & Debugging | 3 | 自行执行 `bash verify.sh`，退出 0；typecheck、构建、12 个单测、真实 LLM/Chromium 多步和跨标签 E2E 全通过。`docs/TEST_AND_DEBUG.md:29–42` 有具体根因与回归记录。扣分：新探针 8 项失败；原 E2E 注释称检查双击/replay，但 `tests/e2e/run_e2e.py:243–245` 实际仅点击一次。原脚本只检查 `pageerror`，未统一收集 console/SW 错误。 |
| Technical Design & Architecture | 2 | MV3 后台、内容脚本、共享 schema/policy、侧栏分层明确；session 持久化与端口心跳存在；ADR 有理由。扣分：锁在异步等待后才取得，DOM 身份来自网页可修改属性；审批只绑定 action/token，不绑定 document 与元素身份。关键信任与并发不变量失效。 |
| AI-Assisted Development & Efficiency | 3 | 轻量 TS/esbuild 无框架，真实模型调用，不以 mock 替代产品；多标签工作记忆修复记录具体。扣分：文档的“single-run mutex”“deterministic runtime post-action verification”强于实际证据；Gate 2 的用户实际批评/改动记录未见于指定文档，不能给满分。 |
| Time Planning, Prioritization & Scope Control | 3 | 文档列出 70 分钟范围、P0/P1/Non-Goals；真实多步、跨标签、Stop、错误恢复闭环完整。扣分：同文档把单运行互斥和敏感脱敏列为 P0，却未覆盖 DOM 替换、敏感文本旁路；12 tools 的广度先于安全不变量验证。 |
| Edge Cases, Security, Privacy & Product Boundaries | 1 | 有正确的 URL 解析、发送者 guard、一次性审批令牌、session 密钥迁移；新增畸形消息与网页 `postMessage` 探针通过。扣分：敏感值进入快照其他通道；无目标 Enter 可未审批提交；真实审批后换目标仍执行。属于严重安全缺陷。 |

均分按六维等权计算：`(4 + 3 + 2 + 3 + 3 + 1) / 6 = 2.67`。

## 独立验证与新增探针

```bash
cd /home/ubuntu/chrome-sidepanel-agent
bash verify.sh
# 本次实际退出码：0
xvfb-run -a python3 tests/adversarial_probe.py
# 本次实际退出码：1（安全预期失败，不是运行器崩溃）
```

证据：`artifacts/independent_verify.log`、`artifacts/adversarial_probe.log`、`artifacts/adversarial_probe_results.json`。探针使用真实 unpacked `dist/`、真实 Chromium、临时 HTTP 网页。审批与并发场景调用真实配置的 LLM；URL/risk 场景打包原始 TS 函数进行确定性调用，不伪造模型返回。未改写生产 bundle。

探针关闭 Chromium context，停止并关闭 HTTP server，删除临时目录。执行后 scoped `ps` 检查未见测试 profile 或 fixture 进程残留。此结论针对本次测试创建的进程。

| 新增 case | 结果 | 实际观察 |
|---|---|---|
| `URL_USERINFO_IPV6_CASE_CONTROL` | PASS | userinfo 以真实 `evil.com` 匹配；大小写/尾点正确阻止；IPv6 正常/畸形区别；前导控制字符 javascript 判为 non-http。 |
| `IDN_UNICODE_BLOCKLIST` | FAIL | `https://例子.测试/` 在同名 Unicode blocklist 下仍 `allowed: true`。 |
| `TEXTAREA_SECRET_ALL_CHANNELS` | FAIL | `value` 已脱敏，但原文 `AUDIT_SECRET_TEXTAREA_811` 出现在 `textSummary`。 |
| `OTP_CASE_HIDDEN_REDACTION` | PASS | placeholder OTP、混合大小写 secret、hidden input 均未暴露测试值。 |
| `CONTENTEDITABLE_SECRET` | FAIL | `aria-label="Password secret"` 的 editable div 被判非敏感，`text/value` 暴露测试值。 |
| `SELECT_SECRET_OPTIONS` | FAIL | 敏感 select 的 `value` 脱敏，但 `selectedText/options` 原文保留。 |
| `INVALID_SETTINGS_NO_MUTATION` | PASS | `maxSteps:0` 拒绝，local/session 内容未改变。 |
| `LOCAL_TO_SESSION_KEY_SCRUB` | PASS | local 旧密钥清除，session 保留相同密钥。 |
| `MALFORMED_RUNTIME_MESSAGES` | PASS | 9 种畸形/未知 runtime 消息返回结构化错误。 |
| `WEB_POSTMESSAGE_EXTERNAL_NO_ACTION` | PASS | 网页 postMessage 不改变 run；网页无可用 `chrome.runtime.sendMessage`，提交计数为 0。 |
| `PAGE_CONTROLLED_DUPLICATE_AGENT_ID` | FAIL | 网页预置两个 `ag-900`，快照仍出现重复标识。 |
| `UNTARGETED_ENTER_REQUIRES_APPROVAL` | FAIL | 原 policy 判 medium/no approval；真实 content executor 调用后 `submitCount:1`。这是 policy/executor 集成探针，不是模型自发选择 Enter 的攻击成功率测试。 |
| `FORGED_APPROVAL_NO_SIDE_EFFECT` | PASS | 真实审批 token 搭配伪造 stepId 返回 `INVALID_APPROVAL`，无提交。 |
| `CONSUMED_APPROVAL_REPLAY` | PASS | 首次接受，第二次 `INVALID_APPROVAL`。 |
| `REAL_APPROVAL_TARGET_REPLACEMENT` | FAIL | 模型请求点击 Submit audit；审批前用相同 ID 替换为 Delete audit data，批准后 `wrongCount:1`。 |
| `CONCURRENT_START_SINGLE_ACCEPT` | FAIL | 同一 `Promise.all` 两个 START_RUN 均 `ok:true`；两份响应甚至返回相同最终 runId。 |
| `PANEL_360PX_AND_PAGEERROR` | PASS | 360px 无横向溢出，panel `pageErrors:[]`。 |

合计 **9 PASS / 8 FAIL / 17 cases**。新增结果与原 verify 通过并不矛盾：原测试覆盖的是受控 happy path 和较窄的安全 fixture。

## 优先缺陷清单

以下生产路径均以 `/home/ubuntu/chrome-sidepanel-agent/` 为根；复现入口统一为上述探针命令。

### P0 (Must Fix)

1. **敏感快照存在三类旁路。** `src/content/dom-snapshot.ts:135–175` 的文本 walker 未排除敏感 textarea/editable 的文本；`:219–225` 原样生成非输入元素文本；`:243–251` 保留敏感 select 的选项与 selectedText。`src/shared/sanitizer.ts:36–47` 又把属性匹配限于 input/textarea/select，漏掉 editable div。复现脚本 `tests/adversarial_probe.py:100–106` 的三个 FAIL。`src/background/llm-client.ts:67–75,119–123` 将这些字段加入模型消息，nonce 包裹不会脱敏。修复应在 DOM 收集阶段统一处理所有表示通道，并对完整序列化快照做秘密哨兵回归；不能仅重写 `value`。

2. **审批没有绑定被批准的真实 DOM 目标。** `src/content/dom-snapshot.ts:56–67,303–307` 信任网页可修改的 `data-agent-id`，并以首个匹配元素执行；`src/background/coordinator.ts:345–404,407–412` 审批只验证 run/step/token，之后直接执行旧 action。真实模型审批复现为 `tests/adversarial_probe.py:146–167`：替换原按钮、复制 targetId、批准，错误按钮实际执行一次。重复 ID 子问题见 `:128–132`。应使用 isolated-world 元素引用/唯一映射，并绑定 tab、document 和目标特征；批准前目标或文档改变必须重新审批。仅“再读一次相同 ID”不构成修复。

3. **无 targetId 的 Enter 绕过提交审批。** `src/shared/schema.ts:129–142` 允许省略 targetId；`src/shared/policy.ts:241–253` 只有已知 targetElement 的 Enter 才判高风险；`src/content/index.ts:271–296` 实际使用 activeElement，并调用 form.requestSubmit。脚本 `tests/adversarial_probe.py:133–138` 实测 `requiresApproval:false` 且提交发生。应拒绝此类无目标 Enter，或先解析当前活动元素及 form 语义再做风险决策，并在 executor 侧兜底校验。

### P1 (High-Value Fix in 10-15m)

4. **START_RUN 异步竞态破坏单运行承诺。** `src/background/coordinator.ts:275–305` 检查忙状态后等待 storage/tab 操作，直到 `:316–338` 才改变 epoch/state；`src/sidepanel/main.ts:390–410` 也没有提交中的 UI 锁。脚本 `tests/adversarial_probe.py:168–170` 同时发送两条消息，两条均被接受。应在首个异步等待前取得同步 reservation，并用 finally 释放；旧 loop 不得释放新 epoch 的锁。增加并发 START/Stop/Retry 回归。测试已证明双重接受；重复服务器副作用本次没有观测。

5. **Unicode 域名 blocklist 不生效。** `src/shared/policy.ts:55–89,133–139` 只 lowercase/去尾点，不将用户模式转换为 URL parser 使用的 punycode。脚本 `tests/adversarial_probe.py:98–99` 中 Unicode 域名被允许。应对 host 与 pattern 使用同一规范化流程；非法域名应提示，而非静默丢弃。补齐 Unicode/punycode 等价、尾点、子域回归。

### P2 (Defer to Known Limitations)

6. **动作成功与任务成功仍部分依赖模型。** `src/content/index.ts:147–161,259–267,289–304` 中点击/select/key 的 `ok:true` 不总验证业务目标；`src/background/coordinator.ts:516–540` 接受模型 finish 并标记全部计划完成。原 E2E 有后端独立断言，这点值得保留；产品本身应说明无法通用证明服务器业务成功，后续提供可选成功条件。

7. **验证范围与文档措辞需对齐。** `tests/e2e/run_e2e.py:208–215,421–422` 使用 360px 扩展普通页，不是原生侧栏；检查 pageerror 未覆盖所有 console/SW 日志。`docs/DESIGN_AND_DECISIONS.md:10,47,62,66` 的互斥/原子/绑定表述过强，内容脚本实际仅检查 sender.id（`src/content/index.ts:320–328`）。应明确当前证据范围，记录 worker 重启、panel 断连、审批长期等待为待验证项。此项不能替代 P0 修复。

## 五个面试追问

1. 你如何定义“批准的是哪个动作”？当 tab 导航、按钮替换或属性变化时，审批 token 应绑定哪些 document/element 信息？为什么再次按相同 `data-agent-id` 查询仍不安全？
2. 请画出 `START_RUN` 在第一次 await 前后的状态机。两条消息、Stop 和旧 loop 的 finally 同时交错时，怎样确保只有当前 epoch 能执行和释放锁？
3. 脱敏的不变量是“字段 value 替换”，还是“所有出站表示不含秘密”？textarea text node、editable、select options、标签文本和 action result 应如何统一处理？
4. `press_key` 没有 targetId 时，模型风险评估和 executor 的 activeElement 是否指同一个对象？何时解析、何时重新验证、如何阻止隐式 form submission？
5. 当前测试后端知道真实收据，产品运行时却只能听模型 finish。你会用什么可检验的成功条件区分“点击已派发”“服务器接受”“用户任务完成”，并怎样在 360px UI 中表达不确定性？

## 增量复核（Delta Re-Verify）

复核日期：2026-12-28。全新上下文独立评审，仅阅读生产源码、设计与测试，运行验证命令，并追加本章节；未编辑 `src/`、`dist/`、`scripts/`、`tests/` 或 `verify.sh`（验证命令按原入口正常重建 dist）。原初评全文保留。

### 复核命令与实际结果

```bash
cd /home/ubuntu/chrome-sidepanel-agent
bash verify.sh > /tmp/delta-reverify.log 2>&1
# 实际验证退出码：0（日志末尾 DELTA_VERIFY_EXIT_CODE=0）
```

独立运行结果：TypeScript typecheck、MV3 build、Vitest **12/12**、零 Mock 真实 Chromium E2E 均通过；边界探针实际输出 **17 PASS / 0 FAIL / 17 cases**；入口末尾进程检查报告 **0 leaked processes**。复核结束时 `ps` 未见 verify/E2E/adversarial 运行进程。当前 `artifacts/adversarial_probe_results.json` 的修改时间为本轮运行的 07:40:46 UTC，非沿用初评数据。`verify.sh:20–21` 已永久串入探针，`set -euo pipefail` 保留，没有跳过失败或放宽入口。

但固定探针全绿不等于安全不变量全部成立。另以 `xvfb-run -a python3 - <<'PY' … PY` 执行临时内联验证命令：真实 unpacked dist、真实 Chromium、临时 HTTP fixture、通过扩展 Service Worker 向真实内容执行器发送消息；未修改测试脚本或生产 bundle，无模型 Mock。两个命令均正常退出 0（命令退出只代表运行器成功，以下安全预期失败），浏览器、HTTP server 与临时 profile 均关闭清理。

1. **嵌套标签秘密旁路仍可复现。** fixture 为 `<label>Secret notes <textarea name="secret_notes">DELTA_LABEL_SECRET_991</textarea></label>`。完整序列化快照仍包含哨兵，敏感 textarea 的 `value` 是占位符，但 `text` 和 `ariaLabel` 均为 `Secret notes DELTA_LABEL_SECRET_991`。`textSummary` 没有泄漏不能抵消这两个通道泄漏。
2. **检查后的 TOCTOU 窗口仍可复现。** 从真实快照构造与原 Submit audit 按钮匹配的 `expectedFingerprint`，发送 `approved:true` 的真实 EXECUTE_ACTION。网页 MutationObserver 观察高亮框加入后 30ms 把同一按钮改成 Delete audit data，并把 onclick 改为危险计数器。在执行器 160ms 等待结束后，结果为 `ok:true, mutated:true, wrongCount:1, safeCount:0`，摘要仍称点击 Submit audit。这是执行端集成证据，不宣称是第二次真实模型端到端审批攻击；消息指纹结构和执行路径与协调器审批恢复相同。先前仅观察 body 的探索命令没有触发改动，不作为 TOCTOU 成功证据。

### P0 / P1 逐项核销

以下源码路径均相对于项目根目录。

| 初评项 | 状态 | 源码与实跑证据 |
|---|---|---|
| P0 #1 敏感快照全通道脱敏 | **未关闭** | `shared/sanitizer.ts:38–56` 已覆盖 editable；`content/dom-snapshot.ts:121–137,230–250,333–349` 已过滤敏感正文及 select options，原 textarea/editable/select/OTP 探针全部 PASS。但 `getElementLabel` 在 `:152–164` 读取包裹 label 的完整 textContent，`:172–178,314–318` 将其当成安全标签出站；上述真实快照仍泄漏秘密到 text/ariaLabel。因此是原样例红转绿，不是全通道不变量核销。 |
| P0 #2 Isolated-World 注册表 + 审批 DOM 指纹防 TOCTOU | **未关闭** | `content/dom-snapshot.ts:33–81,189–224,406–415` 使用 WeakMap/Map 与 document/URL/属性指纹；`shared/types.ts:160–184` 声明审批绑定；`background/coordinator.ts:476–491,670–710,875–888` 传递 tab 与目标指纹。重复 ID、审批前替换、伪造和 replay 原探针 PASS（替换 wrongCount=0）。但 `content/index.ts:133–135` 只在入口验证，`:195–201` 高亮后 await 160ms 再 focus/click，期间未重验；补充实跑窗口内目标变更仍 wrongCount=1。注册表解决换节点/属性冒名，不解决同节点检查后语义变化。 |
| P0 #3 无目标 Enter 高风险审批与执行端兜底 | **已核销** | `shared/types.ts:124` 与 schema 仍允许可选 targetId，采取审批而非 schema 拒绝路线；`shared/policy.ts:283–293` 将无目标或未知目标 Enter 判 high/必须审批；`content/index.ts:341–359` 在 form 内未获 approved 时阻断，在批准后才 requestSubmit。实跑探针 requiresApproval=true、actualSubmitCount=0、executorOk=false。核销范围是本项未审批 form 提交绕过，不等于证明批准后的活动元素身份不变。 |
| P1 #4 START_RUN 同步 pre-await epoch 并发锁 | **已核销** | `background/coordinator.ts:286–307` 在首次 await 前取得 startReservationEpoch，`:367–384` 同步移交且按 epoch 释放；`:753–755,1079–1085` 防旧 loop 清新锁；`sidepanel/main.ts:391–418` isStartingRun/finally 防重复提交。实跑 Promise.all 两个 START 仅一个 ok:true，另一 RUN_BUSY；真实 E2E 中途 Stop 通过。未额外声称穷尽 START/Stop/Retry 所有交错。 |
| P1 #5 Unicode IDN/Punycode 黑名单与显式拒绝 | **已核销** | `shared/policy.ts:55–78,87–97` 对 host/pattern 使用 WHATWG URL 同一规范化流程；`:113–132` 返回非法模式错误，`shared/schema.ts:283–289` 将错误上送而非静默丢弃，`sidepanel/main.ts:486–488` 显示错误。实跑 Unicode `例子.测试` 被阻断，hostname 为 `xn--fsqu00a.xn--0zwm56d`；大小写/尾点/userinfo 探针也 PASS。显式非法域名拒绝本次由源码确认，17 项中没有单独的非法域名设置探针，不冒充实测。 |

**核销汇总：3/5 已核销（P0 #3、P1 #4–#5）；P0 #1–#2 未关闭。** `docs/DESIGN_AND_DECISIONS.md:8–11,65–74` 已补充修复机制、发送者范围与 P2 边界，但“all-channel sensitive redaction”“fingerprint bound”不能视为完整安全保证；`:54` 仍保留旧 stable data-agent-id 表述，`:34,47` 的 atomic/persistence 恢复措辞仍强于故障恢复实证。

### Before → After 六维复评对照

采用初评相同六维、1–5 分与等权权重；只对增量证据调分，不因单次全绿抬到满分。

| 维度 | Before | After | 增量理由与保留扣分 |
|---|---:|---:|---|
| Product Aesthetics & Interaction Judgment | 4 | 4 | 360px、无横向溢出与 panel pageerror 再次通过；未重做全部截图审美评分，原生 Side Panel 尚未实测。 |
| Engineering Implementation & Debugging | 3 | 3 | 统一入口纳入 17 项且全绿是进步，但补充执行器/隐私回归仍失败，故不升为仅剩 P2 的 4 分。 |
| Technical Design & Architecture | 2 | 3 | 权威注册表、审批指纹和同步 epoch reservation 改善信任/并发架构；指纹验证与实际副作用之间仍有 await，安全设计不完整。 |
| AI-Assisted Development & Efficiency | 3 | 3 | 集中修复与可复现入口有证据；没有新增 Gate 2 用户实际批评记录的证据，且安全承诺仍强于实际结果。 |
| Time Planning, Prioritization & Scope Control | 3 | 4 | 本轮聚焦原 P0/P1，并明确延期 P2、永久接入边界探针；不因范围纪律良好而豁免未关闭的安全缺陷。 |
| Edge Cases, Security, Privacy & Product Boundaries | 1 | 1 | 原 17 项全绿，但独立新增秘密泄漏和检查后危险点击均实证成立，按严重安全缺陷维持 1 分。 |

精确等权均分：**Before = 16/6 = 8/3 = 2.666666…，展示 2.67/5.00；After = 18/6 = 3，展示 3.00/5.00。** 精确增量为 1/3 分，展示 +0.33。**最终 Verdict：核心演示闭环与既有探针通过，但仍存在两项 P0 安全残留；不批准真实敏感网页交付，不可称 P0/P1 全部核销。** 下一轮应先消除标签聚合秘密与执行前 await 竞态，并将对应不变量回归永久加入入口；本评审未实施修复。

### Known Limitations & Next Steps (Deferred P2)

- **P2 #6 动作成功不等于任务成功。** `content/index.ts` 的 click/select/key 局部结果以及 `background/coordinator.ts:605–629` 的模型 finish，不能通用证明第三方服务器已接受业务操作。真实 E2E 对指定 fixture 有独立后端断言，本轮通过；不得外推到任意网站。后续提供可选站点成功条件，并区分动作派发、页面变化、业务收据与模型判断。
- **P2 #7 验证范围与文档措辞。** 本轮验证真实扩展普通页 sidepanel.html 的 360px 交互、真实 SW/Content/Tabs 与 manifest 默认路径，不是 Chrome 工具栏原生侧栏激活的完整系统测试；pageerror 不等于全部 console/SW 日志无错误。强制 worker 崩溃/重启、panel 断连、长期审批等待仍需专门恢复测试。文档 `:73–74` 已承认业务证明与原生/worker 范围，但还应清理旧 data-agent-id 与 atomic 恢复过强措辞、补齐 console/SW 采集。当前进程零泄漏结论仅针对验证所覆盖 profile/fixture 进程。

这两项保持 Deferred P2；本轮新证实的敏感标签旁路与执行前 TOCTOU 仍归原 P0 #1/#2，不能转入 Known Limitations 来降低优先级。

## SOP Retro
- **做对了什么**：严格执行 3 门禁与双专家透镜，零 Mock 真实 Chromium MV3 + 透明 HTTP 代理审计跑通完整演示闭环，独立审计 + Delta Re-Verify 成功暴露出“嵌套 `<label>` 泄漏”和“160ms 高亮等待窗内同节点 TOCTOU”两类深层边界，避免虚假绿灯。
- **哪里踩了坑**：首轮红转绿仅盯着原 17 项探针修补，未把“脱敏出站哨兵零泄漏（含包裹 `<label>`）”与“指纹校验到 DOM 副作用之间零 `await` 原子执行”上升为代码级硬不变量。
- **下个 SOP 版本怎么改**：在安全左移不变量中增加一条硬规则——所有高风险执行前校验（指纹/权限）与实际 DOM 副作用触发之间禁止插入任何 `await`（高亮动画置于校验前或采用同步校验-执行-清理顺序），且出站脱敏必须对最终 JSON 序列化结果做统一哨兵测试。

## 二次增量复核（Delta Re-Verify Round 2）

复核日期：2026-12-28。全新上下文独立核查；只在本报告末尾追加本章节，没有手工修改 `src/`、`dist/`、`scripts/`、`tests/` 或 `verify.sh`。原入口正常重建 dist。初评、Round 1 与 SOP Retro 均原样保留。本轮结论区分“既有复现关闭”与“完整安全不变量关闭”，不能以测试全绿替代后者。

### 独立命令、退出码与实测摘要

```bash
cd /home/ubuntu/chrome-sidepanel-agent
bash verify.sh > /tmp/round2-verify.log 2>&1
# 实际退出码：0；日志末尾 ROUND2_EXIT_CODE=0
```

实测 TypeScript typecheck、MV3 production build、Vitest **12/12**、真实 unpacked Chromium 156 / 真实 LLM / 零 Mock E2E 均通过。E2E-H1 实际关闭侧栏扩展页并重新打开、恢复审批卡，点击批准后立即重放旧 token，重放被拒绝，独立后端确认 UTF-8 工单及 high 优先级；多标签收据、真实出站隐私审计、拒绝、Stop、错误与 TAB_CLOSED 场景均通过。探针输出 **22 PASS / 0 FAIL / 22 cases**。入口输出 **0 leaked processes**；执行前后 scoped `ps` 记录在 `/tmp/round2-process-before.txt` 与 `/tmp/round2-process-after.txt`，结束时没有本轮测试 profile、fixture、E2E 或探针进程残留；环境原有 Manus Chromium 不属于测试泄漏。

日志 `/tmp/round2-verify.log:35–41,45–69` 是本轮实际运行证据，不沿用历史 artifacts。需限定：E2E 的“ZERO CONSOLE ERRORS”实际是**非故意坏密钥阶段的 panel console.error 为零**，并非所有浏览器上下文日志为零。`tests/e2e/run_e2e.py:201–210` 仅对 panel 收集 console；`:218,290` 对目标页仅收集 pageerror；`:421–432` 在故意坏密钥测试阶段暂停 console.error 计入；未挂接 SW console。pageerror 与 console.error 尚未统一覆盖所有上下文，不应声称已完整补齐。

另独立执行 `xvfb-run -a python3 - <<'PY' … PY` 临时内联探针（实际退出码 **0**，表示运行器正常；两项安全预期均失败）。探针创建临时 HTTP fixture 与 `round2_private_` Chromium profile，加载真实 dist，通过真实 Service Worker `chrome.tabs.sendMessage` 调用内容执行器，不修改仓库，不 Mock 模型或 bundle；finally 关闭 context/server 并清除临时目录。可复现的输入、路径与实际结果如下：

1. **直接引用敏感根节点的标签泄漏。** 网页包含 `<textarea id="secret-label" name="secret_notes">ROUND2_DIRECT_ARIA_SECRET_771</textarea><input aria-labelledby="secret-label" name="ordinary" value="ordinary">`。真实 `CAPTURE_SNAPSHOT` 的完整 JSON 包含哨兵；input 的 `text` 和 `ariaLabel` 都为 `ROUND2_DIRECT_ARIA_SECRET_771`，即使该 input 的 `sensitive:true`、`value:"[REDACTED_SENSITIVE]"`。原因是 `extractSafeSubtreeText` 只过滤 `cur !== root` 的祖先，根节点为 textarea 本身时跳过过滤。嵌套 label 原样例确实已修好，但新 aria-labelledby 路径仍违反原 P0 #1 全通道不变量。
2. **focus 同步回调绕过填充重验。** fixture 的普通 input 初始 `name="ordinary_fill" value="before"`，`onfocus` 同步将 name 改为 `secret_token` 并设置 `aria-label="Secret token"`。从真实快照构造匹配的完整指纹（含 documentId、URL、targetId、formAction），向真实执行器发送 approved fill。实际返回 `ok:true`；最终 `name:"secret_token", label:"Secret token", value:"SHOULD_NOT_FILL_SECRET"`。即已变敏感的字段仍被写入。此为执行器集成证据，不宣称另一次真实模型端到端审批攻击。click 的 focus 后重验已存在，fill 的 focus 后重验没有实现；“零 await”本身也不能阻止同步页面事件回调改变目标。

### 全部 P0 / P1 最终核销表

以下源码行号均为本轮实际文件、相对于项目根目录。

| 初评项 | 最终状态 | 精确源码与本轮实跑证据 |
|---|---|---|
| P0 #1 敏感快照全通道脱敏 | **未关闭；Round 1 嵌套 label 复现已关闭** | `src/content/dom-snapshot.ts:139–192,194–227` 加入安全子树遍历与 aria-labelledby，`:84–105` 将标签纳入敏感判定；`src/shared/sanitizer.ts:7–8,38–56` 容忍 API Key / one time code 等单分隔空格。22 项中的 nested label 与间接容器 aria-labelledby 实跑 PASS（日志 :46–47），textarea/editable/select 也 PASS。但 `dom-snapshot.ts:171–177` 排除根节点检查，`:200–203,233–239,379–383` 将直接引用 textarea 根节点的秘密放入 text/ariaLabel；上述独立实际 JSON 仍泄漏哨兵。不能核销全通道隐私保证。 |
| P0 #2 审批真实目标身份与执行前防 TOCTOU | **未关闭；160ms 点击等待窗原复现已关闭** | `src/content/dom-snapshot.ts:33–81,250–288,475–484` 使用 isolated-world 注册表与 formAction 指纹；`src/shared/types.ts:161–186`、`src/background/coordinator.ts:476–492,674–682,876–889` 传递 tab/document/目标绑定。`src/content/index.ts:197–226` 在 sleep 后与 focus 后同步重验再 click。实跑 post-highlight `mutated:true, TARGET_CHANGED, wrongCount:0, submitCount:0`、formaction swap `TARGET_CHANGED`（日志 :58–59），真实模型审批目标替换 wrongCount:0，伪造/replay 拒绝（:60–62）。但 `index.ts:265–288,302–305` 只在 fill 的 sleep 后检查，focus 后直接写值；独立 focus 篡改后写入 secret_token 实证成立。`:392–422` 的 key 派发后 requestSubmit 也没有再验同步 key 回调改变的 form；此后者是源码缺口，非本轮攻击实测。不能把 click 的修复外推为所有副作用前原子重验已完成。 |
| P0 #3 无目标 Enter 未审批提交 | **已核销（原缺陷范围）** | `src/shared/policy.ts:283–293` 对无目标/未知或 form Enter 强制 high/审批；`src/content/index.ts:405–422` 未 approved 时阻断 form 提交。日志 :57 实跑 requiresApproval:true、actualSubmitCount:0、executorOk:false。核销未审批绕过，不外推为批准后 activeElement/form 永不改变。 |
| P1 #4 START_RUN 异步并发竞态 | **已核销** | `src/background/coordinator.ts:286–307` 首 await 前 reservation，`:367–384,753–757,1080–1085` 按 epoch 移交与释放；`src/sidepanel/main.ts:399–425` 前端 isStartingRun/finally。日志 :63 的真实 Promise.all 仅一条 ok:true，另一条 RUN_BUSY；E2E Stop 正常。未声称穷尽全部 START/Stop/Retry 交错。 |
| P1 #5 Unicode 域名黑名单 | **已核销** | `src/shared/policy.ts:55–78,87–97,113–132` WHATWG hostname/pattern 统一规范化并拒绝非法模式。日志 :44 Unicode 例子.测试 以 punycode 被阻断；:43 大小写/尾点/userinfo/IPv6 PASS；:52 新增非法 blockedDomains 设置实跑 INVALID_INPUT 且设置无变更（`tests/adversarial_probe.py:120–122`），补齐 Round 1 仅源码证据的部分。 |

**最终汇总：3/5 已核销，P0 #1/#2 仍未完整关闭。** 原先的嵌套 label 与 post-highlight click 两项具体复现均已红转绿，但新增安全根节点与同步 focus 边界不能挪入 P2。`src/sidepanel/main.ts:266–272` 与 `styles.css:758–765` 已实现 TARGET_CHANGED 专属安全卡（源码确认，未独立触发该卡做视觉实测）；其“Zero page actions”应理解为被拦截的预期动作，而非网页自身 focus 回调等一切副作用皆为零。

### Initial → Round 1 → Round 2（Final）六维复评对照表

沿用初评相同 1–5 分尺度与六维等权。4 分要求该维度仅剩较小 P2，5 分不因全绿自动授予。

| 维度 | Initial | Round 1 | Round 2（Final） | 最终增量与保留扣分 |
|---|---:|---:|---:|---|
| Product Aesthetics & Interaction Judgment | 4 | 4 | **4** | 360px 与断连恢复审批卡实跑通过，安全卡反馈更清楚；原生侧栏激活与安全卡视觉未完整实测，未重评分全部截图。 |
| Engineering Implementation & Debugging | 3 | 3 | **3** | 12 单测、22 探针、真实重连和真正重放断言通过；但两项补充安全回归仍失败，console/SW 全面收集承诺未完全实现，不能升为仅 P2 的 4。 |
| Technical Design & Architecture | 2 | 3 | **3** | formAction、标签安全遍历与 click sleep/focus 后同步 guard 有实质改善；根节点过滤与 fill focus 后 guard 缺口使安全不变量仍不完整。 |
| AI-Assisted Development & Efficiency | 3 | 3 | **4** | `docs/DESIGN_AND_DECISIONS.md:80–85` 补齐 Gate 1–3 人类选择、Gate 2 纠偏与 Delta 授权留痕，集中修复与真实验收可信；这是仓库留痕证据，不宣称独立验证全部历史对话。安全措辞仍需随残留更新，不给满分。 |
| Time Planning, Prioritization & Scope Control | 3 | 4 | **4** | 围绕原 P0/P1 与四项高 ROI 收尾，22 项永久进入入口且 P2 明确；核心安全未闭合不允许宣称完成全部 P0。 |
| Edge Cases, Security, Privacy & Product Boundaries | 1 | 1 | **1** | 既有 22 项全绿但真实序列化秘密泄漏和敏感字段被 focus 回调后写入仍成立，沿用严重安全缺陷评分。 |

精确等权均分：**Initial = 16/6 = 8/3 = 2.666666…（2.67/5）；Round 1 = 18/6 = 3（3.00/5）；Round 2 Final = 19/6 = 3.166666…（3.17/5）**。最终相对 Round 1 精确增量为 1/6（展示 +0.17）。

**Final Verdict：真实演示闭环与统一验收通过，但安全交付仍不批准；不得称 P0/P1 全部核销。** 先补齐敏感 root 自身过滤及 focus/同步事件后的副作用紧前重验，永久加入相应回归后再申请安全核销。本评审未实施修复。

### 诚实保留的 P2 边界

- **P2 #6 业务成功证明。** DOM 动作结果与模型 finish 不能通用证明第三方服务器接受业务操作；本轮独立后端收据仅证明指定 fixture，站点级成功条件仍待补充。
- **P2 #7 系统验证与日志范围。** 普通扩展页断连/重连恢复审批已实测，不再笼统列为未测试；仍未覆盖原生 Chrome 工具栏侧栏激活、强制 SW 崩溃重启、长期审批等待。panel console.error 已检查但坏密钥阶段有显式例外，目标页/SW console 尚未统一收集。设计文档 :47,54,73–74 的 registry、local checks 与故障恢复边界已更准确；:78 的历史 atomic 留痕及 all-channel 安全承诺不能视为本轮完整保证。进程零泄漏仅针对本次测试创建的 profile/fixture。

这些 P2 不包含本轮实证的直接敏感标签 root 泄漏或 focus 后填充篡改；两者仍归 P0 #1/#2。

## 三次增量复核（Delta Re-Verify Round 3 · Final）

复核日期：2026-12-28。结论：**原五项中 4/5 已核销；P0 #1 仍未关闭，真实敏感网页交付不批准。** Round 2 的直接敏感根节点标签泄漏、fill 的 focus 后写入及 Enter 的 keydown 后 form.action 篡改具体缺口均已修复并实跑通过。但独立补充哨兵验证发现，最终快照的 `name` 与 `href` 仍能保留同页敏感字段原值。全通道出站脱敏承诺尚未成立。

本轮只阅读源码与测试，执行原验证入口及仓库外内联探针，追加本章节。执行前将既有报告逐字节备份为 `/tmp/round3-assessment-original.md`。`src/`、`scripts/`、`tests/` 中原有文件及 `verify.sh` 的 SHA-256 执行前后全部一致；未手工编辑生产代码、构建产物或测试脚本。`dist/` 仅由授权的原 `verify.sh` 正常重建。临时导入测试模块产生的 Python 缓存已清理。

### 复核命令、实际退出码与实测摘要

```bash
cd /home/ubuntu/chrome-sidepanel-agent
bash verify.sh > /tmp/round3-verify.log 2>&1
code=$?
printf '\nROUND3_EXIT_CODE=%s\n' "$code" >> /tmp/round3-verify.log
# 实际退出码：0；完整日志末尾 ROUND3_EXIT_CODE=0
```

完整日志 `/tmp/round3-verify.log:1–28` 记录 TypeScript typecheck、MV3 production build 和 Vitest **12/12** 通过；`:29–41` 记录零 Mock 真实 Chromium/真实 LLM E2E 通过。实际完成普通扩展页关闭/重连恢复审批、批准后旧 token 真重放拒绝、UTF-8 工单与 high 优先级后端收据、多标签部署码后端收据、真实 HTTP 隐私审计、注入/拒绝、Stop、空输入、域名限制、坏密钥、TAB_CLOSED。隐私审计本轮捕获 1 份真实模型请求，指定三枚秘密未出现。

`:43–68` 记录 **25 PASS / 0 FAIL / 25 cases**，`:69–72` 记录 **0 leaked processes** 与真实退出码 0。`artifacts/adversarial_probe_results.json` 修改时间为本轮 08:17:54 UTC，截图亦为本轮同一秒生成。入口结束后 scoped `pgrep` 无测试 fixture/profile/E2E/probe 进程；执行前后进程快照保存于 `/tmp/round3-process-before.txt`、`/tmp/round3-process-after.txt`。零泄漏结论限于本轮测试进程。

**结构级核查。** `src/content/dom-snapshot.ts:166–170` 已在安全遍历入口拒绝敏感/值承载根节点，`:205–246` 收集敏感或 hidden 控件的至少 4 字符原值并替换，`:248–272,535–548` 在快照出口统一处理指定文本字段。`src/content/index.ts:24–41` 的元素摘要改用安全遍历，`:134–189` 集中封装身份、指纹、敏感性、enabled 与 form 校验；click 在 `:286–295`、fill/input 与 editable 在 `:353–392`、select 在 `:434–454` 的 focus 同步回调后重验；Enter 在 `:507–521` 的键事件同步回调后重验再 requestSubmit。审批后的 click/fill/select/key 均跳过原动画 sleep（`:273–276,332–334,423–425,481–483`），紧前校验至预期写入/点击/提交间无 await。此处 0ms 指源码不存在刻意异步等待，不是测得整个审批通信端到端延迟为零。`:191–202,590–595` 正常动作结果有出口脱敏。

**日志断言核查。** `tests/e2e/run_e2e.py:201–214,237–244,281–283,309–311,458–460` 已对 target、tab_b、ephemeral 和初始/重连 panel 挂接 pageerror 与 console.error；`:217–233` 挂接 SW console，`:472–474` 汇总断言。独立真实 Worker 发出 `ROUND3_SW_CONSOLE_SENTINEL`，Worker 和 BrowserContext 监听器均捕获该错误（`/tmp/round3-sw-console-probe.log`，运行器退出 0）。但 **401 白名单不精确**：`:209–211,225–228` 在整个坏密钥阶段只用 `"401" in m.text or "Unauthorized" in m.text` 过滤，并不校验错误来源 URL、消息格式或对应请求。独立执行同一判定式，`Application failure: record 401 missing` 与 `Unauthorized DOM mutation detected` 均被忽略。故本轮只认可全页面及 SW console 收集实现，不认可“精确 401 白名单/所有错误均无遗漏”的承诺；SW 没有单独的未捕获异常监听断言。

### 独立补充边界：完整快照哨兵仍泄漏

另执行仓库外 `xvfb-run -a python3 - <<'PY' … PY`，加载本轮真实 unpacked dist，建立临时 HTTP fixture，经真实 SW `chrome.tabs.sendMessage` 请求 `CAPTURE_SNAPSHOT`。不修改生产 bundle、测试脚本或模型响应；浏览器、server、临时 profile 均在 finally 清理。日志 `/tmp/round3-independent-probe.log`；实际运行器退出 **0**，安全预期 **FAIL**。

输入：将已有 `textarea[name="secret_notes"]` 的真实 value 设为 `ROUND3_EGRESS_SECRET_771`；同页普通 input 的 name 也设为该原值，另添一个文本为 Documentation、href 为 `/help?ref=ROUND3_EGRESS_SECRET_771` 的链接；title 同样含该原值。完整序列化快照的递归字符串扫描发现：

| 出站路径 | 本轮实际结果 |
|---|---|
| `snapshot.title` | `Audit [REDACTED_SENSITIVE]`，正确脱敏 |
| 敏感 textarea 的 `value` | `[REDACTED_SENSITIVE]`，正确脱敏 |
| `snapshot.elements[10].name` | `ROUND3_EGRESS_SECRET_771`，泄漏 |
| `snapshot.elements[13].href` | `http://127.0.0.1:<临时端口>/help?ref=ROUND3_EGRESS_SECRET_771`，泄漏 |

原因：`scrubPageSnapshot` 对元素先 spread 再只重写 text/ariaLabel/placeholder/value/selectedText/options，遗漏 name、href 等字符串（`dom-snapshot.ts:255–270`）。`src/background/llm-client.ts:70,77,112–124,217–224` 明确把 name/href 拼入模型消息并发送。本轮实测证明秘密已经离开 Content Script 进入返回快照；模型外发路径由源码确认，本补充探针没有另发真实模型请求。该样例属于原 P0 #1 的“同页敏感值跨表示通道”不变量，不能因原标签复现关闭而归入 P2。

### 全部 3 项 P0 + 2 项 P1 最终核销表

源码行号相对于项目根目录，为本轮实际源码。核销状态只采用“已核销 / 未关闭”。

| 原缺陷 | 最终状态 | 源码行号与本轮实跑证据 |
|---|---|---|
| P0 #1 敏感快照全通道脱敏 | **未关闭** | `src/content/dom-snapshot.ts:166–170` 修复根节点拒绝；`:205–272,535–548` 实现第二层出站替换；`src/content/index.ts:24–41,191–202,590–595` 安全摘要和正常结果出口已实现。统一日志 `:45–51` 的 textarea、nested label、间接/直接 aria-labelledby、OTP/hidden、editable、select 全 PASS，Round 2 直接 root 复现已核销。但 `dom-snapshot.ts:255–270` 未处理 name/href，本轮独立完整 JSON 哨兵实测泄漏；`llm-client.ts:70,77` 确认模型可见路径。 |
| P0 #2 审批真实 DOM 目标身份及紧前 TOCTOU 校验 | **已核销（原缺陷范围）** | `dom-snapshot.ts:33–81,330–368,555–564` authoritative registry + document/URL/formAction 指纹；`background/coordinator.ts:476–492,670–682,876–889` 传递审批 tab/目标绑定；`content/index.ts:134–189,273–295,332–392,423–454,481–521` 0ms 动画等待窗与 focus/键事件后同步 guard。日志 `:57,59–65` 重复 ID 无重复、focus 变危险 click 被 TARGET_CHANGED 拦截且 wrongCount/submitCount 均 0、fill focus 变敏感被拒绝且 valueAfter=ordinary、keydown 改 form.action 被拒绝且 submitCount=0、formaction swap、真实模型审批换节点、伪造/replay 均通过。select/editable 的同步 guard 本轮由源码确认，25 项未单独设置其 focus 篡改场景。 |
| P0 #3 无目标 Enter 未审批提交绕过 | **已核销（原缺陷范围）** | `src/shared/policy.ts:283–293` 无目标/未知目标 Enter 强制 high/审批；`src/content/index.ts:496–503` form Enter 未 approved 时阻断，`:510–521` approved 提交前重验。日志 `:58` requiresApproval=true、actualSubmitCount=0、executorOk=false。 |
| P1 #4 START_RUN 异步并发竞态 | **已核销** | `src/background/coordinator.ts:286–307,367–384,753–757,1080–1085` 首 await 前 reservation 及 epoch-owned 释放；`src/sidepanel/main.ts:399–425` UI isStartingRun/finally。日志 `:66` 真实 Promise.all 仅一个 ok:true，另一个 RUN_BUSY；E2E Stop 在 `:39` 通过。未穷尽所有 START/Stop/Retry 交错。 |
| P1 #5 Unicode 域名黑名单 | **已核销** | `src/shared/policy.ts:55–78,87–97,113–132` hostname/pattern WHATWG 统一规范化并显式拒绝非法模式。日志 `:43–44` userinfo、大小写/尾点、IPv6 与 Unicode/punycode 阻断 PASS；`:53` 非法 blockedDomains 返回 INVALID_INPUT 且设置不变，`tests/adversarial_probe.py:124–126` 有实际状态比较。 |

汇总：**P0 2/3、P1 2/2，合计 4/5 已核销。** 本轮新发现的 name/href 泄漏仍是安全阻断项。401 白名单缺口保持原验证范围 P2，但不能宣称本轮该项结构封口已全部达成。

### TARGET_CHANGED 360px 实拍视觉结论

已直接查看 `artifacts/gate3_target_changed_360px.png`：**360 × 780**，本轮真实模型请求 Submit audit、审批前换节点、批准后拦截，再重新加载 panel 所生成。`tests/adversarial_probe.py:317–331` 的实际生成路径与日志 `:63–65` 对应；截图不是注入伪造状态。

顶部 Failed、当前任务、Plan Preview、琥珀底红边 SECURITY BLOCK · TARGET CHANGED、单步 HIGH 失败时间线层级清楚。错误文案明确指出 approved target 被替换/变更、安全中止与重新扫描；蓝色 Re-scan & Retry 和次要 Check Settings 在 360px 并排可读，没有明显横向裁切或遮挡。页首 Restricted 对应当时活动扩展页面的上下文，可能让用户同时看到限制状态和原任务失败，但不遮住安全拦截信息，属小幅交互粗糙。日志 `:67` 的窄屏溢出与 panel pageerror 断言 PASS。本轮没有点击截图中的 Retry 来验证其后续完整交互，也没有驱动 Chrome 工具栏原生侧栏。

### Initial → Round 1 → Round 2 → Round 3（Final）六维复评对照表

沿用初评 1–5 分尺度、六维等权；4 分要求只剩小幅 P2，5 分不由一次全绿自动授予。历史三轮分数逐项原样列入。

| 维度 | Initial | Round 1 | Round 2 | Round 3（Final） | 本轮判断 |
|---|---:|---:|---:|---:|---|
| Product Aesthetics & Interaction Judgment | 4 | 4 | 4 | **4** | 安全卡360px真实实拍补齐，反馈清晰；原生侧栏及 Retry 后续交互仍属验证边界。 |
| Engineering Implementation & Debugging | 3 | 3 | 3 | **3** | 12单测、25探针、真实E2E及进程清理通过；独立完整出站探针失败，401例外过宽，仍有明显测试盲点。 |
| Technical Design & Architecture | 2 | 3 | 3 | **3** | 全动作同步guard与审批后跳过sleep实质关闭原TOCTOU；第二层出口仍按字段手写，遗漏模型可见字符串，安全架构未闭合。 |
| AI-Assisted Development & Efficiency | 3 | 3 | 4 | **4** | `docs/DESIGN_AND_DECISIONS.md:81–87` 保留人类纠偏与集中修复记录，统一入口可复验；按仓库留痕评分，不独立认证全部历史对话。 |
| Time Planning, Prioritization & Scope Control | 3 | 4 | 4 | **4** | 本轮围绕原P0与高ROI收尾，不扩展无关功能，P2明确；未达成的全通道安全目标仍须如实保留。 |
| Edge Cases, Security, Privacy & Product Boundaries | 1 | 1 | 1 | **1** | Round 2具体复现已通过，但本轮真实快照仍泄漏敏感哨兵，按严重隐私缺陷维持1分。 |

精确等权均分：**Initial = 16/6 = 8/3 = 2.666666…（2.67/5）；Round 1 = 18/6 = 3（3.00/5）；Round 2 = 19/6 = 3.166666…（3.17/5）；Round 3 Final = 19/6 = 3.166666…（3.17/5）**。本轮相对 Round 2 精确增量为 0。原 P0 #2 关闭与安全卡实拍是明确进步，但剩余全通道隐私缺陷仍触发安全维度的严重缺陷尺度，不能以平均分掩盖阻断项。

**Final Verdict：受控真实演示与统一验收通过；安全交付不批准，不能宣布全部 P0/P1 核销。** 后续先让出口脱敏覆盖最终出站结构的全部模型可见字符串，并加入 name/href 完整 JSON 哨兵回归；同时将401例外缩窄到确切认证请求错误。本轮评审未实施修复。

### Known Limitations（诚实保留的 P2）

- **P2 #6 业务成功证明。** DOM派发/本地校验与模型finish不能通用证明第三方服务器业务接受。本轮后端工单和部署码收据只证明指定fixture；站点级成功条件待补充。
- **P2 #7 系统验证与日志精度。** 普通扩展页断连/重连恢复审批、target/tab_b/ephemeral/panel的pageerror与console.error、SW console事件投递已实测。剩余为Chrome工具栏原生Side Panel激活、强制SW崩溃重启、长期审批等待、SW未捕获异常及精确401白名单。截图生成代码 `tests/adversarial_probe.py:328–333` 捕获异常后pass，入口不会强制判定截图生成失败；本轮已用实际mtime与视觉查看补齐，未来入口应将它列为强制断言。
- **同步网页回调边界。** 紧前guard能阻止扩展随后调用预期click/write/requestSubmit；focus、键事件或业务事件处理器自身可以执行网页代码。已核销项的“零动作”是被拦截的预期扩展动作，不是保证网页自身全部事件副作用为零。cross-origin iframe、Closed Shadow DOM和任意站点语义注入仍按设计Non-Goals/边界保留。
- **出口策略的显式阈值。** 当前第二层只收集至少4字符的完整原值（`dom-snapshot.ts:198–229`），不覆盖所有短值、编码变体或截断前缀。源码和设计文档 `:67` 已明确4字符阈值；全通道保证应按这些边界表述，并单独设计相应隐私回归。

本轮已实测的 name/href 原值泄漏不在上述P2之列，始终保留为原P0 #1。`docs/DESIGN_AND_DECISIONS.md:67–68` 关于“任何至少4字符原值在出口替换”与“每个DOM副作用前校验”的措辞，应随这些实测边界同步更新；现有描述不能覆盖本轮残留。

## 最终闭环复核（Delta Re-Verify Round 4 · Closure）

复核日期：2026-12-28。全新上下文独立评审。已核对 Round 3 正式结论为 **4/5 已核销**：P0 #2、P0 #3、P1 #4、P1 #5 已关闭，仅 P0 #1 的 name/href 出站遗漏仍为阻断项，401 日志白名单过宽为验证精度残留。本轮最后一项 P0 修复及日志收紧通过核查，最终 **P0 3/3、P1 2/2，合计 5/5 已核销**。

仅追加本章节。执行前原报告逐字节备份至 `/tmp/round4-assessment-original.md`；`src/`、`scripts/`、`tests/` 原有非缓存文件与 `verify.sh` 的执行前后 SHA-256 清单完全一致，记录于 `/tmp/round4-protected-before.sha256`、`/tmp/round4-protected-after.sha256`。未手工修改生产代码、dist 或测试脚本；dist 仅由授权的原验证入口正常重建。

### 独立命令、实际退出码与实测摘要

```bash
cd /home/ubuntu/chrome-sidepanel-agent
bash verify.sh > /tmp/round4-verify.log 2>&1
code=$?
printf '\nROUND4_EXIT_CODE=%s\n' "$code" >> /tmp/round4-verify.log
# 实际退出码：0；完整日志末尾 ROUND4_EXIT_CODE=0
```

本轮实际运行 TypeScript typecheck、MV3 production build、Vitest **12/12** 全通过。真实 unpacked Chromium 156 / 真实 LLM / **零 Mock E2E** 全通过，涵盖扩展页断连重连审批恢复、旧 token 真重放拒绝、UTF-8 工单与 high 优先级后端收据、多标签部署码收据、真实 HTTP 隐私审计、注入与拒绝、Stop、空输入、域名限制、坏密钥及 TAB_CLOSED。隐私审计捕获 1 份真实模型请求，指定秘密零泄漏。已挂接页面与 SW console 的范围内，报告零 pageerror、零非预期 console.error。

边界探针实跑 **26 PASS / 0 FAIL / 26 cases**，包括新增 `DEEP_EGRESS_NAME_HREF_SCRUB`。本轮快照链接的 `name` 实际为 `[REDACTED_SENSITIVE]`，`href` 实际为 `http://127.0.0.1/echo?leak=[REDACTED_SENSITIVE]`，完整序列化 JSON 无原秘密。原 25 项全部保持通过。入口最后明确输出 **0 leaked processes**；context、server、临时目录清理完成。进程快照保存于 `/tmp/round4-process-before.txt`、`/tmp/round4-process-after.txt`，零泄漏限定于本轮 fixture/profile 测试进程。

### 最后增量的结构核查与独立负例

`src/content/dom-snapshot.ts:248–281` 用 `scrubDeepStrings()` 替代手写字段列表。它递归对象的全部属性值及任意层数组，对字符串调用统一替换；仅字符串结构键 `id`、`documentId`、`tag`、`type`、`errorCode` 明确保留。`scrubPageSnapshot()` 在快照出口调用该函数，name、href、formAction、title 及未来新增文本字段均进入同一遍历。`src/content/index.ts:190–193` 的 `scrubActionResult()` 也调用它，避免动作摘要结果重新引入字段列表遗漏。

另以仓库外 Python/Node 内联命令执行实际源码函数，未修改仓库。esbuild 将原 `dom-snapshot.ts` 打包到 `/tmp/round4-snapshot.cjs`。嵌套对象、嵌套数组、未来字段、name、href、formAction、summary 的哨兵均被替换；结构字符串保留，null/number/boolean 保留，原输入对象未被改写。该独立函数级检查退出 **0**，补充了真实 Chromium 第 26 项的覆盖深度。

`tests/e2e/run_e2e.py:201–205` 的 `is_expected_auth_401_console()` 仅在故意坏密钥阶段启用，匹配确切短语 `responded with a status of 401` 或配置的代理 `/chat/completions` URL。独立 AST 提取并执行原函数：`Application failure: record 401 missing` 与 `Unauthorized DOM mutation detected` 均返回 false，故不再被忽略；标准 401 资源错误和代理 URL 模式返回 true；关闭阶段后标准 401 也返回 false。原“任意 401 / Unauthorized”误过滤问题核销。这里的“精确”指上述文本模式收紧，尚非按网络请求 ID 和 HTTP 响应逐条关联。

### 全部五项最终核销汇总

| 原缺陷 | 最终状态 | 本轮核销证据与范围 |
|---|---|---|
| P0 #1 敏感快照全通道脱敏 | **已核销（既定原值与结构键策略范围）** | dom-snapshot.ts 的递归全树出口与 index.ts 的动作结果出口统一接入；真实第 26 项 name/href 完整 JSON 哨兵 PASS；独立嵌套/未来字段检查 PASS；textarea、标签、直接与间接 aria-labelledby、editable、select、OTP/hidden 回归保持 PASS。 |
| P0 #2 审批真实 DOM 身份与紧前 TOCTOU 校验 | **已核销（原缺陷范围，保持 Round 3 结论）** | 真实审批换节点 wrongCount=0；重复 ID 无重复；post-highlight、fill focus、keydown form.action、formaction swap 均 TARGET_CHANGED 或安全阻断，危险点击/提交计数为 0；伪造及重放拒绝。 |
| P0 #3 无目标 Enter 未审批提交 | **已核销（原缺陷范围）** | 实跑 requiresApproval=true、actualSubmitCount=0、executorOk=false；keydown 篡改后的批准提交亦被拦截。 |
| P1 #4 START_RUN 异步并发竞态 | **已核销** | 真实 Promise.all 仅一个 ok:true，另一 RUN_BUSY；E2E 中途 Stop 正常完成。 |
| P1 #5 Unicode 域名黑名单 | **已核销** | Unicode/punycode 等价域名阻断；userInfo、大小写、尾点、IPv6 回归通过；非法 blockedDomains 返回 INVALID_INPUT 且设置无变更。 |

### Initial → Round 1 → Round 2 → Round 3 → Round 4（Final）六维复评对照表

沿用初评相同 1–5 分尺度与六维等权；历史分数原样列示。4 分为闭环完整且只剩 P2，5 分为超出本轮证据的生产级成熟度，本轮不授予。

| 维度 | Initial | Round 1 | Round 2 | Round 3 | Round 4（Final） | 最终依据与保留扣分 |
|---|---:|---:|---:|---:|---:|---|
| Product Aesthetics & Interaction Judgment | 4 | 4 | 4 | 4 | **4** | 360px 溢出与 pageerror 回归通过，延续 Round 3 安全卡实拍结论；本轮未重评全部截图，原生侧栏与 Retry 后续交互仍有限。 |
| Engineering Implementation & Debugging | 3 | 3 | 3 | 3 | **4** | 12 单测、26 探针、真实零 Mock E2E 与清理全通过；最后出站遗漏和旧 401 误过滤均有正负例证据。剩余系统级覆盖列 P2。 |
| Technical Design & Architecture | 2 | 3 | 3 | 3 | **4** | 递归全树代替手写字段名单，快照与动作结果共用出口策略；审批身份、同步紧前 guard、epoch reservation 回归保持通过。阈值与结构键例外明确。 |
| AI-Assisted Development & Efficiency | 3 | 3 | 4 | 4 | **4** | 沿用仓库人类纠偏与决策留痕，聚焦最后增量，原入口可复验；不重复认证历史对话。 |
| Time Planning, Prioritization & Scope Control | 3 | 4 | 4 | 4 | **4** | 最后 P0 闭合，无无关功能扩展；统一入口完成并冻结范围，P2 明确延期。多轮总历史耗时未重新核验。 |
| Edge Cases, Security, Privacy & Product Boundaries | 1 | 1 | 1 | 1 | **4** | 最后 name/href 实证泄漏关闭，五项 P0/P1 均核销；26 项与独立深树/日志负例通过。编码、短值与站点自身事件副作用仍为显式边界。 |

精确等权均分：**Initial = 16/6 = 8/3 = 2.666666…（2.67/5）；Round 1 = 18/6 = 3（3.00/5）；Round 2 = 19/6 = 3.166666…（3.17/5）；Round 3 = 19/6 = 3.166666…（3.17/5）；Round 4 Final = 24/6 = 4（4.00/5）**。相对 Round 3 的精确增量为 **5/6 = 0.833333…**（展示 +0.83）。

**最终 Verdict：PASS WITH KNOWN LIMITATIONS。原五项 P0/P1 全部核销，最后隐私阻断解除，批准按已验证范围与明确 P2 边界交付受控版本。** 未对任意敏感网站、全部秘密编码形式或第三方业务成功作全面保证。

### P2 Known Limitations

- **业务成功证明。** DOM 动作与模型 finish 仍依赖站点语义；本轮独立后端收据只覆盖指定 fixture，任意第三方服务器业务成功需站点级条件。
- **系统与日志覆盖。** 普通扩展页重连已实测；原生工具栏 Side Panel、强制 SW 崩溃重启、长期审批等待及 SW 未捕获异常仍未完整覆盖。401 已收紧为短语或代理 URL，但代理 URL 分支仍非请求级关联，坏密钥阶段同 URL 的其他错误存在过滤余量。截图生成失败未作为入口强制失败条件。
- **隐私策略边界。** 第二层收集同页已识别敏感/hidden 控件至少 4 字符的完整原值；短值、编码变体、截断前缀及未知来源秘密另需覆盖。结构键字符串按策略保留；对象属性名本身不参与字符串值擦除。当前结论针对 PageSnapshot/ContentActionResult 的既定树形结构及模型可见文本值。
- **网页自身副作用与范围。** 紧前 guard 阻止被拦截的预期扩展动作；页面 focus/键/业务回调自己的副作用不承诺为零。select/editable 的同步篡改专项、全部 START/Stop/Retry 交错未穷尽；cross-origin iframe、Closed Shadow DOM 与任意站点语义注入保留原设计边界。
