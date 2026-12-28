# CipherPeer 独立技术与产品面试评审

**Overall Score：3.17 / 5.00。Verdict：有真实 E2EE 的合格演示原型，但安全交付不通过；先修复 P0，再重新验收。**

审计日期：2026-12-28。目标：`/home/ubuntu/cipherpeer`，运行实例 `http://127.0.0.1:3000`。审计者独立阅读协议、密码学、信令、Session Hook、产品组件及两份设计/调试文档，实跑原有验证与新增攻击探针；未修改生产应用。以下行号按审计时源码标注。

## 六维评分与扣分

| 维度 | 分数 | 已观察到的优点与明确扣分 |
|---|---:|---|
| 1. Product Aesthetics & Interaction Judgment | **4/5** | 暗色工作台、传输状态和安全核验层级统一；`ChatWorkspace.tsx:298–324` 有真实移动端 Pane 切换，B07 实跑 390px 等待页→审计→安全边界成功。既有截图与源码一致。扣 1 分：安全关键信息默认藏在抓包以外的 Tab；窄屏 `hidden sm:inline` 隐去按钮文字（252–294），复制/紧急清屏缺少明确 accessible name；低对比度 10–11px 技术提示密集。 |
| 2. Engineering Implementation & Debugging | **3/5** | `verify.sh` 独立跑完：TypeScript、7 个 Vitest、真实双浏览器 P2P/Relay/攻击/Rekey、HTTP 和日志断言均通过；调试记录有输入验证顺序、Base64、Chromium 路径等具体根因。扣 2 分：B01/B02 出现真实 `pageerror`；新增探针揭示旧测试只验证有利调度条件；`main.tsx:1–81` 仍挂载无关 tRPC/auth 栈。 |
| 3. Technical Design & Architecture | **3/5** | `crypto.ts:163–175,239–361,375–449` 使用真正 ECDH P-256、HKDF、非导出方向 AES-GCM Key、128-bit Tag 和规范 AAD；不是把 WSS 当 E2EE。协议与密码学独立于组件。扣 2 分：`useCipherSession.ts` 达 1097 行，网络、密钥、端点隐私和 UI 状态集中；收包异步状态提交不原子；Rekey 在验证完成前改 Pending/Key Bundle，且没有 timeout、认证控制帧或 key confirmation。 |
| 4. AI-Assisted Development & Efficiency | **3/5** | 设计 ADR 与四项高杠杆安全决策有落地，真实实验台不是假数据。扣 2 分：`DESIGN_AND_DECISIONS.md:71–72` 只摘要称 Gate 1 已批准，缺具体人类选择/override 和 Gate 2 用户批评记录；仓库保留 AIChatBox、Map、Dashboard、ComponentShowcase 及大量服务模块。它们多数不在聊天路由，但增加审查与依赖成本。 |
| 5. Time Planning, Prioritization & Scope Control | **4/5** | `DESIGN_AND_DECISIONS.md:5–19` 明确 65 分钟、P0/P1/Non-Goals；账号、多人、离线同步、TURN、完整 Double Ratchet 被排除；核心 P2P→Relay→收发→清屏闭环确实完成。扣 1 分：原生密码协议加并发 Rekey 在 timebox 内扩张过快，异常恢复未闭环；保留 OAuth 与无账号 Non-Goal 冲突。文档没有分钟级执行账本。 |
| 6. Edge Cases, Security, Privacy & Product Boundaries | **2/5** | 有四段式威胁模型、Fragment 清除、纯文本渲染、端点遮罩、房间容量和断线清理。A01/A04/A06、B04–B07 均通过。扣 3 分：I1 曲线点验证不完整且先变更 Rekey 状态；I2 信任客户端代理头；I3 接收端接受 5000B、roomCode 无上限且允许低熵；I4 缺连接/速率/积压/消息历史总量限制；I5 PSK 防 MITM 文案漏低熵前提；I6 防重放竞态与未处理控制帧异常。 |

平均分：`(4 + 3 + 3 + 3 + 4 + 2) / 6 = 3.17`。分数反映完成度，不抵消 P0 安全缺陷。

## 独立实跑证据

原有命令 `bash /home/ubuntu/cipherpeer/verify.sh` 在本轮审计完整输出 `ALL CIPHERPEER VERIFICATION CHECKS PASSED (EXIT 0)`：7/7 Vitest，通过真实 WebRTC、双向中文消息、盲中继、篡改/顺序重放、顺序与近同时 Rekey、XSS、清屏和存储检查。正常流程 console/pageerror 为零。原始输出保存在 `/tmp/cipherpeer_verify_audit.log`。

新增可执行文件：`/home/ubuntu/cipherpeer/tests/adversarial_probe.py`。复跑命令：

```bash
cd /home/ubuntu/cipherpeer
./tests/adversarial_probe.py
# 或 python3 tests/adversarial_probe.py http://127.0.0.1:3000
```

依赖为项目自带 Node `ws`、已安装 Python Playwright 和 `/usr/bin/chromium`。脚本对每项打印 PASS/FAIL，全部安全断言成立时退出 0，发现缺陷退出 1，Harness 故障退出 2；最终执行 **18 项、9 PASS / 9 FAIL、exit 1**。连接与 browser contexts 最终关闭。原始输出：`/tmp/cipherpeer_adversarial_audit.log`。

| Probe | 结果 | 实际证据 |
|---|---|---|
| A01：40000B WS frame | PASS | 关闭码 **1009**；不是服务端自定义 PAYLOAD_TOO_LARGE，但拒绝有效。 |
| A02：binary JSON join | FAIL | 服务端接受 binary join；与设计文档“binary frames rejected”不符。单独看不是明文泄漏。 |
| A03：连续 100 个 malformed JSON | PASS | 100 个错误均有处理，服务未崩溃；该有限探针没有证明 rate limit。 |
| A04：真实非 ASCII Origin | PASS | `http://évil.example` 得 HTTP **403**。旧 U7 实际只用 `not-a-valid-url`，本项补上真实非 ASCII。 |
| A05：Origin + forged X-Forwarded-Host | FAIL | `Origin:https://evil.example` 与同名代理头组合被接受。原始客户端可伪造；普通网页 JS 不能设置该头，因此本项证明代理信任边界缺陷，不直接宣称浏览器 CSWSH 已成功。 |
| A06：同房 rejoin 与退出后重入 | PASS | 双人房允许成员 rejoin；两人退出后 fresh join 的 peerCount=1，没有观察到残留成员。 |
| B01：65B、0x04 开头的 off-curve (0,0) join | FAIL | 服务端返回 **joined**；正常接收者 `pageerror=对端 ECDH P-256 公钥点无效`，留在等待卡。WebCrypto 正确拒绝点，不存在已证实的 invalid-curve 密钥提取。 |
| B02：轮换期间 off-curve ACK | FAIL | 同样 `pageerror`；按钮永久显示 **正在协商新密钥...**、disabled=true，未恢复。 |
| B03：直接突发 20 份相同密文 | PASS | 本轮无延迟调度显示 1 次；不据此否认竞态。 |
| B10：真实 decrypt 增加 100ms scheduling delay | FAIL | **同一个 authenticated envelope 显示 20 次**。仅包装真实 `crypto.subtle.decrypt` 增加异步等待，无伪造 decrypt 结果；是调度 fault injection，非自然网络延迟实测。 |
| B04：rekey_propose epoch 99/1 | PASS | 客户端忽略 99；服务端拒绝 1；当前指纹不变、无 pageerror。 |
| B05：`#room=%E0%A4%A` | PASS | 无崩溃，URL 清除，输入保留 3 个替代/残余字符；没有自动入房。 |
| B06：100KB Fragment | PASS | 无崩溃、URL 清除；完整 100000 字符进入状态，证明仍无长度上限。 |
| B07：390px 工作区 | PASS | 等待/聊天/审计 Tab 操作成功，无 root 横向溢出。没有测试手机软键盘或屏幕阅读器。 |
| B08：HTTP 安全 Header | FAIL | 缺 `X-Content-Type-Options`、HTTP `Referrer-Policy`、CSP；`client/index.html` 有 meta no-referrer，页面 Referrer 保护已存在。 |
| B09：残留 auth endpoint | FAIL | `/api/trpc/auth.me` **200**，返回 null；`/api/oauth/callback` **400**，说明仍注册。没有从本次响应发现私钥或聊天泄漏。 |
| B11：接收 5000B authenticated plaintext | FAIL | 使用真实 Key/GCM 手工构造绕过发送端 UI 限制，Relay 后正常显示 5000B；接收端未落实 4096B 契约。 |
| B12：低熵 roomCode 离线字典 | FAIL | UI 接受 **0042**；仅用路由 Hash 在 **43 次**真实 SHA-256 尝试内恢复。攻击条件是服务端/监听方已经拿到 roomHash，无需在线试错。 |

探针结束后 `/api/health` 仍返回 `status:ok`。不存在“攻击令服务整体崩溃”的实证。

## 优先缺陷清单

### P0 (Must Fix)

1. **接收状态串行化，保证防重放原子性。** `useCipherSession.ts:254–268` 在 await 前读取 `lastRecvSeqRef`，多个 handler 均可通过检查；`ws.onmessage:667–777` 与 `dc.onmessage:449–457` 没有 queue。B10 显示 20 次同一消息。应按 Session/Epoch 串行处理，认证成功后提交 sequence；不能先提交未认证 sequence。附加 Session generation guard，避免 wipe/离开后旧异步操作写回状态。
2. **无效握手/Rekey 的错误必须有界恢复。** `server/signaling.ts:77–86` 只检长度/首字节，仍向浏览器转发 off-curve 点。`crypto.ts:177–198` 虽正确拒绝，但 Hook 中 initial handshake/rekey await 未捕获；`399–414` 在 derive 成功前清 Pending，`868–882` 设置轮换中而没有失败/timeout 清理。B01/B02 已复现未处理异常和 stuck UI。使用真实曲线校验、先验证后状态提交、统一 catch/finally 与轮换 timeout，失败后允许继续旧会话或明确安全关闭并重新加入。

