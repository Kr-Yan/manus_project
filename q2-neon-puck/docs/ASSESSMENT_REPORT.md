# NEON PUCK：软件质量、健壮性与边界测试独立评审

评审日期：2026-12-28。对象：`/home/ubuntu/neon-puck`；真实预览：`http://127.0.0.1:3000`。评审未参与开发，未修改生产源码、配置或既有测试，只新增本报告及 `tests/adversarial_probe.mjs`。运行原验证产生的 `dist/` 构建输出属于既有验证流程。

## 总分与验收结论

**六维均分：3.00 / 5.00。结论：有条件通过“真实联机面试原型”，不通过“健壮性与边界全绿验收”。**

两名玩家确实进入同一权威房间，能看到彼此操作；观战、倒计时、得分、结束及双确认再来一局不是本地伪联机。第二次原验证完整通过了这些流程。但新增独立探针稳定复现四项产品逻辑缺陷，窄屏弹层亦存在裁切。不能把原套件某次全绿当成零缺陷证明。

本次未发现需要立即停止整个服务的 P0 全局崩溃、XSS 或核心正常路径阻断；有六项 P1，应由主控选择一次有限修复并复验。若以“所有独立回归必须通过”为门禁，当前应保持未验收状态。

## 六维评分与依据

| 维度 | 分数 | 实测或代码证据 | 扣分原因 |
| --- | ---: | --- | --- |
| 1. 产品审美与交互判断 | 3 / 5 | 实际 Chromium 桌面 1280×800：青/品红双方、共享冰球、比分、连接状态、角色提示与控制栏层级清晰；空房间码显示中文错误，非法 URL 参数安全显示；390px/320px 大厅无横向溢出。 | 320px 等待卡片高 292px，却置于 177.59px 高且裁切的画布内，底部复制和取消按钮几乎不可见。连接徽标在观战数据冻结、过期旧局未清除时仍显示已连接，误导用户。 |
| 2. 工程实现与调试能力 | 3 / 5 | 原验证类型检查、构建、7/7 单测、边界探针和 S1–S6 实跑通过；第二次真实浏览器 E2E 与进程清理通过。模块有职责划分，音频异常降级有捕获。 | 原验证第一次第二球超时退出 1，第二次退出 0，结果不稳定；新增回归 14 项中 4 项失败。先前“已修复双断线”仅覆盖部分组合，原子切房与角色别名未被检测。 |
| 3. 技术设计与架构能力 | 3 / 5 | `server/manager.ts` 管连接/匹配，`room.ts` 管状态机，`physics.ts` 管模拟，`shared/` 定义契约；单进程权威模型与无持久化取舍清楚；200 连接硬墙实际返回 503 且既有对局继续。 | 连接和席位双向关联没有统一事务边界：失败切房先离旧局；同房恢复另一席位能让一个 Socket 留在两个席位中。客户端把传输在线等同于房间恢复成功，缺少订阅恢复与终态回收机制。 |
| 4. AI 辅助开发与效率 | 3 / 5 | 设计文档有 ADR、透镜 A/B、人类要求的压测范围及调试根因记录；代码没有额外数据库/自由聊天脚手架，既有自动化可实际运行。 | 文档的“所有状态 mutation 前限流/原子性/零漂移”风格承诺强于证据；`phase_change` 事件并不存在，验证全绿不能稳定复现。开发过程耗时与真实人类审批仅有文档记录，本评审不把记录当作独立验证的过程绩效。 |
| 5. 时间规划、优先级与范围控制 | 4 / 5 | 设计记录明确 65 分钟预算、P0/P1/Non-Goals；确实完成核心联机闭环，账号、天梯、语音、集群被合理排除；次要按钮均有实现。 | 窄屏和重连边界投入不足；花在效果及大量 PASS 声明上的精力，没有转化为失败切房/观战重连的回归。不对实际是否在 65 分钟内完成作额外推断。 |
| 6. 异常、安全、隐私与产品边界 | 2 / 5 | 畸形 URL/编码返回 400，超长 query 431，HEAD 无正文；双 Origin/非 HTTP(S) Origin 403；负/小数 seq、字符串坐标、负时间戳、1e999、700 层嵌套拒绝；令牌轮换、只读观战、2KB 上限与限流有效。468 组物理初态未出现 NaN/非进球越界。 | 四项网络状态缺陷是真实可复现的产品风险。过期重连保留无效会话及旧画面；观战重新建链后没有重新订阅；失败加入导致非自愿判负；同房席位别名产生幽灵在线。未实现统一 ingress 限流，非法 JSON、ping/hello、二进制路径不能由现有限流证据背书。 |

均分计算：`(3 + 3 + 3 + 3 + 4 + 2) / 6 = 3.00`。

## 亲自运行的验证及真实输出

### 既有 `verify.sh`：两次结果不同

复现命令：

```bash
cd /home/ubuntu/neon-puck
bash verify.sh
```

第一次退出码 **1**。前四阶段通过，S2 基准 Tick P95=18.15ms、P99=18.54ms；S3 正常玩家收到 45 快照；S4 同令牌竞争只有一名赢家；S5 再来一局只启动一次；S6 清理计数归零。第五阶段失败：

```text
File "tests/e2e_multiplayer.py", line 135, in main
  score_goal_for_p1(page_a, page_b, 2)
File "tests/e2e_multiplayer.py", line 71, in score_goal_for_p1
  raise AssertionError(...)
AssertionError: Timed out scoring goal 2 for P1
ORIGINAL_VERIFY_EXIT=1
```

第二次退出码 **0**：`E2E_MULTIPLAYER_RESULT` 的完整对局、Rematch、刷新重连、掉线判负、窄屏、零错误各项均为 true，最后输出 `ALL_CHECKS_PASSED: 0 leaks, 100% green!`。因此本次判定为 E2E 时序/控制策略不稳定，未把第二球超时直接归因于物理产品缺陷。失败时 EXIT trap 亦回收测试服务；最终只剩原先 3000 预览服务 PID 5636，3101/3102/3103 无监听。

原日志保存在本次沙箱 `/tmp/neon-original-verify.log` 与 `/tmp/neon-original-verify-second.log`，不作为永久仓库交付依赖。

### 新增独立探针：真实失败保留，不掩盖

默认可直接执行，自行选空闲回环端口启动 `dist/server/index.mjs`，默认断线宽限缩短到 900ms，保持比分默认 5 分。物理及客户端模块由 esbuild 在内存编译，不写生产或构建文件。客户端重连用例使用原 `client/net.ts` 和真实 WS 连接，浏览器环境适配只提供 location、storage 和 timer，不伪造服务端消息。

```bash
cd /home/ubuntu/neon-puck
node tests/adversarial_probe.mjs
```

外部模式必须指向隔离测试实例，避免占满公开预览服务：

```bash
ADV_PORT=3104 ADV_GRACE_MS=900 node tests/adversarial_probe.mjs
# 外部服务应使用 TEST_DISCONNECT_GRACE_MS=900；默认外部宽限假设为 15000ms。
# PROBE_PORT=<port> 为兼容别名；ADV_PORT 优先。
```

最终结果：**14 项；10 PASS、4 FAIL；退出码 1；childExited=true；零自建服务残留。** 修复后断言满足才会返回 0。逐项结果：

