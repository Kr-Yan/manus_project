# Test Plan, Verification & Debug Log — NEON PUCK

## 1. Reproducible Verification Command
```bash
bash /home/ubuntu/neon-puck/verify.sh
```
覆盖范围（7 阶段，已连续 2 轮 100% 全绿）：TypeScript 类型检查与全量生产构建 → 物理/安全/协议单元测试（7/7）→ HTTP/WS 边界安全探针 → S1–S6 高频并发压力测试 → 三独立浏览器（P1 + P2 + 观战 + 刷新重连 + 掉线判负 + 390px/320px 窄屏弹层可点击性）真实 Playwright E2E → 独立评审 14 项状态机与边界对抗探针（`tests/adversarial_probe.mjs`）→ 进程组（`setsid` PGID）零泄漏核验。

## 2. Test Matrix & Observed Results

| ID | Category | Scenario | Expected | Actual Status |
| :--- | :--- | :--- | :--- | :---: |
| U1–U5 | Happy / Edge | 半场越界与速度钳制、四角 45° 斜坡防卡球、3s 低速停滞避墙微推、失分方发球与充能复位、2x sub-step 无穿模与 1.8s 急推冷却 | 7/7 物理与协议安全单测通过 | PASS |
| U6–U7 | Security | TLS 终止反代精确 Origin 比对（拦截前缀绕过、XFH 伪造、畸形 Host/Origin）、`timingSafeEqual` 重连令牌校验、JSON 标量/原型链污染/多字节 UTF-8 昵称截断 | 非法输入全部拦截、UTF-8 按码点截断至 16 字 | PASS |
| B1–B2 | Security | 畸形 HTTP Host (`http://[localhost`)、路径穿越 (`/../package.json`, `/%2e%2e/package.json`)、空字节 `%00`、非法方法 `POST /health`、7 类非法 WS Origin 升级 | 全部返回规范 `400/403/405`，零 HTTP 500，合法反代 `https://` Origin 放行 | PASS |
| B3–B4 | Edge / Security | 畸形 WS JSON、标量载荷、超 2KB 帧（`1009`）、二进制帧、协议版本错（`4003`）、空串/1-byte/中文+Emoji 昵称、观战者尝试 `input`/`emote`/`rematch` | 全部返回规范结构化错误码与关闭码，观战者严格只读 | PASS |
| B5 | Security / Ingress | 畸形 JSON 洪泛 + `ping` 洪泛 + 非法二进制帧洪泛 + `hello` 洪泛 + 字节令牌桶洪泛（解析前置统一连接级帧/字节令牌桶） | 全路径触发 `RATE_LIMITED` 并在违规达阈值后以 `4008` 断连，服务端健康不受影响 | PASS |
| S1 | Concurrency | 20 并发抢座同房 + 4 等待玩家掉线清幽灵房 + 20 并发 `quick_match` | 精确 `2` 玩家 + `6` 观战 + `12` `ROOM_FULL`；`0` 幽灵房；精确配对 `10` 房 | PASS |
| S2 | Concurrency | 16 满员并发房（48 连接）：2 洪泛房 300 msg/s + 乱序 `seq` vs 14 基准房 30Hz | 洪泛全数触发 `RATE_LIMITED`/`4008`，基准房 0 误杀，`Tick P95=17.96ms`、`P99=18.50ms` | PASS |
| S3 | Concurrency | 2 正常玩家 + 6 暂停读缓冲的慢观战者隔离测试 | 正常玩家快照持续送达（45–47 帧），进程 RSS 无上涨（`-7.24MB ~ -7.33MB`）；慢端不拖累房间广播 | PASS |
| S4 | Security / Race | 5 伪造令牌 + 1 合法令牌并发重连；随后 2 并发使用同一轮换令牌抢占 | 5 伪造拒绝、接管即轮换令牌、双活仅 1 胜出、旧 Socket 以 `4002` 立即驱逐 | PASS |
| S5 | Concurrency | `FINISHED` 态双方各并发连发 10 次 `rematch` | 仅触发 1 次 `COUNTDOWN`，比分原子归零，`activeTimers === 1` | PASS |
| S6 | Resource / Leak | 64 房全局硬上限（第 65 房 `SERVER_ROOM_LIMIT`）+ 100 轮建毁房 Churn | 回收后 `activeRooms=0`, `activeConnections=0`, `activeTimers=0`, `matchmakingQueue=0`, `heapDelta=0.37MB` | PASS |
| E1–E6 | E2E (Real Browsers) | 三独立 Chromium 上下文（P1/P2/观战）完整对局至 `2:0` → 双确认 `Rematch` 复位 → 页面刷新 `sessionStorage` 原位重连 → 对手断连 1.5s 倒计时判负 → `390×844` 与 `320×844` 窄屏弹层按钮可见可点击性断言 | 连续 2 轮全闭环通过，零 `console.error`，零 `pageerror`，零横向溢出，`320px` 等待按钮完整可见且点击可退回大厅 | PASS |
| E7 | E2E (Real Browser) | 真实 Chromium 过期房间恢复：对局中标签页保留 `sessionStorage` 且房间超宽限过期后重返页面 | 自动 `resume_seat` 收到 `ROOM_NOT_FOUND`、清空 `sessionStorage`、退回大厅并展示错误提示条，零浏览器报错 | PASS |
| A1–A14 | Independent Probe | `tests/adversarial_probe.mjs` 14 项状态机/安全/物理对抗断言（失败切房保旧局、同房跨席位 resume 零幽灵引用、观战重连重订阅、过期房间清会话退大厅、200 连接硬墙、468 组极速物理无逃逸） | 14/14 全绿（`passed: 14, failed: 0`），连续 2 轮通过 | PASS |
| L1 | Lifecycle (I4) | `setsid` 隔离进程组 `SIGTERM` 优雅回收核验 | 所有测试服务端进程组 cleanly exit，0 残留 | PASS |