### P1 (High-Value Fix in 10-15m)

3. **明确 PSK 的熵前提。** `crypto.ts:144–149` 与 `LobbyView.tsx:188` 接受任意 4 字符；路由 Hash 是廉价离线猜测 oracle。B12 成功恢复口令。默认强制生成随机码，或对自定义口令强提醒/限制，并把 `AuditPanel.tsx:382–383` “替换公钥也无法解开”改为“高熵秘密未泄漏且 JS 完整时”。Safety Number 必须从独立信道核对，不能把手动标记当认证证据。
4. **统一接收/发送/信令 byte bounds。** `crypto.ts:501–528` 没有 ct 上限或解密后 4096B 检查；服务器 `signaling.ts:122–123` 允许 Base64 16384 字符，B11 成功。Fragment/input 也无 roomCode byte cap（B06）。先限原始帧与字段，再 decode/derive；按 UTF-8 bytes 拒绝接收超限正文。
5. **固定 Origin allowlist 与可信代理约定。** `signaling.ts:60–74` 将未经信任确认的 X-Forwarded-Host/X-Original-Host 纳入允许集合，A05 绕过。由部署配置确定 public origins；只有可信 proxy 注入并覆盖的头才可参与校验。缺 Origin 的 CLI 访问仍是有意开放的接口，不应描述为身份授权。
6. **最低资源预算。** `rooms`/`wss.clients` 无全局/IP 额度、heartbeat 或空闲 TTL；`sendJson:129–132` 不检查 bufferedAmount；`appendMessage:143–152` 无限增长，ICE queue `763` 无限 push。加入速率桶、连接/待入房 TTL、缓冲超限断开、历史/告警 ring buffer。A03 仅确认小规模畸形输入不会 crash，资源耗尽属于源码确认风险，未做破坏性压力测量。
7. **缩减实际暴露面与纠正文档。** `_core/index.ts:17–18` 为无文件上传聊天保留 50MB body parser，`25–33` 注册 OAuth/tRPC；B09 证明不是只躺在磁盘的 starter。禁用无关 routes/body parser；binary 帧用 `isBinary` 明确拒绝，或改成文档认可的传输。`DESIGN_AND_DECISIONS.md:11,57` 的“零 sessionStorage/Cookie、binary rejected”与 `main.tsx:52–59` 的 auth fallback、实际 binary 接受不一致；当前正常聊天存储确实为空，不能把未调用 starter 误报为已泄漏聊天。
8. **安全 Header 与状态文案。** 补 nosniff、HTTP Referrer-Policy、按实际域名配置 CSP；允许 iframe preview 时不能盲加 DENY。Relay 开关应说明“无法收回此前 P2P 信令已披露的 IP”（`ChatWorkspace.tsx:145`、`AuditPanel.tsx:186`）。P2P 抓包计数取当前 80 条缓存（Hook `675–676,1052–1054`），不能声称累计完整；`AuditPanel:144` 的固定“0 条”在先 Relay 后 P2P 的历史场景会与累计流量矛盾。每条宜按期间与传输方式表述。

这些 P1 是各自可切小的高价值修改，不建议将全部塞进同一个 15 分钟补丁。

### P2 (Defer to Known Limitations)

9. **完整认证 Rekey / key confirmation / Ratchet。** 当前控制帧没有旧方向 Key 的 MAC，恶意信令可替换公钥或触发有效 nextEpoch 重协商，导致双方代际分叉/可用性破坏；这属于源码设计风险，本轮未完整模拟被接管的信令服务。随后应设计认证 transcript、ACK commit 和超时 rollback；若短期不实现，明确“Rekey 控制信令不抗主动篡改”。暂不宣称完整 Signal 级 PFS/PCS。
10. **端点和元数据边界。** JS GC 不确定擦除、扩展/恶意端点可读 DOM、接收者主动截图、剪贴板残留、Web JS 供应链信任、IP/时间/长度暴露不能由此演示消除。Google Fonts 外域请求（`client/index.html`）与公共 STUN（Hook `63–67`）应列在元数据依赖中；可延后自托管字体、padding、Auto-Burn、TURN/Tor。
11. **清理未路由 starter 与可访问性。** 删除未用 ComponentShowcase、AIChatBox/Map/Dashboard 及相关依赖，改进低对比小字、按钮 aria-label、IME Enter composition guard（`ChatWorkspace.tsx:126–130`），补软键盘/背景恢复和低网速 UI 测试。无证据表明这些未路由组件已将聊天发送给 AI 或地图服务。

## 面试官的五个追问

1. **你如何让防重放状态原子提交？** B10 为什么能展示 20 次？请画 queue/Session generation 的状态图，并说明 authenticate 失败、乱序、P2P/Relay 切换和 Panic Wipe 如何交互。
2. **Rekey 的 commit point 到底在哪里？** 如果 ACK 是无效曲线点、丢失、重复或双方同时发起，哪些旧 Key 可继续使用？如何避免 pending 被先清掉、按钮永远禁用，以及只更新一端 Epoch？
3. **PSK 抗恶意信令服务的具体前提是什么？** 服务端拿到 roomHash 后 43 次就猜出 0042；为什么你的 MITM 测试只让 Mallory 使用固定错误猜测？默认策略、弱口令 UX 和线下 Safety Number 怎样分工？
4. **“零知识、零持久化、0 条经过服务端”各自覆盖哪些数据和时间段？** 为何仍注册 OAuth、50MB parser 和 auth Session fallback？先直连后 Relay 能收回 IP 吗？80 条 wiretap 缓存能证明什么、不能证明什么？
5. **如果只剩 15 分钟，你删什么、修什么？** 请给出连接额度、速率、bufferedAmount、ICE queue、聊天历史的具体预算，并解释为何把复杂 Rekey 纳入 P0，却没有先做 timeout 和接收大小限制。

## 6. Delta Re-Verify 独立增量复核结果

复核日期：2026-12-28。本轮为约两分钟的独立轻量增量复核，仅追加本节，未修改生产代码、测试脚本或初评正文。核销依据为当前源码与亲自执行的验收，不将有限探针通过解释为全面安全证明。

### 实跑与测试完整性

在 `/home/ubuntu/cipherpeer` 亲自执行 `bash /home/ubuntu/cipherpeer/verify.sh`，真实退出码 **0**。TypeScript 静态检查通过、Vitest **7/7**、真实双浏览器 P2P/Relay/篡改/重放/顺序及并发 Rekey/清屏/移动端 E2E 通过，正常 E2E console errors 为 0；独立攻击探针 **18 PASS / 0 FAIL**；HTTP health 与服务端日志标记检查通过。完整输出保存于 `/tmp/cipherpeer-delta-verify.log`。

已逐项阅读 `tests/adversarial_probe.py`：18 项全部仍执行，B10 仍包装真实 WebCrypto decrypt 增加 100ms 等待、突发发送同一认证密文 20 次并断言只展示一次；B01/B02 仍断言无 pageerror、非法公钥被拒绝和按钮恢复；B11 仍用真实 AES-GCM 手工构造 5000B 明文绕过发送 UI；B12 仍对 `0042` 执行真实离线字典与 UI 检查。异常仍记 FAIL，任一失败返回 1，Harness 故障返回 2，verify.sh 的 `set -euo pipefail` 未绕过失败。当前断言与初评报告、原始 `/tmp/cipherpeer_adversarial_audit.log` 的失败消息一致，未观察到删除或弱化断言。**证据限制：探针未纳入 Git，未发现原始副本/哈希，因此只能确认当前语义完整，不能独立证明与初评版本逐字节相同。** 当前 SHA-256：`ff7c6ad7cf26b3ece3517adb15cf66171ecdcce0cc772af59a2c088d65b80024`。

### 核销清单

原始六项 P1 中，A02 与 B09 同属“缩减暴露面”；“最低资源预算”没有独立 B 编号，以下仍单独核销，避免漏项。