| 探针 | 结果与证据 |
| --- | --- |
| HTTP URL/percent/query/HEAD | 畸形 URL、非法编码 400；20KB query 431；`HEAD /`、`HEAD /health` 200 且空正文，缺失资源 404；query `%ZZ` 被当作不使用的 query 而返回 200，没有错误或崩溃。 |
| WS Origin | 双 Origin、ftp Origin、javascript Origin 全部 403。 |
| WS 数值与嵌套 | 六类非法输入均结构化拒绝；后续 ping 正常，服务存活。 |
| WAITING 行为 | rematch 返回 INVALID_PHASE；input 不移动球拍/改分，但 ack 前进至 999；合法 emote 被允许广播。后两者作为实际协议行为记录，没有把合理的等待互动硬判为 Bug。 |
| 同 Socket 连建/切房 | 连续创建 6 次仍仅保留 1 房/1 排队，主动离开后归零。 |
| 双断线错峰全员回来 | 先回一人保持 PAUSED_DISCONNECT，再回第二人恢复 PLAYING，仅一个 tick timer。 |
| 双断线仅一人回来 | 宽限超时判先回的 P1 forfeit 胜。 |
| 满房失败切入 | FAIL：原房变 FINISHED，winner=p2。 |
| 同房跨席位恢复 | FAIL：唯一持有 Socket 关闭后，P1 仍 connected=true，P2=false。 |
| 200 连接硬墙 | 第 201 个 Upgrade 503；activeConnections=200；已有两玩家仍收到 PLAYING 快照。 |
| 洪泛/快速表情 | 快速 GG 返回 EMOTE_COOLDOWN 且另一玩家收到事件；150 输入洪泛 RATE_LIMITED，违规者断开，保留对手并进入暂停。 |
| 观战传输重连 | FAIL：connected 但 snapshot tick 固定在 2。 |
| 过期玩家重连 | FAIL：ROOM_NOT_FOUND 后没有 onRoomLeft，SavedSession 仍保留。 |
| 高速物理 | 9 个四角/门柱/中心起点 × 52 个 7° 角度，共 468 组、110103 个模拟步、246 次正常进球；无 NaN、无非进球越界。仅按合法最大球速 1280 测试，不声称覆盖任意非法初态。 |

四项失败的精确最终日志：

```text
FAIL Failed join of full room must preserve original seat (atomicity)
Failed ROOM_FULL join forfeited original room C3S7DV: phase=FINISHED, winner=p2
FAIL One socket cannot occupy both seats via same-room resume
P1 falsely connected ... p1.connected=true, p2.connected=false
FAIL Spectator transport reconnect must resubscribe to live room
Spectator shows connected but snapshot frozen at tick=2 after transport reconnect
FAIL Expired active room reconnect must clear stale view / session
Expired room received ROOM_NOT_FOUND ... left=[], sessionRetained=true
ADVERSARIAL_PROBE_SUMMARY: passed=10, failed=4, childExited=true
ADVERSARIAL_EXIT=1
```

最终完整日志：`/tmp/neon-adversarial-final.log`。房间码为随机分配，不是重现所需常量。

## 在线预览的真实 Chromium 操作

使用 Python `playwright.sync_api` 与 `/usr/bin/chromium`，不是只查看已有截图。独立上下文 A/B 快速匹配得到 p1/p2；A 指针移至逻辑 (300,120) 后，双方权威快照都显示 P1 (300,120)，验证共享操作。第三上下文通过房间码加入得到“观战模式 · 只读”。B 刷新后恢复 p2，双方重新开始 PLAYING。

非法参数 `?room=%3Cscript%3Ealert(1)%3C/script%3E` 在输入框显示截断文本 `<SCRIP`，提交得到“房间码必须为 6 位有效字母数字”；没有 alert、pageerror 或 console.error。桌面与上述边界流程收集的浏览器错误列表均为 `[]`。

观战 Socket 主动关闭后等待自动重连，实测：`status=connected, role=spectator, tickBefore=2, tickAfter=2`，同时玩家 tick 已到 154。模拟两玩家离线超过 15 秒再恢复连接，两端实测 `status=connected`，仍显示旧 roomCode 与旧 `PLAYING` snapshot，`lobbyVisible=0`，错误为“原房间已过期或服务器已重启”。此处通过浏览器初始化脚本保存 WS 引用、暂时阻断新建连接来模拟离线，不修改源码。

390×844 与 320×844 均无横向滚动，但等待态卡片超出画布。320px 时画布 y=166、高=177.59375；卡片 y=108.796875、高=292；复制/取消按钮 y=333.796875、高=44，父级裁切底线为343.59375，按钮仅剩顶部约10px。截图直接确认按钮被裁切。390px 卡片也超高并截去上方说明。临时截图在 `/tmp/neon-review-*.png`，不新增仓库图像交付件。

## 代码、协议与文档一致性

实际暴露面基本精简：HTTP 静态资源、`/health` 和 `/ws` Upgrade；`/health` 暴露聚合连接/房间/timer/tick 指标，无玩家昵称、令牌或房间列表。静态文件 realpath containment、Origin 主机/端口比较与令牌常量时间比较有实实现。Origin 故意接受代理场景中的 HTTP/HTTPS 差异，并允许缺失 Origin 的非浏览器 WS；这是已记录的休闲服务边界，不是账号身份认证。

`shared/protocol.ts` 的消息契约与服务端客户端主流程一致，但文档不是零漂移：

- `docs/DESIGN_AND_DECISIONS.md:35` 写 `phase_change` 即时事件；`shared/protocol.ts:73–124` 没有该事件，阶段通过 snapshot 表示。
- 同文档 `:50` 写低于18 u/s停滞阈值，实际 `shared/constants.ts:30` 是20。
- 同文档 `:34` 称消除常量漂移，但 `GameRoom`/客户端多处硬编码初始球拍 170/830/300，且客户端 JSX maxLength=16 限 UTF-16 code units，服务端 `sanitizeNickname` 按码点截16（`shared/protocol.ts:191–192`、`client/App.tsx:622`）。
- `shared/protocol.ts:186` 注释声称去掉 zero-width，实际 `:187` 正则不包含 U+200B 等零宽字符。
- `docs/TEST_AND_DEBUG.md:23,42` 的全绿记录不能当作稳定保证，本次两次原验证结果不同；其 `:19` 慢消费者测试实际证明正常玩家存活/RSS，不证明所有慢消费者触发4009，原 S3摘要也没有驱逐断言。
- “60Hz”是目标而非严格时钟保证：`server/room.ts:166` 将周期四舍五入为16ms，而 `TICK_DT=1/60`（`shared/constants.ts:14–15`）；计时抖动与事件循环负载也未做 accumulator 补偿。当前 tickP95 是间隔统计，不是模拟执行耗时。

## 按优先级的缺陷清单

### P0 (Must Fix)

本次没有检出的 P0 全局阻断。不要据此删除四条失败回归或把验收改为全绿。

### P1 (High-Value Fix in 10-15m)

这里的10–15分钟是单项有限修复建议，不承诺六项能在一个修复窗口全部完成。

1. **失败加入满房却先离旧房，非自愿判负。** `server/manager.ts:242–247` 在 `room.join` 失败前已经执行 `leaveCurrentRoomIfAny(client,true)`；`server/room.ts:545–546` 把 explicitLeave 判负。探针 `tests/adversarial_probe.mjs:195–204`：A/B PLAYING；另建 X/Y 满房；A 发 `join_room` 且 `spectateIfFull:false`，收到 ROOM_FULL，但 B 得到 FINISHED/winner=p2。应先校验目标可加入，再提交解绑/绑定；不是靠吞掉错误维持假成功。
2. **同房跨席位 resume 造成一个 Socket 同时被两个席位引用。** `server/manager.ts:322–326` 只有跨房时解绑；`server/room.ts:300–315` 接管目标席位却不清理申请者的旧席位。探针 `:206–214` 使用已知 P2 token 让 P1 Socket 接管 P2，再关唯一 Socket，观战看到 P1幽灵在线。前提是持有目标合法 token，非“无需令牌盗席位”；仍违反连接/角色不变量，可导致错误宽限判胜。应禁止/原子处理同房跨席位恢复。
3. **观战重连成功但不恢复订阅，画面无限冻结。** `client/net.ts:117–128` 仅恢复玩家 activeSession/pendingAction；观战没有 token、join成功后也不保留可重订阅意图。探针 `:243–249` 及真实浏览器均证实。应保留 spectator roomCode 的重加入意图，重新确认身份或失败退大厅，徽标区分链路/房间同步。
4. **过期重连不清会话、不退大厅。** `client/net.ts:143–164` 关闭时保留 inRoomCode；`:213–220` 只有 `!inRoomCode` 才清 session，且没有触发 onRoomLeft。探针 `:252–263` 与浏览器双离线 >15s：ROOM_NOT_FOUND、旧 PLAYING画面、无大厅、会话仍保留。应在 resume失败终态主动清除状态并调用明确回大厅回调；保留错误提示。
5. **320px 等待弹层内容和操作被裁切。** `client/index.css:164–166` 固定画布比例、overflow:hidden；`:333–357` 弹层卡片没有窄屏高度/滚动策略；`client/App.tsx:375–398` 等待卡片位于此容器。上述具体 bounding boxes 与截图可复现。应调整窄屏弹层位置/密度或可滚动区域，并加入可点击/可见区域断言，而非仅 scrollWidth 检查。
6. **原浏览器 E2E 不稳定，验收信号不可靠。** `tests/e2e_multiplayer.py:27` 固定12秒，`:36–68` 根据离散快照进行来回鼠标移动且频繁触发急推；`:135` 第二球曾超时。原验证先1后0。应让控制策略/等待条件可观测，并保留失败末帧与快照，不通过重复重跑把失败消隐。