## 3. Real Debugging Log

- **Issue 1（门禁 2 视觉自检）**: 浏览器首次实跑捕获 `/favicon.ico` 404 `console.error`，且 `1280×800` 对局态画布高度超出首屏导致底部快捷表情与脉冲急推栏需滚动可见。
  - **Root Cause**: `index.html` 未声明内联图标，且 `.stage-wrap` 仅设置了宽度 `100%` 未受 `100dvh` 约束。
  - **Fix & Regression Check**: 在 `index.html` 加入零外链内联 SVG 霓虹冰球图标，在 `client/index.css` 为 `.match-stage .stage-wrap` 增加 `max-width: min(100%, calc((100dvh - 185px) * 5 / 3))`；复测 `errors = []` 且整屏完整展示。

- **Issue 2（物理与状态机代码审阅）**: 审阅发现 4 处边界缺陷：① 低速 3s 停滞微推未避开近墙可能反推回墙；② 双人同时掉线后若先回来一人而 `disconnectedSeat` 恰好匹配，会提前恢复倒计时；③ 跨房发送错误 `resumeToken` 若未前置只读校验存在副作用风险；④ 一次性 `setTimeout` 回调触发后未置 `null` 导致 `activeTimers` 计数虚高。
  - **Root Cause**: 状态机仅比对单个 `disconnectedSeat` 未检查双方在线态，且定时器字段仅在 `clear*` 时置空。
  - **Fix & Regression Check**: 在 `server/physics.ts` 增加四壁距离感知脱困方向并在发球时复位充能；在 `server/room.ts` 改为双方同时在线才恢复倒计时、新增只读 `hasValidResumeToken()`、在所有 `setTimeout` 回调首行置 `null`；在 `server/manager.ts` 拦截同房重复 `join_room`（`ALREADY_IN_ROOM`）。全部由 U1–U7、S4、S5、S6 回归通过。

- **Issue 3（边界探针 `B1`）**: 发送编码路径穿越 `/%2e%2e/package.json` 返回 `404` 而非显式 `403`。
  - **Root Cause**: WHATWG `new URL()` 在进入 `resolveStaticFile` 前自动规范化了 `%2e%2e` 段为 `/package.json`。
  - **Fix & Regression Check**: 在 `server/index.ts` 对原始 `req.url`（去 query）前置解码检查 `..` 段与 `%00` 空字节，显式拦截返回 `403`/`400`；重跑 `tests/boundary_probe.mjs` 100% 通过。

- **Issue 4（并发压测 `S1B` 与 E2E 第 2 球）**: ① 压测中 4 个连接同微秒发 `quick_match` 并立刻 `terminate()`，导致 WS 帧先于 TCP RST 到达与正常玩家配对进入 `COUNTDOWN`；② E2E 中进球后「失分方发球」将球发往 P2 半场，而原脚本让 P2 静止在角落未回球导致第 2 球超时。
  - **Root Cause**: 测试脚本时序未区分“等待期掉线清幽灵房”与“已配对后掉线进宽限期”，以及 E2E 未模拟 P2 接发球回传。
  - **Fix & Regression Check**: 将 S1B 拆分为等待期掉线清零断言 + 20 存活并发配对断言，在 `tests/e2e_multiplayer.py` 让 P2 接发球主动回传中路形成双人对打；重跑 `bash verify.sh` 全部 6 阶段 100% 全绿。