| 原始优先级 / 对应探针 | 状态 | 根因核查与实跑证据 |
|---|---|---|
| P0：B10 防重放原子性 | **CLOSED** | Hook 的 P2P/Relay 收包统一进入 `recvQueueRef`；认证解密完成后才提交 sequence，await 后复查 Session generation 与 Epoch；wipe/断线递增 generation。B03、B10 均 PASS，真实 decrypt 延迟下 20 份相同密文只展示 1 次。未额外执行延迟中 wipe 的专项探针。 |
| P0：B01/B02 非法握手与 Rekey 恢复 | **CLOSED** | 服务端用 Node WebCrypto importKey 验证真实 P-256 点，在加入/转发前拒绝；Hook 初始握手、提案、ACK 捕获异常，derive 成功后才提交 Key Bundle/Pending，有 6000ms timeout 与 rollback。B01 非法点返回 error 且无 pageerror，B02 无 pageerror、按钮恢复；正常和并发 Rekey E2E 通过。超时分支源码已确认，本轮未专门等待丢失 ACK。 |
| P1：B12 PSK 熵前提 | **PARTIAL** | B12 PASS：`0042` 不可入房；最短 12 字符、随机生成入口与独立信道/高熵/前端完整性文案已落实。但自定义口令仍仅检查长度，`AAAAAAAAAAAA` 等低熵字符串仍满足规则；“强制 ≥12 字符以防离线字典”的提示把长度当成熵，缺针对自定义弱口令的明确风险确认。不能核销整个低熵根因。 |
| P1：B11 统一 byte bounds（含 B06） | **PARTIAL** | B11 PASS，5000B 认证正文不展示；共享 4096B 正文、4112B 密文与 Base64 限额，服务器先限字段再解码，客户端解密后验证正文 bytes；B06 的 100KB fragment 仅留下 128 字符。但客户端 `decryptEnvelope` 在 Base64 解码后才检查密文字节，DataChannel `JSON.parse` 前无原始帧限长；roomCode 为 UTF-16 长度上限而非 UTF-8 byte cap。因此完整的“先限原始帧/字段，再 decode/derive”契约尚未闭环。 |
| P1：A05 Origin 与可信代理 | **PARTIAL** | A04/A05 均 HTTP 403，已完全移除 X-Forwarded-Host/X-Original-Host 信任。但 `TRUSTED_ORIGINS` 匹配失败后仍回退 `Origin.host === req.headers.host`，不是部署固定 allowlist；配置 allowlist 时也未排除 Host 回退。原始伪造代理头案例关闭，固定部署信任边界尚未完全实现。缺 Origin 的 CLI 仍有意允许，并不提供身份认证。 |
| P1：最低资源预算（A03 辅助证据） | **PARTIAL** | 源码有 500 房间/1000 连接、每连接 5 秒 200 帧、256KB 发送积压阈值、300 条消息/告警 ring buffer、64 条 ICE queue、80 条抓包缓存。A03 100 帧不崩溃 PASS，但不证明限流。无 per-IP 额度、heartbeat、待入房/空闲 TTL；速率检查位于 Promise 入队后的 processMessage 内，入队本身无长度预算，binary 分支还在速率计数前返回。本轮未做破坏性压力测试，不能核销资源耗尽风险。 |
| P1：A02/B09 缩减暴露面 | **CLOSED** | A02 binary JSON 被明确拒绝；B09 两条 OAuth/tRPC 路由均 404；server 不再注册无关 auth routes，body parser 从 50MB 降至 64KB；main.tsx 仅挂载 App，无 auth/tRPC fallback。7 个现有单测与全套 E2E 通过。磁盘上的未路由 starter 仍按 P2 归档。 |
| P1：B08 Header 与状态文案 | **CLOSED** | B08 三个 HTTP 安全 Header 检查 PASS；源码有 nosniff/no-referrer/CSP/Permissions-Policy，保留 iframe preview。Relay 文案说明无法收回此前披露的 IP；独立累计计数不再依赖 80 条缓存，AuditPanel 明确当前阶段/累计数/最近事件。CSP 为开发兼容策略，仍含 unsafe-inline/unsafe-eval 与宽泛 ws:/wss:，生产收紧应归档，不能称为严格生产 CSP。 |

合计：**2/2 P0 CLOSED；6 项 P1 中 2 CLOSED、4 PARTIAL、0 OPEN。** 所有指定探针 B10、B01/B02、B12、B11、A05、A02、B09、B08 均实跑 PASS；探针关闭与整项根因关闭明确区分。

### Before → After 六维复评分数

沿用初评 1–5 分尺度，不因测试全绿自动给满分；本轮没有新增视觉全面评测或补造人类 Gate 记录。

| 维度 | 初评分 | 复评分 | 变化量 | 简要依据 |
|---|---:|---:|---:|---|
| 1. Product Aesthetics & Interaction Judgment | 4 | 4 | 0 | 390px 交互回归通过；复制/遮罩/清屏已有 aria-label，信息层级与小字问题仍保留。 |
| 2. Engineering Implementation & Debugging | 3 | 4 | +1 | 防重放竞态、非法点异常恢复真实修复；完整 6 阶段验收及 18 项攻击回归通过，无关 auth 栈已脱离入口。 |
| 3. Technical Design & Architecture | 3 | 3 | 0 | 队列、generation guard 和先验证后提交提高可靠性；大型 Hook、未认证 Rekey 控制信令与缺 key confirmation 仍构成架构扣分。 |
| 4. AI-Assisted Development & Efficiency | 3 | 3 | 0 | 本轮修复有针对性，但无新增可核实 Gate 1 人类选择/override、Gate 2 批评记录，未路由 starter 尚存。 |
| 5. Time Planning, Prioritization & Scope Control | 4 | 4 | 0 | 聚焦 P0/P1 并形成可复现闭环；未补分钟级执行账本，部分安全边界仍未闭环。 |
| 6. Edge Cases, Security, Privacy & Product Boundaries | 2 | 3 | +1 | 原始 9 个失败探针全部转 PASS，异常恢复与上限显著改善；熵、固定 Origin、解码前预算及空闲/入队资源限制尚不足。 |
| **总均分** | **3.17 / 5** | **3.50 / 5** | **+0.33** | 初评总分 19/6，复评总分 21/6；四舍五入至两位。 |

### 冻结结论与 P2 归档建议

**两项 P0 已解除，自动化回归达到全绿；可以冻结为附带明确限制的演示原型，但尚不达到无保留的安全生产交付冻结标准。** 若本轮交付要求全部原始 P1 核销，则不通过；四项 PARTIAL 不应仅因对应探针 PASS 被降为已解决。应由人类明确接受剩余风险或完成补丁后再做针对性复验。

保留原始三项 P2：① 认证 Rekey transcript、key confirmation、ACK commit/rollback 与 Ratchet，明确不抗主动控制信令篡改、不宣称 Signal 级 PCS；② 端点/GC/剪贴板/截图/JS 供应链及 IP、时间、长度元数据，记录 Google Fonts 与公共 STUN 依赖；③ 未用 starter/依赖清理、低对比小字、IME composition guard 与软键盘/后台恢复/低网速专项测试。生产 CSP 收紧亦记入部署限制。原始 P2 不因本轮全绿自动核销。

---

## 7. Known Limitations（冻结期明确归档与诚实披露）
1. **Rekey 协议与后向安全边界（P2-1，已按 Option B Final 更新）**：会话层已拆分为 `sessionPrimitives.ts`（`172` 行）、`rekeyCoordinator.ts`（`378` 行）与 `sessionEngine.ts`（`693` 行，`useCipherSession.ts` `99` 行），实现双端暂存提交、幂等 `rekey_confirm` 重传、`rekey_committed` 回执、首条新代际 AEAD 隐式提交及有界单次 `maybeHealLaggingPeer` 迟滞回执修复，并经 5 场景控制器丢包测试与真实本地 TCP WebSocket 丢包代理集成测试验证；诚实保留经典两军问题永久黑洞边界与未实现逐条消息级 Signal Double Ratchet（不宣称 Signal 级 PCS）。
2. **慢 KDF 选型、部署配置与端点/元数据边界（P2-2，已按 Option B Final 更新）**：已接入浏览器原生 Web Crypto `PBKDF2-SHA-256`（10k 路由哈希 + 100k HKDF PSK，后者已由零共享代码原生 `node:crypto` `pbkdf2Sync` + `hkdfSync` + `createDecipheriv("aes-256-gcm")` 交叉验真）；已移除第三方 Google Fonts 外链与运行时内联样式注入，生产 `dist/index.js` 在真实 Chromium 浏览器中以纯 `'self'` CSP（`script-src 'self'; style-src 'self'; font-src 'self'; connect-src 'self'`）加载并验证 0 次 `securitypolicyviolation`；仍诚实保留 PBKDF2 非内存困难型 Argon2id、生产部署须显式配置 `TRUSTED_ORIGINS`/`CIPHERPEER_ALLOWED_ORIGINS`、WebRTC 直连依赖公共 STUN（关闭直连则纯走盲中继）、以及无法对抗端点恶意软件、JS 供应链篡改或盲中继 IP/时间/长度元数据观测等客观边界。
3. **生产压测与移动端真机专项（P2-3，已按 Option B Final 更新）**：已清理 40+ 未使用模板文件、29 个无关依赖包与无用 `sonner` 运行时注入（生产 JS 缩减至 `391.98 kB`）；全站（移动端 Lobby + 工作区 + 4 个审计标签）已通过严格 `<12px` 全 DOM 扫描、自动化 W3C WCAG AA（`>=4.5:1`，原生 Canvas 解析 `oklch()` 与透明叠加）对比度检测、ARIA 语义（`log`/`alert`/`status`/`tablist`/`tab`/`tabpanel`）与真实键盘 `Tab` + `Enter` 状态切换（`待核验 → 已核验`）E2E；仍诚实保留高并发分布式压测、真机移动端软键盘以及真实屏幕阅读器朗读专项未覆盖边界。

---

## SOP Retro
- **Keep**: 双专家透镜前置加固（`roomCode` 混入 HKDF、`pkLow` 规范定序与诚实抓包）叠加门禁 3 独立可执行探针（`tests/adversarial_probe.py`）永久并入 `verify.sh`，一次性暴露并闭环了并发 `await` 重放竞态与非法曲线点 Rekey 死锁两个高危真实缺陷。
- **Fix**: 初版在单次开发冲刺中未及时剥离 Webdev 模板自带的 OAuth/tRPC 路由与 `50mb` JSON 限额，且 `server/signaling.ts` 的边缘拦截未同步通知待确认 Rekey 的对端，导致 B02 首跑延迟回滚。
- **Next Rule**: 任何零账号/零数据库安全原型在初始化后 5 分钟内必须先做“模板路由减法 + HTTP 安全头 + `express.json` 紧缩”，并把“单连接 Promise 串行化队列 + 曲线点真 `importKey` 校验 + 探针脚本纳入 Git 基线”列为编码默认模板。

## 8. Delta Re-Verify Round 2 独立增量复核结果

复核日期：2026-12-28。独立轻量增量复核，读取第 6、7 节并对照 `git diff 36f0585`、两个新增模块与新增单测；仅追加本节，未修改生产代码或测试脚本。原四项 PARTIAL 为 B12、B11（含 Fragment byte cap）、A05 与最低资源预算；另核查 D3 认证 Rekey/模块拆分及 D1 IME/探针完整性。结论以实际代码与执行输出为准，不采信开发文档自行宣称的全部核销。

### 8.1 真实验收与完整性证据