### P2 (Defer to Known Limitations)

1. **文档/注释漂移与测试覆盖夸大。** 精确位置见上节；应删除不存在的 phase_change，统一停滞阈值/昵称语义，把过去单次 PASS 与当前稳定性区分，S3若不验证驱逐就只写正常玩家隔离成功。
2. **Ingress 限流不完整。** `server/manager.ts:133–143` 解析失败直接回 error；`:154` ping/hello 豁免；`server/index.ts:245–257` 二进制另走路径。单连接 token bucket不能覆盖所有消息工作量。现有压力测试证明合法 input 洪泛隔离，不证明非法 JSON/ping 等全路径抗洪泛。建议统一帧级/字节级预算，补测后再声称防滥用完成。
3. **握手版本门禁只是声明。** `server/manager.ts:93,183` handshakeDone 被写入，但 dispatch不读取；Node客户端不发hello也可建房。正常浏览器会发版本，但服务端不能强制旧客户端先协商。若版本只是提示，应删无效状态并明确；若是契约，增加前置门禁。
4. **同步时钟与预测为简化版。** `server/room.ts:166,657` 固定dt配16ms timer；`client/renderer.ts:356–415` 外推/平滑，没有延迟包队列或完整输入重放；`:695` 倒计时用本机Date.now对比服务器时间。高RTT、系统时钟偏移和长帧公平性应列为后续网络质量限制，不能由本机回环低RTT测试背书。
5. **单机内存、房间码非认证、合法输入自动化无法防作弊。** 这是已诚实记录的架构范围，不是当前要求数据库/账号系统的理由。演进时需会话绑定、迁移/重启恢复策略；目前保持明确演示边界。

## 五个面试官追问

1. 你的原子性定义到底是什么？为什么合法但最终 ROOM_FULL 的 join_room 能让旧局先判负？请给出“校验—提交”切房事务和失败不变量，并说明满64房时 create_room/quick_match 是否也有同类风险。
2. 你如何保证一个 Socket 只能对应一个席位？当持有合法 P2 token 的 P1连接请求同房 resume 时，是拒绝、换座还是接管？如何同时保证旧 Socket 驱逐回调、双人断线宽限和幽灵引用清理正确？
3. “WS 已连接”“成功恢复房间订阅”“正在接收新鲜权威状态”为什么被混成一个 connected？如果观战没有身份令牌、房间已过期、服务重启或resume被拒绝，你会怎样设计恢复状态机及用户反馈？
4. 16ms timer 配1/60 dt、客户端用本机时钟倒计时，在250ms RTT、100ms服务器停顿或客户端时钟偏移时，比分与急推冷却有什么公平性保证？你会选择 accumulator、快照缓冲、输入重放中的哪些，并明确不做什么？
5. 既有验证一次红一次绿，而“零横向溢出”没有发现按钮被裁切，你如何建立可信验收？请指出物理控制型 E2E、状态机属性测试、恶意 ingress 测试、视觉/可点击区域测试各负责什么，以及15分钟修复窗口先选哪两项。

## 修复后的复验门禁

保持建审分离：由开发者修改生产代码，本评审只保留失败断言。修复后先运行原 `verify.sh` 并连续验证稳定性，再运行新增探针，必须四项失败消失且既有10项不回退；补做真实浏览器的观战重订阅、过期退大厅及320px等待/结束弹层可点击验证。最终检查自建子进程零残留，不停止原先3000预览服务。

## Delta Re-Verify（增量复核结果）

复核日期：2026-12-28；独立轻量复核窗口约 15:49–15:51（UTC+8）。本轮只审阅增量、执行实测并追加本节，未修改生产业务代码或测试断言。已审阅 `server/room.ts`、`server/manager.ts`、`client/net.ts`、`client/index.css`、`client/App.tsx`、`tests/e2e_multiplayer.py`、`verify.sh`、`docs/DESIGN_AND_DECISIONS.md`、`docs/TEST_AND_DEBUG.md`。初评及其失败记录保留，不以开发文档中的“连续两轮全绿”替代独立验证。

### 六项 P1 逐项核销

| 编号 | 初评问题 | 本轮状态 | 独立实测与修复证据 |
| --- | --- | --- | --- |
| P1-1 | 满房失败加入先离旧局、非自愿判负 | 已核销（原复现范围） | `manager.ts` 在解绑前调用只读 `canJoin()`，创建/匹配亦预检容量。独立探针 `Failed join of full room must preserve original seat (atomicity)` PASS：失败加入满房后原席位与原局不被破坏；既有建房/切房及容量压测未回退。 |
| P1-2 | 同房跨席位恢复留下幽灵在线 | 已核销 | `resumeSeat()` 清理申请者旧席位引用并启动断线宽限。探针 `One socket cannot occupy both seats via same-room resume` PASS，记录 `phase=PAUSED_DISCONNECT, p1Connected=false`；双断线错峰重连、仅一人恢复判胜及令牌竞争亦通过。 |
| P1-3 | 观战传输重连后未重订阅、画面冻结 | 已核销 | `net.ts` 保存 `spectatorRoom` 并在重连时重新 `join_room`。原失败探针 PASS；另用真实 Chromium 捕获并关闭观战 WebSocket，320px 组快照 tick 从 24 推进至 50，390px 组从 26 推进至 52，均建立第二条连接并保持 spectator 身份，无浏览器错误。 |
| P1-4 | 过期重连保留会话及旧画面 | 已核销（探针与回调链范围） | 独立探针 `Expired active room reconnect must clear stale view / session` PASS，验证恢复终态清会话并触发离房回调。代码核对：恢复阶段 `ROOM_NOT_FOUND/INVALID_RESUME_TOKEN/ROOM_FULL` 清状态；`App.tsx` 离房回调清 room/role/snapshot 并清渲染状态。本轮未另做浏览器等待完整15秒失效流程，不把探针等同所有视觉终态的穷尽测试。 |
| P1-5 | 320px 等待卡片与按钮裁切 | 已核销 | 完整 E2E 的 `narrow_320_overlay_clickable=true`；补测320×844与390×844真实浏览器，等待复制/取消按钮和结束“返回大厅”按钮均完整在视口内，Playwright trial click 命中检查通过，结束返回大厅实点成功。320px等待按钮 y=482、高44，结束返回按钮 y=519、高44；390px分别 y=472.5/499、高44。窄屏 CSS 将 overlay 改为 fixed 视口层并允许滚动，不再被画布父容器裁切。 |
| P1-6 | 原浏览器 E2E 第二球偶发超时 | 已核销本轮回归，长期稳定性仍有限 | 亲自运行的完整 E2E 一次通过真实2:0结束、双方快照同步、双确认再战、刷新恢复及掉线判负，退出0；控制脚本加入60ms速度前置预测、中路接发球等待与失败 last_snap 诊断。本轮没有通过失败重跑消隐问题，也没有独立连续多轮/多随机种子统计，不能承诺永不偶发。 |

### 本轮七阶段验证与生命周期证据

亲自执行 `bash /home/ubuntu/neon-puck/verify.sh`，完整日志 `/tmp/neon-delta-verify.log`，脚本退出码 **0**。七阶段依次通过：类型检查/生产构建；单测 **7/7**；HTTP/WS边界探针全部PASS；S1–S6全部PASS；真实Playwright E2E全部8项true（含390px无横向溢出、320px等待弹层可点击）；独立对抗探针 **14/14、failed=0、childExited=true**；进程组零泄漏。最终输出 `ALL_CHECKS_PASSED: 0 leaks, 100% green!`。

代表性实测：S2基准房Tick P95=17.90ms、P99=18.18ms且误杀0；S3正常玩家收到47帧（仅证明隔离，不额外声称慢端均被驱逐）；S4同令牌竞争赢家1且旧连接4002；S5倒计时只启动1次、timer=1；S6回收后房间/连接/timer均0。高速物理468组、110103步，NaN=0、非进球逃逸=0。补充浏览器日志 `/tmp/neon-delta-browser.log`，退出0，两个宽度组均 `browser_errors=[]`。