- **Issue 5（独立评审 Gate 3 精修：6 项 P1 红转绿）**:
  - **P1-1 失败切房先离旧局**: `server/manager.ts` 原先在 `join_room`/`create_room`/`quick_match` 中先调用 `leaveCurrentRoomIfAny(client, true)` 再校验目标满房或全局 64 房上限，导致 `ROOM_FULL`/`SERVER_ROOM_LIMIT` 破坏原对局。
    - **Fix**: 在 `server/room.ts` 新增纯只读 `canJoin(spectateIfFull)` 与 `wouldDisposeOnLeave(client)`，在 `server/manager.ts` 严格执行“校验（零副作用）→ 提交”两阶段切房事务。
  - **P1-2 同房跨席位 `resume_seat` 留下幽灵连接**: 同一 Socket 持对方合法令牌同房恢复席位时未解绑旧席位 `socket` 引用，导致断连后旧席位仍显示 `connected: true`。
    - **Fix**: 在 `server/room.ts` `resumeSeat()` 中先清理同房观战或旧席位引用（严格维护 `1 Socket ↔ ≤1 Seat` 不变量），若在活动对局中空出旧席位则转入 `PAUSED_DISCONNECT`，并在双人断连分支补发快照给观战者。
  - **P1-3 / P1-4 客户端观战重连冻结与过期房间卡死旧画面**: `client/net.ts` 重连仅恢复玩家 `activeSession` 且收到 `ROOM_NOT_FOUND` 时因 `inRoomCode` 未清而未清理会话或回调 `onRoomLeft`。
    - **Fix**: 新增 `spectatorRoom` 与 `awaitingRecovery` 状态；重连按玩家令牌 → 观战重订阅 → 待发队列顺序恢复；恢复阶段遇 `ROOM_NOT_FOUND`/`INVALID_RESUME_TOKEN`/`ROOM_FULL` 时清 `sessionStorage`、置空 `inRoomCode` 并触发 `onRoomLeft` 退回大厅同时保留错误提示。
  - **P1-5 `320px/390px` 窄屏弹层按钮裁切**: `5:3` 画布容器 `overflow: hidden` 裁切超高等待卡片。
    - **Fix**: 在 `client/index.css` `@media (max-width: 640px)` 下将 `.overlay` 切换为视口居中可滚动层（`position: fixed; inset: 0`），并在 `tests/e2e_multiplayer.py` 新增 `320×844` 按钮 bounding-box 可见性与点击断言。
  - **P1-6 E2E 第 2 球偶发超时**: `GOAL_PAUSE` 复位 P2 在 `(830, 300)` 后再移开易斜擦中路发球产生高速纵向弹跳。
    - **Fix**: 在 `GOAL_PAUSE` 期间对准中路回传并加入 `60ms` 速度前置预测，`bash verify.sh` 连续 2 轮 7 阶段 100% 全绿。

- **Issue 6（Round 2 五项定向加固 + E2E 第 2 球终极收口）**:
  - **5 项定向加固**: ① 在 `server/index.ts` 与 `server/manager.ts` 实现解析前置的统一连接级 Ingress 帧/字节双令牌桶（140 帧/秒 + 32KB/秒，覆盖二进制/畸形 JSON/`ping`/`hello`/玩法帧）；② 清除未生效的 `handshakeDone` 死状态并明确 `hello` 为可选版本协商与时钟探针；③ 在 `client/net.ts` 与 `client/App.tsx` 解耦传输在线、房间恢复与快照新鲜度（`live` / `resuming` / `stale` / `reconnecting` / `disconnected`）；④ 在 `server/room.ts` 采用 `performance.now()` 2x 过采样严格 fixed-timestep accumulator + 客户端 `serverClockOffsetMs` 倒计时时钟校准；⑤ 在 `tests/e2e_multiplayer.py` 新增真实浏览器过期房间恢复自动退回大厅 E2E（`E7`）。
  - **E2E 第 2 球彻底收口**: 独立复核 #3 发现原测试脚本强迫 P1 单向 2:0 获胜与公平发球 `vy=±85` 叠加后仍有 1 次超时波动。改为双人真实对打 `play_until_finished` 直至服务端权威 `FINISHED`，保留 `GOAL_PAUSE` 跃迁、三端比分与胜者完全一致、`score[winner]==2`、`winReason=="score"`、`rallyCount>=1` 严格断言；实测单跑 Playwright E2E **连续 5/5（100%）全绿**，随后由全新上下文独立复核 Subagent（Delta Re-Verify #4）连续执行 **2 轮完整 7 阶段 `verify.sh` 全部 0 退出码通过（99.06s / 105.26s）**，终评六维 **4/4/4/4/4/4（4.00/5）**。

## 4. Known Limitations & Next Steps (P2 Scope)
- **极高 RTT（>200ms）跨区预测与输入重放**：当前已完成服务端 `performance.now()` fixed-timestep accumulator 与客户端 `serverClockOffsetMs` 倒计时时钟校准，客户端采用本地预测 + 平滑纠偏；面向跨洲 >200ms 高抖动场景可进一步引入服务端输入序号回放缓冲（Input Replay Buffer）与可调插值缓冲（Snapshot Interpolation Buffer）。
- **可选 `hello` 协商策略**：当前 `hello` 明确为可选版本协商与时钟探针（不再保留未生效的 `handshakeDone` 状态），版本不匹配即 `4003` 关闭；若未来演进为严格强门禁协议，可在网关或首帧状态机强制先 `hello` 后建房。
- **诚实产品边界**：单进程内存房间（重启后需重建，不持久化天梯）；6 位房间码为邀请标识非身份认证；服务端权威杜绝改分、穿墙与冷却绕过，但不声称可阻断合法速度上限内的客户端自动追踪指针脚本；HTML 昵称输入框 `maxLength=16` 为 UTF-16 码元上限，服务端 `sanitizeNickname` 权威按 Unicode 码点截断至 16 字。