亲自在 `/home/ubuntu/cipherpeer` 执行 `bash verify.sh`，完整输出保存于 `/tmp/cipherpeer-r2-verify.log`，退出码 **0**。TypeScript 通过；Vitest **11/11 PASS**（原 7 项加 4 项第二轮专测）；HTTP readiness、安全 Header、移除 auth surface 与 route manifest 通过；真实双浏览器 P2P/盲中继、中文消息、密文/AAD 篡改、重放、顺序/并发 Rekey、清屏及移动端 E2E 通过，console errors 为 0；独立攻击探针 **18 PASS / 0 FAIL**；服务日志零明文检查通过。最终输出为 `ALL 6 CIPHERPEER VERIFICATION STAGES PASSED (EXIT 0)`。A03 仍明确提示其 100 帧探针不证明限流，新单测另行直接证明 `RATE_LIMITED`。

`git ls-tree 36f0585 tests/adversarial_probe.py` 确认探针已纳入基线（100755）；`git diff 36f0585 -- tests/adversarial_probe.py` 为空。基线 blob 与当前 `git hash-object` 均为 **`6b12e09c940228ab8cc33e1f1aedb36976adfd34`**，本轮可独立证明逐字节零修改，弥补第 6 节证据限制。

### 8.2 五项必修项核销表

| 必修项 | 状态 | 具体代码与真实运行证据 |
|---|---|---|
| B12：低熵口令防护 | **CLOSED** | `crypto.ts:evaluateRoomCodeEntropy/assertValidRoomCode` 真正计算字符类别、独立字符数、香农熵并检查递增/递减及键盘连续序列；至少 12 code points、独立字符 ≥6，三类字符需 ≥36 bits，或两类且 ≥8 独立字符、≥42 bits。`LobbyView.tsx:147–162,198–202` 使用同一校验、UTF-8 截断、实时原因及禁用入房按钮，已不再以长度保证抗字典攻击。`server/signaling.ts:KNOWN_WEAK_ROOM_CODES/WEAK_ROOM_HASH_DENYLIST` 对已知弱口令的带协议前缀 SHA-256 路由 hash 拒绝入房，不上传原始口令。新增 B12 单测实际拒绝 `AAAAAAAAAAAA`、`123456789012`、逆序、重复双字符和键盘序列，验证随机口令通过、服务端弱 hash 拒绝；本轮 11/11 与 B12 探针 PASS。香农经验估计与有限黑名单不是未知人工口令真实熵的证明，慢 KDF/离线字典风险仍需诚实披露。 |
| B11：解码前预算与精确 UTF-8 cap | **CLOSED** | `sessionTransport.ts:parseDataChannelFrame` 先判断文本并计算 UTF-8 bytes，0 或 >16384B 拒绝，之后才 `JSON.parse`；实际 `RtcTransportController.bindDataChannel` 的 `dc.onmessage` 调用该函数。`crypto.ts:decryptEnvelope` 在 `base64ToBytes` 前验证 IV ≤20 字符、ct ≤共享 Base64 预算，解密后仍限制正文 ≤4096B。`assertValidRoomCode/deriveRoomHash` 使用精确 ≤128 UTF-8 bytes；`LobbyView.tsx:147` 与 Hook `200–213` 的 `#room=` 导入调用 `truncateUtf8Bytes` 并清 URL。新增专测以非法 oversized Base64 返回 `MESSAGE_TOO_LARGE` 而非解码异常、>16384B 畸形 JSON 在解析前拒绝、43 个汉字（129B）拒绝并验证截断 ≤128B；B06/B11 实跑 PASS。未新增恰好 16384B/128B 全边界组合测试，代码比较符明确允许等号。 |
| A05：固定部署 Origin allowlist | **PARTIAL** | 合法非空 `allowedOrigins` 或合法环境配置解析为 Set 后，`server/signaling.ts:94–127,151–157` 只查 allowlist，确实禁用 Host 回退；不信任代理头。新增专测验证匹配 Host 但未列入白名单返回 403，列入白名单 Origin 可连接；原未配置模式跨域拒绝测试及 A04/A05 探针也 PASS。但 `parseConfiguredOriginAllowlist` 最终返回 `normalized.size > 0 ? normalized : null`：配置存在但全部非法（例如 `allowedOrigins: ["not-a-url"]`、环境值 `not-a-url`）时返回 null，升级函数又启用 Host 回退，违背“配置时严格禁用回退”的 fail-closed 要求。空显式数组也视作未配置，空 `TRUSTED_ORIGINS` 会遮蔽第二环境变量。新增测试未覆盖非法/空配置，未配置模式同 Host 正向允许亦没有明确专测；不能认定完整双模式边界已覆盖。此残留由源码直接确认，非本轮额外运行的攻击断言。无 Origin 仍无条件允许，注释所称仅 loopback 未落实，不可把 Origin 校验描述为身份授权。 |
| 最低资源预算与限流实证 | **CLOSED** | `server/signaling.ts:715–743` 在 Promise `.then` 入队前同步计数全部帧（含 binary），150/5s 与队列深度 128 有界；原 500 房间/1000 连接、256KB 积压及客户端 ring buffer/ICE 上限仍在。`onUpgrade` 使用真实 socket IP 计数、超额 HTTP 429，close/error 幂等释放；`shared/protocol.ts` 默认每 IP 32、heartbeat 30000ms、room TTL 15min。heartbeat 发送 ping、pong 更新存活、未响应 terminate；TTL sweep 删除空闲/等待房间并关闭成员。新增单测用每窗 6 帧预算，真实发送 4 binary + 6 text 并断言收到 `RATE_LIMITED`，第三个同 IP 连接期望 429，120ms TTL 后断言房间归零，全部实跑 PASS。未专跑 30s 丢失 pong；该分支仅源码验证。HTTP 拒绝测试的 `error => resolve` 分支较宽松，后续宜要求明确 unexpected-response；不能据有限测试声称抗所有 DoS。 |
| D3 架构与 D1 细节 | **CLOSED** | `crypto.ts:deriveSessionKeys` 用当前 ECDH/HKDF 基材、方向与 Epoch 独立 info 派生非导出 HMAC-SHA-256 sign/verify Key。`rekeyProtocol.ts` 认证 transcript 绑定 kind、roomHash、currentEpoch、targetEpoch、senderDir、nextPubKeyB64，先验 MAC 后 derive；提案及 ACK 均使用当前活跃会话 Key 签名。新增 D3 单测实际拒绝公钥替换、未签名提案和 ACK 替换（`TAMPER_DETECTED`），合法 ACK 后双方 Epoch 2 Safety Number 一致；真实顺序/并发 Rekey E2E PASS。Hook `164–198,326–400,660` 真正接入独立 `RtcTransportController` 和 rekey 解析/签名函数，不是仅添加空模块；`ChatWorkspace.tsx:126–129` 已有 `!e.nativeEvent.isComposing`。探针基线 blob 与当前完全一致（见 8.1）。实际 Hook 为 **865 行**，并非 `TEST_AND_DEBUG.md` 所称约 550 行；仍有状态编排规模、丢 ACK 双端提交及显式 key confirmation 风险，完整 Ratchet/PCS 不属于本项核销范围。 |

合计：**4 CLOSED / 1 PARTIAL / 0 OPEN**。原两项 P0 与第一轮已关闭 P1 未观察到回归。新增模块当前为 Git untracked；冻结归档须将它们一并纳入交付，避免仅提交 tracked diff 导致缺模块。

### 8.3 六维复评演进（Initial → Round 1 → Round 2）

沿用原 1–5 整数评分，不因全绿自动满分；未新增全面视觉评估或补造人类 Gate 记录。

| 维度 | Initial | Round 1 | Round 2 | 客观依据 |
|---|---:|---:|---:|---|
| D1 产品美学与交互判断 | 4 | 4 | **4** | 390px E2E 与现有无障碍按钮回归通过；口令即时校验及 IME 守卫已落实。密集小字、软键盘/后台恢复与完整可访问性专项仍未覆盖。 |
| D2 工程实现与调试 | 3 | 4 | **4** | 11 单测、18 攻击探针及完整六阶段实际通过，探针零修改可证明；新增专项有真实 HMAC/限流/TTL 证据。拒绝测试 error 兜底较宽，行数文档不准确，不升 5。 |
| D3 技术设计与架构 | 3 | 3 | **4** | 活跃会话 HKDF 派生方向 HMAC Key，认证 transcript 与篡改拒绝已落地；真实拆出协议/RTC 控制模块。Hook 仍 865 行，未完成显式 Key Confirmation、丢 ACK 双端 commit 证明或 Ratchet。 |
| D4 AI 辅助开发与效率 | 3 | 3 | **3** | 精准增量与可重复验收有效；仅摘要式 human-approved 声明不补足原始用户选择/override、Gate 2 批评记录，未路由 starter 仍存。 |
| D5 时间规划与范围控制 | 4 | 4 | **4** | 聚焦四项残留与架构拆分，核心闭环无回归；没有新增分钟级执行账本，仍须将剩余配置风险与 P2 明确冻结。 |
| D6 边界、安全、隐私与产品限制 | 2 | 3 | **3** | 熵、解码前预算、UTF-8 cap 与资源额度明显加强；但已配置非法 allowlist 会 fail-open，是明确残留安全配置边界。第 7 节仍宣称 Rekey 未认证/不抗主动控制帧篡改，与新实现不一致，需要后续版本化说明而非据此满分。 |
| **总均分** | **3.17 / 5** | **3.50 / 5** | **3.67 / 5** | 总分分别 19/6、21/6、22/6，计算后四舍五入至两位；本轮相对 R1 +0.17。 |

### 8.4 最终冻结交付结论

**可冻结为附明确限制的演示原型，自动化回归通过；若冻结标准要求五项全部 CLOSED，则本轮仍不通过，不应宣称全部 P1 核销或无保留生产安全交付。** 唯一必修残留 A05 是已配置但无合法条目时重新启用 Host 回退，应在后续获准修复中 fail-closed 并增加非法/空配置与两模式明确单测；本轮按要求不改代码或测试。