结束后再次独立检查 `http://127.0.0.1:3000/health`：HTTP **200**、`ok=true`、默认winScore=5，`activeRooms=0, activeConnections=0, activeTimers=0, matchmakingQueue=0`。`ss`确认3101–3104均无监听；进程检查只保留既有3000预览服务（PID13094），没有本轮测试服务、E2E/探针或headless Chromium残留。未停止原预览服务。

### Before → After 六维复评

采用初评相同1–5评分口径；4分表示核心闭环完整且仅余P2边界，不代表生产级零缺陷。

| 维度 | Before | After | 变化依据与保留扣分 |
| --- | ---: | ---: | --- |
| 产品审美与交互判断 | 3 | 4 | 320/390px等待及结束操作可见可命中，真实观战断链恢复；徽标仍主要表示传输在线，尚非通用快照新鲜度监测。 |
| 工程实现与调试能力 | 3 | 4 | 七阶段实跑、原四条独立失败转绿、E2E通过且零残留；本轮仅一次全套运行，不给长期稳定性满分。 |
| 技术设计与架构能力 | 3 | 4 | 切房先预检后提交、单Socket单席位与恢复终态清理落实；单进程内存与简化同步模型仍是明确边界。 |
| AI辅助开发与效率 | 3 | 4 | 原失败断言保留并纳入verify，有限修复具备根因与对应回归，主要文档漂移已调整；不独立背书历史耗时、人类审批或开发者所称两轮结果。 |
| 时间规划、优先级与范围控制 | 4 | 4 | 修复聚焦六项P1，未扩展账号/集群等范围，P2继续明确延期；没有证据支持进一步提高实际时间绩效评分。 |
| 异常、安全、隐私与产品边界 | 2 | 4 | 四项状态缺陷回归通过，200连接硬墙、恶意帧及物理边界不回退；统一Ingress限流、强制hello门禁、跨区时钟/网络公平性仍未完成。 |

新综合均分：`(4 + 4 + 4 + 4 + 4 + 4) / 6 = 4.00 / 5.00`，相较初评 **3.00 → 4.00**。

### 冻结交付结论

**达到本轮“真实联机面试原型、限定范围冻结交付”的门槛，可冻结交付。** 六项P1在上述复现/回归范围核销，七阶段全绿、独立探针14/14、窄屏补充实测通过、退出0且无本轮残留；没有新检出的P0或需要继续扩大本轮修复的P1。

此结论不等于生产公网安全认证、长期无抖动保证或全输入穷尽证明。初评P2（统一Ingress限流、强制握手、简化时钟/预测、残余文档与常量语义漂移、无持久化/无身份认证）仍应保留为后续工作；原评要求的独立连续稳定性及浏览器完整过期流程未在本次约两分钟窗口内全部重复，不冒称完成。以上限制应随冻结交付一并披露。

## SOP Retro
- **最有效机制**：门禁 3 全新上下文独立评审配合可执行探针（`tests/adversarial_probe.mjs`），以真实断言直接暴露了切房非原子、同房跨席位别名、观战断链冻结与窄屏弹层裁切 4 类隐蔽状态/UX 缺陷，并在单轮精修中全部红转绿永久并入 `verify.sh`。
- **本轮核心摩擦**：E2E 对局脚本最初受 `GOAL_PAUSE` 球拍复位斜擦发球影响出现第 2 球耗时波动，借助超时诊断快照快速定位并在 `GOAL_PAUSE` 预对准中路接发球后彻底稳定。
- **下轮沉淀建议**：将“验证先行于任何旧状态解绑（Validate-Before-Commit）”与“320px 窄屏弹层按钮 bounding-box 可点击断言”直接前置进门禁 2 自检清单。

## Delta Re-Verify #2（定向加固后终评）

评审日期：2026-12-28；独立实测窗口约 16:03–16:07（UTC+8）。本评审为全新上下文，已阅读初评 3.00/5 与第一轮复核 4.00/5 的扣分依据及六维 rubric。本轮仅审阅、执行原验证和只读补充实验，并追加本章节；**未修改任何生产业务代码或测试脚本**。复核前后 SHA-256 校验确认 `server/index.ts`、`server/manager.ts`、`server/room.ts`、`client/net.ts`、`client/renderer.ts`、`client/App.tsx`、三份探针/E2E脚本及 `verify.sh` 内容未变化。验证产生的 `dist/` 为原流程构建输出。

### 连续两轮完整入口：一绿一红，不作全绿背书

亲自连续执行两次 `bash /home/ubuntu/neon-puck/verify.sh`，没有在第二轮失败后重跑完整套件或删除断言。退出码分别记录，不以外层循环最后的进程状态代替套件退出码。耗时由开始/结束时间戳差记录。

| 实测项 | 第 1 轮 | 第 2 轮 |
| --- | --- | --- |
| 开始时间（UTC+8） | 16:03:34 | 16:05:21 |
| 完整 verify 退出码 / 耗时 | **0 / 106.914 秒** | **1 / 56.802 秒** |
| Typecheck、Build、单测 | PASS，7/7 单测 | PASS，7/7 单测 |
| HTTP/WS 边界 | 6 组结果全部 PASS，含新增三类 ingress 洪泛 | 同样全部 PASS |
| S1–S6 | 全部 PASS | 全部 PASS |
| S2 基准 Tick P95 / P99 | **17.97 / 18.46ms** | **17.92 / 18.07ms** |
| 真实浏览器 E2E | **9 项全部 true**，含 `expired_room_browser_exit`、320px 可点击与零浏览器错误 | **FAIL**：`tests/e2e_multiplayer.py:168` 的 P1 比分严格等于 `{p1:2,p2:0}` 断言失败，没有输出完整 E2E 汇总 |
| 独立对抗探针 | 原第 6 阶段 **14/14、failed=0、childExited=true** | 完整入口在第 5 阶段退出，**第 6 阶段未执行**；随后独立补执行原探针，退出 **0**、**14/14、failed=0、childExited=true** |
| 第 7 阶段 / 最终清理 | 输出 `ALL_CHECKS_PASSED: 0 leaks, 100% green!` | 第 7 阶段未执行；EXIT trap 后另行检查无测试监听、无僵尸/测试子进程残留 |

第 1 轮 E2E 真实输出包括 `spectator_readonly`、`full_match_and_sync`、`rematch_reset`、`reload_seat_resume`、`disconnect_grace_and_forfeit`、`mobile_no_overflow`、`narrow_320_overlay_clickable`、`expired_room_browser_exit`、`zero_browser_errors` 全部 true。两次独立探针均覆盖原四条失败回归、200连接硬墙、双断线恢复、输入洪泛隔离与极速物理；每次物理证据均为 468 组、110103 步、246 次进球、NaN=0、非进球逃逸=0。

第二轮真实失败栈为：

```text
File "/home/ubuntu/neon-puck/tests/e2e_multiplayer.py", line 168, in main
  assert dbg_a["snapshot"]["score"] == {"p1": 2, "p2": 0}
AssertionError
```

此处不是初评的“第二球等待超时”，而是到达结束流程后的严格比分检查失败。现有断言未打印实际比分/末帧，因此**不能据此确定是偶发 P2 进球、控制策略问题或产品计分缺陷**，更不能声称已经查明根因。第 2 轮后续 rematch、过期退出、窄屏及零错误断言未跑到，不借第 1 轮结果冒称第 2 轮通过。补测 14/14 只补独立探针证据，不把红色完整门禁改写为绿色。

完整日志：`/tmp/neon-delta2-verify-1.log`、`/tmp/neon-delta2-verify-2.log`；退出码/耗时：`/tmp/neon-delta2-results.log`；第二轮补充探针：`/tmp/neon-delta2-round2-supplement-adversarial.log`。这些是本沙箱临时证据，不是永久交付依赖。

### 五项定向加固逐项核验

| 项目 | 结论 | 代码与独立实测证据 |
| --- | --- | --- |
| 1. 全路径 Ingress 限流 | **应用消息路径成立** | `index.ts:244–255` 在二进制分支及文本解码前计字节并调用 `consumeIngress()`；`manager.ts:135–147` 同时消费帧桶与字节桶，容量/补充率为140消息与32768字节每秒，违规累计返回 RATE_LIMITED 并4008关闭。二进制、畸形JSON、业务ping、hello、业务动作共用此入口；原输入/控制细粒度桶仍保留。两轮原boundary的畸形JSON、ping、binary各180次洪泛均通过 RATE_LIMITED/4008断言。另在3105隔离服务独立发送180次hello，及**仅50条、每条1800字节**畸形文本（未到140消息桶上限），二者均RATE_LIMITED/4008，证明hello与字节预算实际生效；随后health正常。 |
| 2. hello契约收口 | **成立，非强制握手** | `ManagedSocket` 已无 `handshakeDone`，hello仅返回版本/服务器时间探针；错误版本仍由协议解析4003关闭。独立真实WS未发送hello直接create_room成功并取得p1，符合文档“可选协商”而非强门禁契约。两轮boundary错误版本4003回归通过。 |
| 3. 新鲜度分层HUD | **成立，有明确监测范围** | `getSyncPhase()`先区分transport，再检查awaitingRecovery，最后对PLAYING且最后快照超过1500ms返回stale。内存编译原模块的只读状态实验分别得到live、stale、resuming、reconnecting、disconnected。真实Chromium在隔离3105服务只丢弃入站snapshot、保留WS及ping，丢49条后debug为`status=connected,syncPhase=stale`，徽标为“快照同步延迟…”、`dot warn`；恢复收包后回到live。App状态灯和debug均调用同一getSyncPhase，不再仅凭connected显示绿色。 |
| 4. accumulator与时钟校准 | **部分成立，严格60Hz仍未核销** | 房间用performance.now累计时间，50ms钳制且最多3步，启动/停止清accumulator。独立编译原GameRoom、不改代码的受控时钟实验：250ms长帧只推进3步，钳制成立。**但`room.ts:727–729`在elapsed≥15ms且不足TICK_DT时强补一整步**：连续60次16ms回调，墙钟960ms却推进60tick/模拟1000ms；严格accumulator应为57整步，因此仍有约4.17%的提前模拟偏差。这不是严格按实耗累积的fixed-timestep。客户端hello_ack/pong/snapshot经EMA估算偏移，App断线秒数、音效倒计时及renderer数字均使用对齐时间。内存实验+120000ms服务器时间样本得到offset=120000、对齐误差0；真实Chromium把本机Date.now前移120000ms后，真实消息采样收敛至offset=-119814ms（约186ms残差）。说明偏移校准接线生效，不说明任意RTT/偏钟都精确。 |
| 5. 浏览器过期退大厅及文档同步 | **首轮真实通过，双轮稳定门禁未通过** | 新E2E使用真实Chromium：P1跳到about:blank保留同标签sessionStorage，关闭P2，等待超过隔离服务1.5秒宽限，再返应用；断言大厅、错误条存在且sessionStorage清空。第1轮`expired_room_browser_exit=true`，补足第一轮复评未实跑浏览器过期流程的证据；第2轮在前面的比分断言失败，未执行此项。设计/调试文档已同步Ingress、可选hello、分层HUD、accumulator、时钟偏移与新过期E2E，但文档先前“两轮全绿/彻底稳定”不能替代本次一绿一红。 |

HUD补充实验首次采用的WS子类onmessage注入未成功得到预期stale并超时，保留 `/tmp/neon-delta2-hud-browser.log`；改为实例属性注入后确有49条snapshot被过滤，实测通过，日志 `/tmp/neon-delta2-hud-browser-second.log`。首次超时不直接归因于产品，亦不隐去。额外Ingress实验曾因shell起始目录造成 `ws` 模块解析失败，显式进入项目后完成；未修改项目文件。成功结果在 `/tmp/neon-delta2-extra-ingress.log`。

### Initial (3.00) → Round 1 (4.00) → Round 2 (Final) 六维对照

评分继续使用同一1–5 rubric；4表示核心闭环完整、只余小边界，5需要更强的可复现稳定性及主动边界处理证据。不能因为修复项数量增加而自动涨分。

| 维度 | Initial | Round 1 | Round 2 (Final) | 终评依据及扣分 |
| --- | ---: | ---: | ---: | --- |
| 产品审美与交互判断 | 3 | 4 | **4** | 窄屏与过期大厅首轮真实通过，快照停滞黄灯真实可见；监测仍主要覆盖PLAYING，非所有阶段端到端新鲜度保证。 |
| 工程实现与调试能力 | 3 | 4 | **3** | 两轮基础/边界/压力均绿，独立探针两次14/14且无残留；但完整E2E第二轮真实失败，稳定性P1重新开放，断言诊断不足。 |
| 技术设计与架构能力 | 3 | 4 | **4** | 原子切房、单连接单席位、恢复终态回收原回归均未退；Ingress和时钟职责清楚。accumulator有强补步偏差，仍非严格60Hz公平性保证。 |
| AI辅助开发与效率 | 3 | 4 | **4** | 定向改动可追踪，死状态删除、原失败断言保留；不独立背书历史人类审批/耗时，文档“彻底稳定”应以本次失败修正认知。 |
| 时间规划、优先级与范围控制 | 4 | 4 | **4** | 修改仍集中五项，不扩张账号、集群与天梯；没有证据给时间绩效加分，继续修复须另经主控决定，评审不越权改代码。 |
| 异常、安全、隐私与产品边界 | 2 | 4 | **4** | 三类洪泛双轮通过，hello与独立字节桶补测有效，过期清会话首轮浏览器通过；仍有控制帧/多连接洪泛、高RTT、无认证/持久化等边界，不能给公网安全满分。 |

**客观终均分：`(4 + 3 + 4 + 4 + 4 + 4) / 6 = 3.83 / 5.00`。轨迹：`3.00 → 4.00 → 3.83`。** 分数小幅回落来自新增独立连续实跑暴露的稳定性证据，不表示此前四项状态修复或本轮Ingress修复失效。

### 保留问题与结构性边界

**P0：本轮未检出全局崩溃、服务不可用或核心正常路径永久阻断。**

**P1：完整浏览器E2E稳定性门禁重新开放。** 连续两轮一绿一红，第二轮严格比分断言失败。建议由开发者先补实际比分/末帧诊断，再区分真实计分问题与真实物理驱动脚本的控制策略；不能通过重复重跑择绿、放宽比分断言或删除失败路径来宣称核销。本评审不改实现/脚本，也未额外重跑失败E2E。

**P2：accumulator剩余定时偏差。** 50ms/3步防死亡螺旋成立，但15ms补步仍会超前模拟，长停顿丢弃时间是明确取舍；本轮未覆盖负载下长时公平性。建议后续用受控时钟属性回归核验严格累计，不以P95/P99间隔统计替代模拟速度正确性。现有tickP95/P99是回调间隔，而非单步计算耗时。

**P2：限流与同步的范围。** 所谓“全路径”是WS库`message`事件的应用数据消息路径：JSON业务ping不是WebSocket原生控制ping。原生ping/pong、碎片解包及HTTP/Upgrade工作量不是这两个桶的全面覆盖；连接级预算配200连接硬墙也不是IP级/分布式DDoS防护。TokenBucket使用Date.now而不是单调时钟。本轮没有声明这些路径已防住。

**P2：HUD与客户端时钟简化。** stale只检查最后PLAYING快照的接收时间，不验证tick确实前进，WAITING/COUNTDOWN/GOAL_PAUSE等不会按同一阈值警告；恢复确认后尚无首个新快照也可能短暂显示live。EMA与RTT/2假设不能消除路径不对称、系统时钟跳变与高抖动误差；客户端仍为预测/平滑而非完整输入重放和插值缓冲。真实过期E2E使用1.5秒受限服务宽限，不声称重复验证默认15秒或所有浏览器组合。

**P2：既有结构性边界。** 单进程内存、服务重启失房；房间码不是认证、令牌持有即恢复；合法输入自动追踪不能视为已防作弊；昵称UTF-16输入与服务端码点上限仍有语义差异。S3证明正常玩家隔离，不证明所有慢消费者都被4009驱逐。两次回环套件也不是长期随机种子/公网/高RTT稳定性认证。

### 生命周期复核与最终交付结论