保留端点/JS 供应链、GC/剪贴板/截图、元数据、生产 CSP、完整 Ratchet/PCS、显式 Key Confirmation 与丢 ACK 双端一致性、移动端专项和 starter 清理限制。第 7 节及调试文档关于 Rekey 认证、Hook 行数与“全部核销”的旧叙述，以本节实证为最新复核结论；前文按要求完整保留。此次冻结还须纳入两个未跟踪新增模块，报告追加不能替代代码交付归档。

## 9. Delta Re-Verify Final Closure（A05 收口核销）

复核日期：2026-12-28。本轮为独立轻量增量核销；验收与差异核查在约一分钟内完成，报告落盘使总耗时略超 90 秒目标。已阅读 `git diff 4c2b1cf` 中生产信令、测试及报告改动，并核对当前 Origin 实现；仅在报告末尾追加本节，保留前文，未修改任何生产代码或测试脚本。前文初评、R1、R2 结论为历史快照，本节为本次收口的最新结论。

### 9.1 亲自执行的验收与完整性

亲自在 `/home/ubuntu/cipherpeer` 执行 `bash /home/ubuntu/cipherpeer/verify.sh`，验收通过、退出码 **0**。真实输出包含 TypeScript 检查通过、Vitest **11/11 PASS**、HTTP readiness/安全 Header/移除 auth surface/route manifest 通过。双浏览器 P2P、盲中继、密文与 AAD 篡改、重放、顺序及并发 Rekey、清屏、移动端与零 console errors 检查均通过。独立攻击探针输出 **18 PASS / 0 FAIL**，A04/A05 均明确为 HTTP 403。服务日志零明文审计通过，末行是 `=== ALL 6 CIPHERPEER VERIFICATION STAGES PASSED (EXIT 0) ===`。完整实跑输出：`/tmp/cipherpeer-delta-verify.log`。

`git diff 36f0585 -- tests/adversarial_probe.py` 实际为空，独立攻击探针相对该基线未变更。当前 `git status --short` 只有报告、`server/cipherpeer.test.ts`、`server/signaling.ts` 三个修改项，没有第 8 节提及的未跟踪模块残留。

### 9.2 A05 与第 8 节残留项核销

| 收口项 | 状态 | 本次核查与实跑证据 |
|---|---|---|
| A05：显式空/全非法 allowlist fail-closed | **CLOSED** | `explicit !== undefined` 将 `[]` 视为已配置；配置全非法 URL 亦返回空 `Set`，而非 `null`。有 Origin 时只执行 `allowlist.has`，禁用 Host 回退。测试实际要求空与非法配置下同 Host Origin 均得到 `unexpected-response` HTTP 403。 |
| A05：环境变量不遮蔽与双模式边界 | **CLOSED** | 对两环境变量先 trim，只有非空 `TRUSTED_ORIGINS` 才优先，否则读取 `CIPHERPEER_ALLOWED_ORIGINS`。专测设置前者为空、后者为合法 Origin，验证同 Host 被 403 拒绝且配置 Origin 成功连接。未配置模式新增同 Host 正向连接；跨域及伪造代理头严格 403，代理头不参与信任。 |
| A05：已配置模式无 Origin 的 loopback-only | **CLOSED** | 实现直接读取 `req.socket.remoteAddress`，仅 `127.0.0.1`、`::1`、`::ffff:127.0.0.1` 放行；非 loopback 或未知地址拒绝，未配置模式维持 CLI 兼容。注释准确声明是浏览器 CSWSH 缓解而非身份认证。非 loopback 无 Origin 分支本轮为源码核查，未新增远端网络专项；空 Set 对 loopback 无 Origin 仍保留这项明确例外。 |
| HTTP 拒绝测试断言收紧 | **CLOSED** | 两个拒绝辅助函数均只在 `unexpected-response` 中严格断言指定 403/429；意外 open 主动 reject，未取得 HTTP 响应时 error 主动 reject，已移除原 `error => resolve` 假阳性兜底。11 项测试全通过，含真实第三连接 HTTP 429。 |
| 精确 16384B / 128B 等号边界 | **CLOSED** | 新增合法 JSON DataChannel 帧，实际编码 byteLength 等于 16384 后确认解析成功；新增 128B ASCII roomCode 经 `deriveRoomHash` 成功返回 64 字符 hash。原有超限与多字节 UTF-8 拒绝/截断测试保留。此为两项指定等号实证，非所有 UTF-8/字段边界组合穷举。 |
| heartbeat 无 pong 实测 | **CLOSED** | 专测以 70ms heartbeat 配置和真实 `WebSocket({ autoPong: false })` 建立连接并 join，先断言房间为 1，再等待实际 close 并断言房间为 0；本次整套单测通过，不再仅靠心跳源码推断。 |
| 第 7 节 Known Limitations 一致性 | **CLOSED** | 已改为披露 Round 2 方向隔离 HKDF/HMAC-SHA-256 Rekey transcript 认证及弱口令复杂度/序列/熵检查和弱 hash 黑名单，不再宣称控制帧完全未认证或仅限制口令长度。仍明确保留 post-ACK Key Confirmation、丢 ACK 双端一致性、Ratchet/PCS、慢 KDF、生产 CSP 与端点/元数据边界。 |

第 8 节唯一必修残留 **A05：PARTIAL → CLOSED**；该节其余四项保持 **CLOSED**，五项必修项最终为 **5 CLOSED / 0 PARTIAL / 0 OPEN**。第 8 节列出的测试精度、等号边界、心跳实测及第 7 节文档漂移均核销。原两项 P0 与已关闭 P1 在本次验收中无回归。

### 9.3 六维评分演进（Initial → R1 → R2 → Final Closure）

沿用原 1–5 整数评分。增量只提升有新证据的 D6；没有新增全面视觉评估、人类 Gate 记录或生产压力测试。

| 维度 | Initial | R1 | R2 | Final Closure | 最终依据与保留扣分 |
|---|---:|---:|---:|---:|---|
| D1 产品美学与交互判断 | 4 | 4 | 4 | **4** | 移动端回归通过；密集小字、软键盘/后台恢复和完整可访问性专项仍保留。 |
| D2 工程实现与调试 | 3 | 4 | 4 | **4** | 全六阶段通过，HTTP 拒绝断言收紧并增加边界及心跳实证；本轮范围不覆盖全面调试文档整理与生产压测。 |
| D3 技术设计与架构 | 3 | 3 | 4 | **4** | 认证 Rekey 与模块拆分成果保持；大型 Hook、显式 Key Confirmation 和丢 ACK 双端 commit 仍属限制。 |
| D4 AI 辅助开发与效率 | 3 | 3 | 3 | **3** | 精准补丁及探针基线完整；原始人类选择/override、Gate 2 批评记录与 starter 清理缺口未变。 |
| D5 时间规划与范围控制 | 4 | 4 | 4 | **4** | 聚焦指定残留并停止扩展；未补分钟级账本，P2 边界继续冻结归档。 |
| D6 边界、安全、隐私与产品限制 | 2 | 3 | 3 | **4** | A05 fail-closed、环境优先级、无 Origin loopback 边界落实；精确等号与无 pong 实测通过，Known Limitations 已更新。端点/供应链、PCS、慢 KDF 与生产 CSP 限制仍保留。 |
| **总均分** | **3.17 / 5** | **3.50 / 5** | **3.67 / 5** | **3.83 / 5** | 总分依次为 19/6、21/6、22/6、23/6，四舍五入两位；Final 相对 R2 增加 0.16（展示值之差）。 |

### 9.4 冻结结论

**本次 A05 收口验收通过，可冻结为附明确限制的演示原型；第 8 节五项必修项全部 CLOSED。** 本结论不升级为无保留生产安全交付。第 7 节仍列出的 P2、生产 CSP、慢 KDF、端点/JS 供应链及元数据、显式 Key Confirmation、丢 ACK 双端一致性和完整 Ratchet/PCS 限制继续有效；本轮结束，不扩展修改范围。

## 10. Option B 独立增量复核与最终六维复评

复核日期：2026-12-28。独立读取相对 `7d3456b` 的增量并亲自运行验证与构建；只追加本节，保留前文，未修改生产代码或测试脚本。核查执行在两分钟内完成，首次追加工具报错后改用 shell 追加，报告落盘略超时间盒。

### 10.1 实跑与完整性

`bash /home/ubuntu/cipherpeer/verify.sh` **退出 0**：TypeScript、Vitest **12/12**、HTTP readiness/安全头/无关路由移除、双浏览器六组 E2E（包括顺序与并发 Rekey、移动端、0 console errors）、独立攻击探针 **18 PASS / 0 FAIL**、服务日志零明文全部通过。真实末行 `ALL 6 CIPHERPEER VERIFICATION STAGES PASSED (EXIT 0)`，完整日志 `/tmp/optionb-verify.log`。A03 的 100 帧测试仍明确不证明限流。

`pnpm build` **退出 0**：Vite 转换 1790 modules，客户端及 esbuild 服务端构建成功，日志 `/tmp/optionb-build.log`。真实非致命提示为 `/api/platform/config.js` script 缺 `type="module"`，不能被 bundler 打包；输出仍含该静态文件。命令没有输出 `PROD_BUILD_OK`，文档该词只能作为成功摘要。

`git diff 36f0585 -- tests/adversarial_probe.py` 实际为空。追加前 `git diff --stat 7d3456b` 为 **60 files changed, 546 insertions(+), 8849 deletions(-)**，不包含未跟踪文件。`git status --short` 显示必需新模块 `client/src/lib/sessionEngine.ts`、`server/_core/securityHeaders.ts` 仍为 **??**；冻结交付须一并纳入，不能仅提交 tracked diff。

### 10.2 五维扣分核销表