全部实测结束后，16:07:12（UTC+8）独立检查 `http://127.0.0.1:3000/health`：**HTTP 200、ok=true、winScore=5、activeRooms=0、activeConnections=0、activeTimers=0、matchmakingQueue=0**。`ss`确认 **3101–3104 无监听**，补测3105亦无监听；`ps`未发现僵尸进程、测试服务/探针/E2E或本轮headless Chromium子进程残留。既有3000预览服务保留，未停止平台原有浏览器。两次外部模式探针的`childExited=true`不是独立进程清理的唯一证据，最终端口及进程检查另行完成。生命周期记录：`/tmp/neon-delta2-final-lifecycle.log`。

**最终结论：可作为“限定范围、真实联机面试原型”演示，但本次不通过“连续两轮完整verify全绿”的稳定冻结门禁。** 五项定向加固中Ingress、契约收口、HUD和首轮真实过期退出具备代码与实测证据；时钟校准有效但accumulator严格性仍需诚实保留。新终均分3.83/5；应把第二轮E2E真实失败交回开发者/主控决策，而不是延续第一轮的无条件冻结结论。初评及第一轮复核全文保留，不覆盖、不消隐。

## Delta Re-Verify #3（最终收口复核）

评审日期：2026-12-28；全新上下文独立实测窗口为16:11–16:15（UTC+8）。本轮阅读了初评、R1、R2及统一六维rubric，只审阅最小修复、亲自执行验证，并追加本节；**未修改任何生产业务代码或测试脚本**。两轮运行前后及补测结束后的SHA-256检查确认server全部源码、client的TS/TSX文件、tests全部现有脚本及verify.sh均未改变。dist输出属于原验证构建流程。没有在完整入口失败后择绿重跑，也没有删除或调整断言。

### 两处最小修复核销

| R2遗留问题 | 本轮审阅与实测 | 核销结果 |
| --- | --- | --- |
| accumulator在16ms回调下强补整步，960ms推进60tick，约+4.17%偏快 | room.ts:166–173将定时器改为2x目标频率过采样（当前8ms），启动初始化lastTickAt、lastStepAt及累积器；:723–743严格累加单调时间，未满TICK_DT直接返回，删除15ms强补步；50ms钳制及最多3步保留。独立执行原onTick控制流的单行Node实验得到960ms=57tick、1000ms=60tick、250ms长帧=3tick，全部精确断言通过。 | **原强补步偏差已核销**。不等于任意负载下都严格实时60Hz；超过50ms的时间仍会丢弃，是防死亡螺旋取舍。 |
| e2e_multiplayer.py:168第二轮严格2:0断言失败且无实际比分诊断 | :168–173现在严格要求A/B/C三端权威比分相等、P1恰为2分、P2小于2分，且P1为score获胜；不再要求合作物理驱动全过程P2零进球。跨端不一致及胜负比分断言输出实际比分；第二球超时仍保留完整last_snap。第一轮全部通过，但第二轮在:161→:92第二球驱动超时，尚未到达新比分断言。 | **原断言契约和诊断改动成立；整体E2E稳定性未核销，P1保留。** 这是从“必须2:0”调整为“P1先达2分获胜”的合理验收契约变化，不是证明旧2:0结果正确；保留跨端一致及真实获胜硬断言也不足以自动关闭稳定性问题。 |

lastStepAt现在只在真实物理子步开始处更新，onTickSample记录相邻物理步开始的墙钟间隔，而非8ms定时器回调间隔，亦不是单步计算耗时。一次回调补多步时可能有近零间隔，正常过采样调度也会出现约16/24ms间隔；不能用P95/P99替代模拟速度属性检查。代码注释中的“exact 60.00Hz”应理解为严格固定步长累计目标，而非OS定时器或高负载下的硬实时保证。

### 亲自连续两轮完整verify实证

连续执行原命令`bash /home/ubuntu/neon-puck/verify.sh`两次，每轮退出码单独捕获，耗时由开始/结束时间戳差计算。外层记录命令最终退出0仅表示记录完成，**不替代第二轮verify的退出1**。

| 实测项 | 第1轮 | 第2轮 |
| --- | --- | --- |
| 开始时间（UTC+8） | 16:12:02 | 16:13:47 |
| verify退出码 / 耗时 | **0 / 104.730秒** | **1 / 63.072秒** |
| Typecheck / Build / 单测 | PASS / PASS / 7/7 | PASS / PASS / 7/7 |
| HTTP/WS边界 | 6组全部PASS | 6组全部PASS |
| S1–S6 | 全部PASS | 全部PASS |
| S2 Tick P95 / P99 | **23.50 / 24.37ms** | **23.90 / 24.87ms** |
| E2E | **9项全部true** | 第二球驱动超时；没有完整E2E_RESULT |
| 原第6阶段独立探针 | **14/14，failed=0，childExited=true** | **未执行**，完整入口在第5阶段退出 |
| 第7阶段 | PASS，ALL_CHECKS_PASSED: 0 leaks, 100% green! | 未执行；EXIT trap后另行检查生命周期洁净 |
| 第二轮后独立补测 | 不适用 | 原`node tests/adversarial_probe.mjs`退出**0**；**14/14，failed=0，childExited=true**；自建隔离端口41145，默认winScore=5 |

补测用于补足第二轮探针证据，**不将第二轮完整门禁改写为通过**。两轮S2均正常玩家误杀0；原边界包含畸形HTTP、Origin/TLS代理、恶意/超大WS、UTF-8/观战隔离、三类应用Ingress洪泛及health存活。第一轮S3正常玩家收到47快照，S4令牌竞争赢家1且旧连接4002，S5倒计时1次、timer=1，S6房间/连接/timer回收后均0；这些不扩展为所有慢消费者必被驱逐的证明。

#### E2E全部9项逐项记录

| E2E键 | 第1轮 | 第2轮 |
| --- | --- | --- |
| spectator_readonly | true | 已执行并通过局部断言；无最终汇总 |
| full_match_and_sync | true | **FAIL**：第二球驱动超时，未进入最终三端比分/胜负检查 |
| rematch_reset | true | 未执行 |
| reload_seat_resume | true | 未执行 |
| disconnect_grace_and_forfeit | true | 未执行 |
| mobile_no_overflow | true | 未执行 |
| narrow_320_overlay_clickable | true | 未执行 |
| expired_room_browser_exit | true | 未执行 |
| zero_browser_errors | true | 未执行最终断言，不能声称零错误通过 |

第二轮失败栈：`main():161 → score_goal_for_p1():92`，`AssertionError: Timed out scoring goal 2 for P1`。诊断末帧为`phase=PLAYING, tick=1104, score={p1:1,p2:1}, winner=null, winReason=null`，双方connected=true、spectatorCount=1；冰球为`x=594.3835,y=131.5667,vx=625.4234,vy=199.7999`，P2在(880,80)，P1在约(382.8165,75.9804)。这比R2的无诊断比分断言明确：脚本在16秒期限内未完成第二球，且P2确曾得1分。**证据没有证明服务端计分错误，也不足以单凭末帧确定全部控制策略根因**；不能把尚在PLAYING的1:1称作比分同步失败或已正确结束。

#### 14项独立对抗探针

下列各项均在第1轮原第6阶段及第二轮后独立补测中PASS：HTTP畸形URL/编码/query/HEAD；重复/非标准Origin；非法数值及深层JSON；WAITING rematch/input/emote观察；同Socket反复建房/切房零幽灵；双断线错峰重连；双断线仅一人恢复判胜；满房失败加入保留原席位；同房跨席位恢复无双占；200连接硬墙及第201个503且原局继续；输入洪泛/表情冷却隔离；观战传输重连重订阅；过期玩家恢复清会话；高速物理角度/倒角/门柱。两次物理结果各为468组、110103步、246进球、NaN=0、非进球逃逸=0。

### 单行无副作用Node累计检查

独立单行`node -e`读取原`room.ts`的完整onTick方法体，在内存去除TS类型标注，读取TICK_HZ=60，以受控performance.now直接执行该控制流；物理事件返回空数组、广播和采样设为空操作，以隔离累计语义。没有启动服务、创建timer、写项目文件或改生产方法。分别输入60次16ms（总960ms）、125次8ms（总1000ms）、一次250ms长帧，三个精确assert均通过，退出0：

```json
{"source":"server/room.ts:onTick","hz":60,"ticks960ms":57,"ticks1000ms":60,"ticks250ms":3}
```

1000ms结果指分帧累计，不是把1000ms单帧绕过50ms钳制。该实验仅验证累计控制逻辑，完整物理另由单测及468组探针覆盖。此前只读表达式有函数包装及依赖注入错误，修正后完成上述断言；这些为评审实验构造错误，不是产品失败，未改项目源码。

### 生命周期与证据索引

16:15:44（UTC+8）全部运行及补测结束后，亲自请求`http://127.0.0.1:3000/health`得到**HTTP 200**、`ok=true, winScore=5, activeRooms=0, activeConnections=0, activeTimers=0, matchmakingQueue=0, droppedSnapshots=0`。`ss`确认**3101–3105均无残留监听**；`ps`全系统未发现Z状态僵尸进程，亦无E2E、探针、测试服务或headless Chromium残留。仅保留既有3000预览服务PID18855，未停止预览或平台浏览器；补测自建服务childExited=true。

临时实证日志为`/tmp/neon-delta3-verify-1.log`、`/tmp/neon-delta3-verify-2.log`、`/tmp/neon-delta3-results.log`、`/tmp/neon-delta3-round2-supplement-adversarial.log`、`/tmp/neon-delta3-accumulator.log`、`/tmp/neon-delta3-integrity.log`、`/tmp/neon-delta3-final-lifecycle.log`；本节已摘录关键证据，不将/tmp作为永久交付依赖。

### Initial → R1 → R2 → Final客观六维评分

仍使用相同1–5 rubric。两轮一绿一红不支持工程稳定性恢复4分；严格累计修复虽核销，也不自动提升其他维度到生产级5分。

| 维度 | Initial | R1 | R2 | Final | 最终证据与保留扣分 |
| --- | ---: | ---: | ---: | ---: | --- |
| 产品审美与交互判断 | 3 | 4 | 4 | **4** | 首轮窄屏可点击、过期退大厅及正常完整闭环通过；第二轮后续UX未执行，不重复冒称通过；HUD非全阶段/tick进度监测。 |
| 工程实现与调试能力 | 3 | 4 | 3 | **3** | 真实连续入口仍一绿一红；诊断增强且两次探针14/14、零残留，但第二球控制超时意味着可复现稳定门禁仍未关闭。 |
| 技术设计与架构能力 | 3 | 4 | 4 | **4** | 严格累计及物理步采样职责成立，原子切房/角色恢复探针未退；50ms丢时、简化网络预测及单进程内存边界保留。 |
| AI辅助开发与效率 | 3 | 4 | 4 | **4** | 两处最小修改可追踪，真实断言和失败诊断保留；不把修改数量或文档“稳定”当作证据，不背书历史审批和实际开发耗时。 |
| 时间规划、优先级与范围控制 | 4 | 4 | 4 | **4** | 只定向修两处，未扩展账号/天梯/集群；本评审未越权修脚本，对未闭门禁如实停止与交回决策。 |
| 异常、安全、隐私与产品边界 | 2 | 4 | 4 | **4** | 两轮边界洪泛及两次状态/物理探针通过；原生WS控制帧、HTTP/Upgrade及分布式洪泛、高RTT、令牌持有式恢复、无认证/持久化仍非本轮覆盖。 |

**Final均分：(4+3+4+4+4+4)/6=3.83/5.00。轨迹：Initial 3.00 → R1 4.00 → R2 3.83 → Final 3.83。** 没有新检出的P0；原强补步偏差核销；**P1 E2E稳定性仍开放**，失败形态由R2结束后的比分断言转为本轮第二球超时。长帧丢时、实时调度抖动和既有结构性P2继续保留。

### 最终冻结交付结论

**可保持“限定范围、真实联机面试原型”演示交付，但不通过“连续两轮完整verify全绿”的稳定冻结门禁；不能给出无条件最终冻结通过。** 第一轮全绿、严格累计属性通过、两次14/14与最终生命周期洁净是真实成绩，不能抵消第二轮退出1。应由开发者/主控依据完整last_snap决定是否另行授权有限修复控制策略；本评审不擅自延长超时、重跑择绿或改生产/测试代码。若选择在已知问题下冻结演示版本，必须明确记录该稳定性P1为接受风险，而不是核销。初评、R1、R2全部历史结论和失败记录保留，不覆盖、不消隐。

## Delta Re-Verify #4（E2E 稳定性收口终评）

评审日期：2026-12-28；全新上下文独立审阅及实测窗口为 **16:27–16:32（UTC+8）**。本轮读取了现有 E2E、完整 `verify.sh`、初评至 Re-Verify #3 的历史记录及同一六维 rubric，只执行验证和追加本节。未修改任何业务或测试源码。运行前对 `server/`、`client/`、`shared/`、`tests/` 全部文件及 `verify.sh` 保存 SHA-256，运行后逐项校验退出 **0**。`dist/` 更新属于原验证构建输出。仓库目录没有 Git 元数据，源码未改结论使用指纹核验，不使用 Git 差异推断。

### E2E 改动真实性与断言严谨度

**独立审阅结论：真实双人输入驱动、无 Mock、无比分或终态注入；核心完整对局验收没有降级为假成功。** `play_until_finished()`（19–93 行）通过真实 Chromium 两个隔离上下文的 `mouse.move/down/up` 操作球拍及 Pulse Dash。`evaluate()` 仅调用 `window.__NEON_PUCK_DEBUG__()` 读取状态。核对 `client/App.tsx:89–101`，该接口暴露网络状态及当前权威快照引用，没有测试用修改比分、切换 phase 或直接结束对局入口。脚本没有 route 拦截、伪造 WebSocket 消息、修改游戏状态或跳过异常断言。

控制策略由单向强迫 P1 获胜改为：球在左半场时 P1 击向右门，球在右半场时 P2 击向左门；另一名玩家暂时让开球门。双方真实参与，但这是目标导向的自动化对打，不是随机竞技/防作弊验证。允许任一方合法先达 2 分符合“真实完整比赛并权威同步”的验收目标，取消指定 P1 胜者不是取消得分正确性要求。

当前 Step 4（147–166 行）必须观察 `GOAL_PAUSE` 后才接受 `FINISHED`，随后等待 A/B 的结束弹层。硬断言包括：A/B/C 三端比分完全一致；胜者属于 `p1/p2` 且三端胜者完全一致；`score[winner] == 2`；A 端权威快照 `winReason == "score"`；A 端 `stats.rallyCount >= 1`；两名玩家 RTT 均大于 0。后续双确认再战归零、刷新恢复席位、掉线宽限判负并返回大厅、390px 无横向溢出、320px 等待按钮可见可点击、过期恢复清会话并返回大厅、零浏览器错误均保留。本轮两次实跑都到达这些后续检查。

期限由 R3 记录的 16 秒变为当前整场 20 秒；这是可见的控制等待预算调整，超时仍抛出带完整 `last_snap` 的错误，未加入自动重试或吞异常。本轮通过同时依赖真实物理击球、合法得分及闭环硬断言，不只依赖增加等待时间。当前汇总没有输出实际最终比分与胜者；通过证明它们满足断言，本评审不编造每轮具体比分。C 端没有独立的 `phase == FINISHED` 检查，B/C 也没有独立检查 `winReason` 与 `rallyCount`；现有三端比分/胜者一致满足指定门禁，补齐三端终态字段可作为 P2 测试强化。`saw_goal_pause` 证明至少一次阶段跃迁，不覆盖逐球所有事件序列。

### 连续两轮完整 verify：14/14 阶段均通过

亲自串行执行两次原命令 `bash /home/ubuntu/neon-puck/verify.sh`，没有改入口、独立补跑失败项或择绿重跑。外层记录器逐轮捕获子进程返回码，并依据原七个阶段标题记录单调时钟耗时。阶段耗时包含该阶段隔离服务启动/停止，非单项测试净耗时。`verify.sh` 保留 `set -euo pipefail`；前一阶段成功才会进入下一阶段，阶段 1–6 返回码由此与成功输出共同确认，阶段 7 与套件返回码共同确认。