| 维度 | 核销状态 | 真正关闭的扣分 | 诚实保留 |
|---|---|---|---|
| D4 脚手架与人类门禁留痕 | **PARTIAL；3→4** | `drizzle/`、AIChatBox/Map/DashboardLayout/ComponentShowcase、OAuth/tRPC/DB/AI 等 40+ 模板文件真实删除，`db:*` 脚本移除。设计第 5 节详细记录 Gate 1 四项 override、Gate 2 审阅、两轮分诊、A05 纠偏和 Option B 选择，比旧摘要有实质改善。 | `package.json` 仍含 AWS SDK、@trpc/*、drizzle-orm、mysql2、jose、drizzle-kit、@types/google.maps 等模板依赖。本评审没有原始人类会话，无法逐条证明回填的 Exact Human Decision；设计有连续两个第 5 节标题，不给满分。 |
| D5 时间规划与取舍 | **PARTIAL；4→4** | 第 6 节有计划/实际分钟表，明确 P0-first、padding/TTL 延后，账号、群聊、TURN、Ratchet 为 Non-Goals。 | 初始阶段预算合计 60 分钟，声明 65 分钟但未解释预留；实际时间为近似值且无起止凭据。R2/A05/Option B 合并约 28 分钟，预算只写 bounded，缺各轮硬上限，不能证明所有时间盒实际遵守。 |
| D6 KDF/CSP/Origin | **指定实现 CLOSED，整维保留；4→4** | 客户端原生 Web Crypto PBKDF2-SHA-256，路由常量 10,000、PSK 常量 100,000，后者混入 HKDF。单测以 Node PBKDF2 对路由 hash 交叉验证并排除旧 SHA。生产 CSP 无 unsafe-inline/unsafe-eval，开发保留 HMR，入口 `NODE_ENV !== development` 分流。active allowlist 下非 loopback 缺 Origin 单测返回 false。 | 服务端黑名单实际用 Node **pbkdf2Sync**，不是原生 Web Crypto。100k PSK 无独立固定向量/迭代观测测试；CSP 测试调用 builder，非生产浏览器专项；非 loopback 为构造 IncomingMessage 单测，非远端真实升级。connect-src 仍为宽泛 ws:/wss:；端点、供应链、元数据、非内存困难 KDF 和生产压测限制保留。 |
| D3 三阶段轮换与职责拆分 | **PARTIAL；4→4** | propose→ack（新代际 confirmMac）→confirm 真实实现；测试拒绝伪造 ACK confirmMac 和篡改 confirm，合法确认后 Safety Number 相同。Responder 暂存新代际并保留旧代际，6s timeout 回滚。实测 crypto 826、rekeyProtocol 445、sessionTransport 248、sessionEngine 901、Hook 99 行；Hook 只作 React 订阅、URL/可见性与 dispose 适配，controller React-free。 | **最终 confirm 丢失仍可能分叉**：sessionEngine:479–480 发起端 sendControlFrame 后立即 applyDerivedKeys，清 timer/pending 并提交 N+1；Responder 未收 confirm 超时保留 N。缺最终送达确认/重试或发起端回滚。现有测试没有丢 ACK/confirm 与实际 controller timeout 专项；901 行 controller 的框架解耦未消除所有复杂度。 |
| D1 核验条与排版 | **PARTIAL；4→4** | ChatWorkspace:342–365 主聊天区 `main-safety-strip` 展示 Epoch、Safety Number、核验开关；多个技术提示升级 text-xs/12px 与 #A5B4C6/#B1C0D2/#C2CEDB。390px 回归通过。 | ChatWorkspace 消息元信息/输入提示仍有 10px #6E7681；AuditPanel 抓包、攻击说明、计数与指纹仍有 10–11px。未新增完整视觉、对比度测量、屏幕阅读器或真机软键盘专项，不给满分。 |

**新增 P1：Rekey 最终确认丢失的双端一致性风险。** 此判断由上述源码提交路径确认，本轮未额外注入丢包。显式密钥确认真实加强认证，但最后一次发送不提供可靠双端 commit 证明；自动化全绿未覆盖此分支。本轮只记录，不修改实现。

### 10.3 文档零漂移

TEST_AND_DEBUG 第 7 节的真实模块行数、12 单测、18 探针、成功构建与 CSP 分流对应本次实证；ASSESSMENT_REPORT 第 7 节诚实披露模板依赖、端点/元数据与真机限制。但前者第 7.3 项宣称丢 ACK/**confirm** 自动回滚 preventing split-brain，设计第 4 节同样宣称 lost ACK/confirm zero split-brain，均超出实现。后者第 7.1 项的两阶段回滚描述应限定为 **Responder 暂存回滚；最终 confirm 丢失一致性未闭环**。因此不能核销“文档零漂移”，最新纠偏以本节为准，原文保留。12px 升级是部分技术文案改善，不是所有小字消失。人类审批和实际耗时账本已补记录，但缺原始会话与计时凭据。第 8/9 节旧限制为历史快照，不另算新缺陷。

### 10.4 六维完整演进

沿用历史 1–5 整数评分，不因测试全绿自动满分。

| 维度 | Initial | R1 | R2 | A05 Closure | **Option B Final** | 最终依据 |
|---|---:|---:|---:|---:|---:|---|
| D1 产品美学与交互判断 | 4 | 4 | 4 | 4 | **4** | 核验条改善，残余小字与可访问性专项保留。 |
| D2 工程实现与调试 | 3 | 4 | 4 | 4 | **4** | 六阶段与构建实跑成功；关键丢包分支缺测试，新模块待归档。 |
| D3 技术设计与架构 | 3 | 3 | 4 | 4 | **4** | Key Confirmation 与 React 解耦真实落地，最终确认丢失一致性未闭环。 |
| D4 AI 辅助开发与效率 | 3 | 3 | 3 | 3 | **4** | 实质模板减法与 Gate/纠偏账本支持提分；依赖残留与原始会话证据限制保留。 |
| D5 时间规划与范围控制 | 4 | 4 | 4 | 4 | **4** | 分钟账本与取舍明确，后续独立硬上限和实际计时凭据不足。 |
| D6 安全、边界、隐私与限制 | 2 | 3 | 3 | 4 | **4** | KDF/CSP/Origin 加强，协议丢包、生产与端点边界保留。 |
| **总分 / 均分** | **19 / 3.17** | **21 / 3.50** | **22 / 3.67** | **23 / 3.83** | **24 / 4.00** | 每列总分除以 6，四舍五入两位；Option B 精确增加 1/6，显示 +0.17。 |

最终 **4.00/5**，Option B 有真实收益，可作附明确限制的演示原型交付；不认定五维全部核销或无保留生产安全交付。交付须纳入两个 untracked 必需模块，由人类明确接受 Rekey 一致性风险；后续获准修复先补丢最终确认的真实失败测试，再设计恢复协议。

## SOP Retro
- **Keep**: 实跑六阶段与构建，攻击探针基线零改，只按新增证据提分。
- **Fix**: 对齐零分叉、人类审批与实际分钟强声明，清理残留依赖并归档必需模块。
- **Next Rule**: 多阶段密钥提交必须逐阶段注入丢失/延迟/重复帧，证明双方最终一致或可恢复后才声明 commit/rollback 闭环。

## 11. Option 1 最终工程收口独立复核与六维终评

复核日期：2026-12-28。独立对照 `57fe939` 核查，亲自实跑验收；只追加本节，未改生产代码或测试脚本。核查与验收在两分钟内完成；追加工具失败后改用 shell，报告落盘略超两分钟。历史各轮为当时快照，本节是当前结论。

### 11.1 实跑验收与完整性

亲自运行 `bash /home/ubuntu/cipherpeer/verify.sh`，真实退出码 **0**。日志 `/tmp/cipherpeer-option1-verify.log`，退出码 `/tmp/cipherpeer-option1-verify.rc`。完整六阶段通过：TypeScript、`pnpm build`、**14/14 Vitest**、HTTP readiness/路由检查、**六组真实双浏览器 E2E**、**18 PASS / 0 FAIL** 攻击探针和实际 managed `web.log` 零明文标记审计。末行为 `ALL 6 CIPHERPEER VERIFICATION STAGES PASSED (EXIT 0)`；顺序/并发 Rekey、390px 与零 console errors 均通过。

构建本次 Vite 690ms，服务端产物 32.6kb。非致命提示仍是 `/api/platform/config.js` script 无 `type="module"`；静态文件实际输出。`git diff 36f0585 -- tests/adversarial_probe.py` 亲自执行为空。两组件指定 `text-[10px]`/`text-[11px]`/`#6E7681`/`#8B949E` grep 无匹配，路径实际存在。当前无未跟踪必需模块；本轮工作树尚未提交，冻结需纳入全部改动与锁文件。

### 11.2 四项工程缺口逐条核销

| 工程缺口 | 状态与评分 | 源码和真实运行证据 | 固有上限 / 精度边界 |
|---|---|---|---|
| D3/D2：第 10 节最终 confirm 丢包 P1 | **指定工程项 CLOSED；D2 4→5，D3 保持 4** | shared 新增 `rekey_committed`、1200ms retry；signaling 校验/转发接入。rekeyProtocol v2 transcript 用 `stage=ack/confirm/committed` 域分离。发起端 ACK 后暂存 N+1、保留 N，定时幂等重传 confirm；响应端提交后发 committed，重复 confirm 验签并重发回执。发起端认证回执或首条 N+1 AEAD 后提交；pending/staged 超时清理并保留旧 Key。新增一个 Vitest 内五场景全部实跑：丢 ACK 双端退回 1；丢首 confirm 重传到 2；全丢 confirm 双端退回 1；丢首 committed 幂等恢复到 2；全丢 committed 由真实 AEAD 隐式提交到 2。 | 真实 `CipherSessionController`、ECDH/PBKDF2/HMAC/AES-GCM 与 timer，**零密码学/状态机 Mock**；transport sender 注入、直接控制帧交付、缩短 timer，是确定性丢包 harness，不是五场景真实网络丢包。永久丢全部 committed 且超时前无新 AEAD，发起端退 N、响应端已在 N+1，两军问题保留。 |
| D4：模板依赖卸载与时间戳账本 | **指定工程项 CLOSED；D4 保持 4** | `git diff 57fe939 -- package.json` 真实删除 AWS SDK、@trpc、drizzle-orm/drizzle-kit、mysql2、jose、@types/google.maps、streamdown/@streamdown 等；独立集合比较为 **29 个直接依赖删除**。构建/验收通过。设计 Git 索引 a19adb2、36f0585、4c2b1cf、7d3456b、57fe939 的时间与本人 `git log --format='%h %aI %cI %s'` 一致。 | Commit 时间为仓库事件，不是各轮劳动起止或原始人类 Gate 会话凭据；历史精确时间盒证明保留。 |
| D6：100k PSK、生产 HTTP CSP、connect-src | **指定工程项 CLOSED；D6 保持 4** | 100000 次浏览器 PBKDF2 与 Node pbkdf2Sync 比较；独立拼接 ECDH+Node PSK、排序公钥与 epoch salt，经 Node hkdfSync 生成 AES Key，成功解开 deriveSessionKeys 加密正文。生产 securityHeaders 真正 `connect-src 'self'`。测试真实 spawn `node dist/index.js` 且 NODE_ENV=production，临时端口实际 GET `/`、`/api/health` 均 200，CSP 无 unsafe-inline/unsafe-eval/ws:，本次通过。 | 独立的是 KDF/派生 Key 路径，AES 解密仍用 WebCrypto/项目 envelope helper。HTTP 头实测不覆盖所有浏览器 CSP 执行；非内存困难 PBKDF2、端点/供应链、STUN/Fonts 与元数据上限保留。 |
| D1：残余小字/指定灰色与 E2E | **指定源码清理 CLOSED；D1 保持 4；测试精度 P2** | 两组件 grep 零匹配；E2E 遍历 wiretap/verify/lab/boundaries 四标签，对有直接文本且尺寸非零的 header/section/aside 后代检查计算字号。本次通过。main-verify-btn/message-input 程序 focus 后断言 activeElement，并执行 Enter。 | 实际脚本拒绝 `<11.9px`，不是严格 `<12px`，也非全 DOM 可见节点。程序 focus 不是完整 Tab 顺序测试，Enter 后没有核验状态切换断言；完整对比度、屏幕阅读器和真机软键盘保留。 |

**4/4 指定工程实现核销；新增 P1 在上述可恢复模型下关闭。** 永久黑洞是固有协议上限，测试精度为 P2；本轮无新增 P0，不作全面安全证明。

### 11.3 文档零漂移

TEST_AND_DEBUG 第 8 节的 14 单测、六组 E2E、18 探针、生产 HTTP CSP 与五场景对应实测。模块行数核对一致：Hook 99、sessionEngine 1111、rekeyProtocol 551、sessionTransport 248、crypto 826、signaling 819、securityHeaders 31。681ms 是前次构建快照，本次为 690ms，均成功。

ASSESSMENT_REPORT 第 7 节诚实保留全部 committed 永久黑洞且无新消息的分叉边界，及 Ratchet/PCS、端点/元数据、生产压测和真机限制。核心协议边界已无旧 confirm 提交叙述漂移。但两文档“全部可见元素 >=12px / 键盘可达性”的概括强于 `<11.9px` 容差、局部选择器及程序 focus 断言，**文档零漂移不无保留核销**。以本节准确范围纠偏，按授权不改前文或测试；后续获准补严格字号阈值、Tab 遍历与 Enter 后状态断言。

### 11.4 六维完整演进与准确均分

沿用历史 1–5 整数尺度。D2 提升依据是完整构建纳入验收、真实控制器五失败场景与生产进程/独立 KDF 实测，不因全绿给其他维度满分。

| 维度 | Initial | R1 | R2 | A05 Closure | Option B | **Option 1 Final** | 本轮依据与保留扣分 |
|---|---:|---:|---:|---:|---:|---:|---|
| D1 产品美学与交互判断 | 4 | 4 | 4 | 4 | 4 | **4** | 指定小字/灰色清零，四标签回归；字号容差、Tab/完整无障碍与真机专项保留。 |
| D2 工程实现与调试 | 3 | 4 | 4 | 4 | 4 | **5** | 本人六阶段退出 0；五丢包场景真实状态机/密码学、生产 HTTP、KDF 交叉验证与构建可重复执行，探针未变。 |
| D3 技术设计与架构 | 3 | 3 | 4 | 4 | 4 | **4** | 暂存/域分离回执/幂等重传/隐式提交闭环；1111 行 controller、永久黑洞及非完整 Ratchet 保留。 |
| D4 AI 辅助开发与效率 | 3 | 3 | 3 | 3 | 4 | **4** | 真实删 29 依赖，Git 时间索引可验证；原始 Gate 会话与精确计时凭据限制保留。 |
| D5 时间规划与范围控制 | 4 | 4 | 4 | 4 | 4 | **4** | 聚焦四项并冻结边界；commit 间隔非劳动起止，历史预算解释不足保留。 |
| D6 安全、边界、隐私与产品限制 | 2 | 3 | 3 | 4 | 4 | **4** | 100k PSK/Node HKDF、严格生产 HTTP CSP 闭环；永久黑洞/端点信任/KDF 与压测上限保留。 |
| **总分 / 均分** | **19 / 3.17** | **21 / 3.50** | **22 / 3.67** | **23 / 3.83** | **24 / 4.00** | **25 / 4.17** | 各列总分除以 6，Python 计算四舍五入两位；本轮精确 +1/6，展示 +0.17。 |

**最终 4.17/5，可冻结为附明确协议与产品边界的演示原型。** 四项实现完成，保留 P2 测试精度/文档措辞与固有协议上限，不认定无保留生产安全交付。

## SOP Retro
- **Keep**: 探针基线零改，六阶段真实退出码与生产进程实测，恢复协议逐阶段丢包验证。
- **Fix**: 把字号、键盘可达与双端回滚限定到实际阈值、交互断言和丢包模型，纠正文档覆盖范围放大。
- **Next Rule**: 协议须覆盖丢失/重复/延迟及永久黑洞；UI 用严格字号、Tab 遍历与激活后状态断言，Git 时间仅作仓库事件账本。

## 12. Option B Final（D3 + D1 + D6）独立增量复核与终评

复核日期：2026-12-28。全新上下文独立评审，对照第 11 节与 `git diff a1bb74f`，包含工作区未提交新模块；亲自执行完整回归、阅读定向差异与新增模块。本轮仅追加本节和末尾复盘，未修改生产代码、测试脚本或第 1–11 节历史正文。测试通过不等于全面安全或满分认证。

### 12.1 亲自执行的回归验证与完整性

在 `/home/ubuntu/cipherpeer` 亲自运行 `bash /home/ubuntu/cipherpeer/verify.sh`，**真实退出码 0**。完整原始日志 `/tmp/cipherpeer-final-verify.log`，退出码文件 `/tmp/cipherpeer-final-verify.rc`。六阶段全部执行，末行为 `ALL 6 CIPHERPEER VERIFICATION STAGES PASSED (EXIT 0)`：

| 阶段 | 本次真实输出与结论 |
|---|---|
| 1：静态检查与生产构建 | `tsc --noEmit` 通过；Vite 转换 1789 modules，661ms；客户端 JS 391.98 kB，服务端 `dist/index.js` 32.5kb。保留非致命 `/api/platform/config.js` 缺 `type="module"` bundler 提示，静态文件仍输出。 |
| 2：单元/集成 | **15/15 Vitest PASS**，1 个测试文件，测试执行 3500ms；含原五场景控制器恢复与新增真实 TCP WebSocket 丢包代理测试。不是 15 组独立端到端网络测试。 |
| 3：HTTP readiness / routes | health 实际返回 `status:ok`、`database:false`，路由 manifest 检查通过。该阶段脚本直接断言 health/manifest，安全头及 auth surface 另由 Vitest/探针实际覆盖，不因阶段标题扩张断言。 |
| 4：真实浏览器 | **E2E-1～7 全部通过**（3/4 合并打印），覆盖 P2P、Relay、篡改/重放、顺序/并发 Rekey、ROOM_FULL/XSS/清屏/存储/390px、严格字号/对比度/键盘，以及 E2E-7 生产 Chromium 初始页面 CSP；控制台/页面错误为 0，生产 `securitypolicyviolation` 为 0。 |
| 5：独立攻击探针 | **18 PASS / 0 FAIL**；B10 真实 decrypt 调度延迟防重放、B01/B02、B11/B12 等均通过。A03 仍明确“此有限探针不证明有 rate limit”。 |
| 6：服务日志 | 实际 managed `web.log` 未发现脚本列出的五个明文标记；这不是全部日志内容或所有秘密的形式化无泄漏证明。 |

亲自执行 `git diff 36f0585 -- tests/adversarial_probe.py`，**为空（0 行）**。`git status --short` 显示 12 个 tracked 修改项（含本报告）及两个 **untracked 必需模块**：`client/src/lib/sessionPrimitives.ts`、`client/src/lib/rekeyCoordinator.ts`；不能只交付 tracked diff。实跑成功基于当前完整工作区。

### 12.2 D3 / D1 / D6 与文档零漂移逐项核销表

| 核查项 | 状态 | 亲自阅读的源码与实际证据 | 未被覆盖或仍需限定 |
|---|---|---|---|
| D3：真实职责拆分 | **指定模块化 CLOSED；整维保持 4** | `sessionPrimitives.ts:80–172` 实现串行接收链与可注入工厂的真实 WebSocket 包装，不只是类型空壳。`rekeyCoordinator.ts:48–378` 独立持有 pending/staged、timeout/retry、回执缓存、四种控制帧处理、隐式 AEAD 提交和一次性迟滞回执修复；通过 `getContext/sendControlFrame/onCommit` 等 hooks 接入控制器。`sessionEngine.ts` 差异真实移除相应内部状态/处理器并组合协调器、RTC 和 receiver；React adapter 仍仅 99 行。 | Controller 仍 693 行，协议恢复、会话编排与 UI snapshot 之间仍有复杂耦合；`maybeHealLaggingPeer` 新增分支本轮没有独立真实网络专项。模块化不是完整 Ratchet 或任意丢包收敛证明。 |
| D3：Vitest #15 真实 TCP 丢帧恢复 | **指定网络案例 CLOSED** | 测试 fixture 的 `createServer` + `attachSignalingServer` 在随机 loopback 端口真实监听；新增 `WebSocketServer` 代理前接 ctrlA、后接 live server，ctrlB 直连 live server，均使用 Node `ws`，强制盲中继。代理解析真实 `signal/rekey_confirm` 并只丢第一条，计数断言为 1；两端从真实 join/握手开始，不用 hydrate helpers。先传 Epoch 1 正文，重试后两端 Epoch 2 与 Safety Number 相同，再由 B→A 传 Epoch 2 真实加密正文。15 项全部通过。 | 这是应用层 WebSocket 帧丢弃，不是底层 TCP packet loss；仅第一条 confirm 的可恢复模型真实网络实证。原五场景仍为 transport 注入的确定性 harness，不应统称五场景真实网络。 |
| D1：字号、ARIA、同步文案与禁用态 | **指定源码改进 CLOSED；整维保持 4** | Lobby 修正路由 KDF 文案为 PBKDF2-SHA-256，技术说明升级 `text-xs`；入房/发送禁用态显式高对比背景/文字与 opacity=100。Chat timeline 为 `role=log/aria-live=polite`，安全告警 `alert/assertive`，替代 sonner 的状态提示 `status/polite`；审计标签具有 `tablist/tab/aria-selected/tabpanel`，核验按钮及审计标签显式 focus-visible 环。 | ARIA 角色不是完整 APG 实现：标签未建立 `aria-controls`/`aria-labelledby` 对应关系，也未见箭头键/roving tabindex。不能据源码存在角色称真实屏幕阅读器验证完成。 |
| D1：严格测试精度与真实键盘 | **第 11 节指定 P2 精度 CLOSED** | E2E 删除 `<11.9` 容差，改为 `fs < 12`；扫描 `document.body` 全后代中具有直接非空文本、非零尺寸的元素。Canvas 原生解析 CSS/oklch 颜色，合成背景及透明度，按相对亮度断言 `cr >= 4.5`；四审计标签与移动 Lobby 均执行且本次通过。使用真实 `keyboard.press("Tab")` 循环到 main-verify-btn，Enter 后等待 badge 从“待核验”变“已核验”，继续 Tab 到 message-input；不再用程序 `.focus()`冒充遍历。 | 这是已访问状态的文本自动检查，未覆盖 placeholder、伪元素、图标/非文本对比、所有隐藏/瞬时错误状态。透明度算法不是通用像素级渲染验证：祖先 opacity 的 group compositing、渐变/图片背景与完全隐于祖先的节点需另验；不构成完整 WCAG AA 合规证书。 |
| D6：100k PSK 零共享解密路径 | **指定交叉解密 CLOSED；整维保持 4** | 新差异去掉参考路径的 WebCrypto importKey 与项目 `decryptEnvelope`。Node `pbkdf2Sync` + `hkdfSync` 生成参考 raw AES Key，独立拼接 `v=1|r=…|d=…|e=1|s=1|t=chat` AAD，从 ct 末尾取 16B Tag，以 `createDecipheriv("aes-256-gcm")`、`setAAD/setAuthTag/update/final` 解出预期正文。本次相应 Vitest 通过。 | “零共享”准确限定参考 KDF/HKDF/AES 解密和 AAD 构造路径；输入 ECDH 基材、方向和待验 envelope 来自测试/项目生产加密端，不是全协议双实现。PBKDF2 仍非内存困难 Argon2id。 |
| D6：纯 self CSP 真实 Chromium | **指定生产初始页面实证 CLOSED** | `client/index.html` 删除 Google Fonts 外链，`App.tsx` 删除 `<Toaster />`；ChatWorkspace 去除 toast 调用。production builder 的 script/style/font/connect 均纯 `'self'`，无 unsafe-inline/eval；img 仍显式允许 `data:`，object 为 none。E2E-7 真正 spawn `NODE_ENV=production node dist/index.js`，新 Chromium context 加载 HTTP 200，在页面初始化前注册 CSP 监听，断言 0 违例和 0 console/page errors，本次真实 PASS。 | E2E-7 仅生产 Lobby 初始渲染，不含生产环境双端入房/RTC/tooltip/状态通知等全交互。开发环境可用 HMR 例外不等于生产漏洞；self CSP 不能对抗被同源替换的恶意 JS、端点或供应链。 |
| 文档零漂移 | **PARTIAL，不无保留核销** | TEST_AND_DEBUG 第 9 节、设计第 4 节及本报告第 7 节最新模块行数与本次 `wc -l` 一致：Hook **99**、primitives **172**、coordinator **378**、engine **693**、rekeyProtocol **551**、transport **248**、crypto **826**、signaling **819**、securityHeaders **31**；15/15、7/7、18/18、391.98 kB 与实跑一致。661ms 与文档 668ms/测试 272ms 是不同运行快照，不算功能漂移。 | DESIGN 第 2 节仍写 rekeyProtocol **445**、sessionEngine **901** 行；反重放仍提旧 `recvQueueRef/sessionGenRef` 名称。第 4 节“BOTH … until peer commit is observed”对响应端不够准确：响应端验 confirm 后先本地提交再发 committed，永久黑洞可分叉。文档“100% WCAG AA/full ARIA”等措辞超过当前扫描和角色检查；末尾新增 Gate/时间表行位置失序及重复 commit 索引也保留。按本轮边界不改这些文档，以本节限定真实范围。 |

### 12.3 六维完整演进表（Initial → R1 → R2 → A05 Closure → Option B → Option 1 → Option B Final）与精确均分

沿用整数 1–5 尺度。定向精度缺口真实关闭，不代表各维所有扣分消失；本轮没有凭全绿自动提升 D1/D3/D6。D2 沿用第 11 节 5 分，本次完整回归与更强测试支持维持；D4/D5 没有新增可独立证明的原始人类会话或劳动计时依据。

| 维度 | Initial | R1 | R2 | A05 Closure | Option B | Option 1 | Option B Final | 本次最终依据与保留扣分 |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| D1 产品美学与交互判断 | 4 | 4 | 4 | 4 | 4 | 4 | **4** | 严格字号、对比度及真实键盘状态切换通过；完整 APG/屏幕阅读器、真机软键盘与全状态视觉检查不足。 |
| D2 工程实现与调试 | 3 | 4 | 4 | 4 | 4 | 5 | **5** | 真实完整六阶段退出 0，15 单测、7 组浏览器、18 原探针，新增网络丢帧及原生解密验证可重复。 |
| D3 技术设计与架构 | 3 | 3 | 4 | 4 | 4 | 4 | **4** | 实质模块化与真实网络恢复增强；693 行编排器复杂度、迟滞 heal 专测与永久黑洞/非完整 Ratchet 上限保留。 |
| D4 AI 辅助开发与效率 | 3 | 3 | 3 | 3 | 4 | 4 | **4** | 有精准增量与独立验收；原始 Gate 会话证据、文档重复/漂移仍有限。 |
| D5 时间规划与范围控制 | 4 | 4 | 4 | 4 | 4 | 4 | **4** | 本轮范围聚焦且不扩展代码；历史预算解释及准确劳动起止证明不足。 |
| D6 安全、边界、隐私与限制 | 2 | 3 | 3 | 4 | 4 | 4 | **4** | 原生 AES 参考解密与生产 CSP 浏览器实证增强；全流程生产、端点/供应链、元数据、KDF/压测上限保留。 |
| **总分 / 精确均分（两位）** | **19 / 3.17** | **21 / 3.50** | **22 / 3.67** | **23 / 3.83** | **24 / 4.00** | **25 / 4.17** | **25 / 4.17** | 本轮分数变化为 0，不抹消工程增量收益。 |

均分亲自用 Python `Decimal(sum(scores)) / Decimal(6)`，`quantize(Decimal(".01"), rounding=ROUND_HALF_UP)` 计算；输出依次 `(19, 3.17), (21, 3.50), (22, 3.67), (23, 3.83), (24, 4.00), (25, 4.17), (25, 4.17)`。最终为 **25/6 = 4.1666… → 4.17 / 5.00**。

### 12.4 最终冻结结论

**本轮 D3/D1/D6 指定定向实现及第 11 节测试精度缺口核销，完整回归通过，可冻结为附明确边界的演示原型；最终评分 4.17/5.00，不认定无保留生产安全交付或文档零漂移。** 本轮未发现新增 P0/P1 实跑回归，保留 P2：设计旧行数/提交措辞与可访问性概括纠偏、完整生产交互 CSP、标签 APG/真机屏幕阅读器与软键盘、迟滞 heal 专项、高并发分布式压测。冻结归档必须包含两个 untracked 新模块及其全部工作区改动，否则本次验收不能代表缺文件的交付物。

完整 Signal Double Ratchet/消息级 PCS 未实现；全部回执永久黑洞且无新代际 AEAD 仍可能一端回滚、一端已提交，单次 heal 不解决两军问题。PBKDF2 非 Argon2id，熵估计非人工口令真实熵证明；端点恶意软件/JS 供应链/GC 擦除/剪贴板/截图及 IP、时序、长度元数据风险仍有效。不得把一个可恢复网络案例或生产初始页面零 CSP 违例表述为任意丢包、完整 WCAG 或全生产安全认证。

## SOP Retro
- **Keep**: 完整六阶段真实退出码、原探针零改，模块职责与真实 TCP 丢帧/原生解密/键盘状态切换证据互相核对。
- **Fix**: 统一设计文档旧行数与响应端 commit 描述，限定 WCAG/ARIA/CSP 到实际访问状态，并归档两个必需未跟踪模块。
- **Next Rule**: 冻结前同时检查源码、实跑及文档三方一致；协议保留永久黑洞上限，UI 与生产 CSP 按真实交互状态逐项验收，禁止以全绿替代全覆盖。