| 阶段 | 第 1 轮：退出码 / 耗时 | 第 2 轮：退出码 / 耗时 | 核心真实结果 |
| --- | --- | --- | --- |
| 1. Typecheck / Production Build | **0 / 7.230 秒** | **0 / 7.637 秒** | `tsc --noEmit`、客户端 Vite 和服务端 esbuild 全部通过；Vite 构建分别 1.32 / 1.41 秒 |
| 2. 物理/安全/协议单测 | **0 / 0.297 秒** | **0 / 0.310 秒** | 每轮 **7/7**，fail=0、skipped=0、todo=0 |
| 3. HTTP/WS 边界探针 | **0 / 3.586 秒** | **0 / 3.600 秒** | 每轮 **6/6** 结果 PASS，含畸形请求、Origin/TLS、恶意/超大 WS、UTF-8/观战隔离、全路径应用 Ingress 洪泛及健康存活 |
| 4. S1–S6 并发压测 | **0 / 23.151 秒** | **0 / 23.172 秒** | 每轮 **6/6** `pass=true`，正常玩家误杀 0，回收后房间/连接/timer 全部 0 |
| 5. 多浏览器真实 E2E | **0 / 32.459 秒** | **0 / 38.194 秒** | 每轮 **9/9** 汇总字段全部 true，完整比赛硬断言与后续闭环全部执行 |
| 6. 独立对抗探针 | **0 / 32.336 秒** | **0 / 32.343 秒** | 每轮 **14/14**，failed=0、childExited=true |
| 7. 进程树零泄漏 | **0 / <0.001 秒** | **0 / 0.002 秒** | 每轮输出 `ALL_CHECKS_PASSED: 0 leaks, 100% green!` |
| 完整入口 | **0 / 99.063 秒** | **0 / 105.261 秒** | 每轮阶段通过率 **7/7 = 100%**，连续两轮 **14/14 = 100%** |

第一轮开始 **16:28:16.576**，第二轮开始 **16:29:55.673**；两次原套件退出码均为 **0**，不是外层记录器退出码代替套件结果。

两轮 E2E 的相同真实输出为：

```text
E2E_MULTIPLAYER_RESULT: {"spectator_readonly": true, "full_match_and_sync": true, "rematch_reset": true, "reload_seat_resume": true, "disconnect_grace_and_forfeit": true, "mobile_no_overflow": true, "narrow_320_overlay_clickable": true, "expired_room_browser_exit": true, "zero_browser_errors": true}
ALL_CHECKS_PASSED: 0 leaks, 100% green!
```

S2 基准物理步间隔 P95/P99 第一轮 **17.72/24.41ms**，第二轮 **23.71/24.55ms**；存在调度抖动，未出现正常连接误杀。两轮 S3 正常玩家均收到 **47** 个快照，仅作慢端隔离证据；S4 令牌竞争均只有 **1** 名赢家、旧连接以 **4002** 驱逐；S5 均只启动一次倒计时且 timer=1；S6 清理后 rooms/conns/timers 均 0。

独立 14 项每轮均全部执行并通过，涵盖原四项网络状态缺陷、双断线恢复、200 连接硬墙及第 201 个 503、洪泛隔离和高速物理。每轮物理结果均为 **468** 组初态、**110103** 步、**246** 次进球，NaN=0、非进球逃逸=0。没有跳过、替换或软化旧失败回归。

### 预览保活与零残留

每轮结束后分别在 **16:29:55**、**16:31:40** 检查 `curl -sf http://127.0.0.1:3000/health`，均得到 **HTTP 200**。最终 **16:31:51** 再次检查为 HTTP 200，`ok=true, winScore=5, activeRooms=0, activeConnections=0, activeTimers=0, matchmakingQueue=0, droppedSnapshots=0`。3000 的既有预览进程始终为 **PID 18855**，未被停止或替换。

两轮之后及最终 `ss -ltnp` 均确认 **3101–3104 无监听**。`ps` 核查未发现测试服务、E2E/探针或 headless Chromium 残留；最终全系统无 Z 状态僵尸进程。唯一相关游戏服务为既有 3000 预览。零残留同时有原脚本进程组检查和独立端口/进程检查支撑。

临时原始证据：`/tmp/neon-delta4/verify-1.log`、`/tmp/neon-delta4/verify-2.log`、`/tmp/neon-delta4/results.json`、`/tmp/neon-delta4/lifecycle-1.log`、`/tmp/neon-delta4/lifecycle-2.log`、`/tmp/neon-delta4/source-before.sha256`、`/tmp/neon-delta4/integrity.log`。关键结果已经摘录到本节，临时日志不是永久交付依赖。

### Before → After 六维复评分数

沿用同一 1–5 rubric：4 分表示完整闭环、干净执行、仅余 P2 边界。本轮收口提升 D2 一项，其他维度维持已证实的 4 分；两次回环通过不支持生产级 5 分。

| 维度 | Initial | Re-Verify #1 | Re-Verify #3 | Re-Verify #4 终评 | 变化依据与保留扣分 |
| --- | ---: | ---: | ---: | ---: | --- |
| D1 产品审美与交互判断 | 3 | 4 | 4 | **4** | 两轮窄屏、结束返回大厅及过期恢复真实浏览器闭环通过；HUD 新鲜度主要覆盖 PLAYING，未做全阶段/tick 进度保证 |
| D2 工程实现与调试能力 | 3 | 4 | 3 | **4** | 两轮原入口都退出 0，真实双人完整比赛硬断言全部执行，14/14 独立探针双轮通过且零残留；物理控制脚本仍为启发式，仅有本次两轮稳定性样本 |
| D3 技术设计与架构能力 | 3 | 4 | 4 | **4** | 原子切房、单连接单席位、恢复终态回收回归未退；本轮未改业务代码，沿用 R3 严格累计核销证据；50ms 丢时及简化预测保留 |
| D4 AI 辅助开发与效率 | 3 | 4 | 4 | **4** | 最小测试策略调整保留真实验收与失败诊断，独立复核不择绿；历史实际开发耗时及人类审批仍依文档，未新增独立绩效证据 |
| D5 时间规划、优先级与范围控制 | 4 | 4 | 4 | **4** | 本轮仅收口唯一稳定性项，无账号/集群/天梯扩张；精确执行两轮后停止，没有无界打磨 |
| D6 异常、安全、隐私与产品边界 | 2 | 4 | 4 | **4** | 双轮边界、洪泛、状态和物理探针均绿；原生控制帧、HTTP/Upgrade、多连接分布式洪泛及公网高 RTT 不在认证范围 |
| **均分 / 5** | **3.00** | **4.00** | **3.83** | **4.00** | **(4+4+4+4+4+4)/6 = 4.00** |

评分轨迹：**Initial 3.00 → Re-Verify #1 4.00 → Re-Verify #3 3.83 → Re-Verify #4 4.00**。Re-Verify #2 的历史 3.83 及所有先前失败记录保持不变。

### P0 / P1 / P2 收敛与冻结标准

**P0：本轮未检出阻断项。** 核心真实联机闭环、隔离服务健康及既有预览均正常。

**P1：E2E 稳定性在指定“连续两轮完整 verify”门禁范围内核销。** 本次没有第二球超时或终态断言失败；指定门禁两轮均全阶段通过。前序失败仍保留为历史实证，不将两轮成功表述为永久消除所有偶发时序风险。本轮无新开放 P1。

**P2：保留后续边界，不扩大冻结范围。** 自动化对打为启发式且观察窗口有限，缺少长期多随机种子、跨浏览器及公网网络质量统计；可加强三端 phase/胜因与逐球跃迁断言、成功比分诊断。stale 未覆盖所有阶段或验证 tick 前进，EMA 时钟校准依赖 RTT/2 假设，客户端采用预测/平滑而非完整输入重放。严格 accumulator 超过 50ms 的丢时与调度抖动是已有取舍，P95/P99 是物理步开始间隔而非计算耗时。应用 Ingress 桶不覆盖全部原生控制帧/解包/HTTP/Upgrade 工作量，200 连接墙不是 IP 级/分布式 DDoS 防护；TokenBucket 的 Date.now 时钟边界仍保留。单进程内存、重启失房、房间码非身份认证、持有令牌可恢复及合法输入自动化不防作弊仍是结构性范围。昵称 UTF-16 与码点语义差异、S3 未证明所有慢端被驱逐亦继续保留。真实过期 E2E 使用隔离服务 1.5 秒宽限，未额外重复默认 15 秒或全部设备组合。

**最终结论：达到“限定范围、真实联机面试原型”的交付冻结标准，并通过指定的连续两轮完整 verify 全绿稳定门禁。** 可冻结该范围版本，终均分 **4.00/5**；保留上述 P2 与历史失败记录，不给出公网生产安全、长期零抖动或穷尽输入保证。
