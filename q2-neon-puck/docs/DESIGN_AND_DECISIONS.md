# Design & Key Decisions — NEON PUCK（霓虹气垫球实时联机对决）

## 1. Goal & Scope Control
- **Core User Loop**: 两名真人玩家在浏览器内通过一键「快速匹配」或 6 位房间码/邀请链接（`?room=XXXXXX`）进入同一霓虹气垫球场，经历 3-2-1 方位高亮倒计时、60Hz 服务端权威实时对抗（含脉冲急推与快捷表情）、得分冲刺与赛后双确认「再来一局（Rematch）」，并在断线时凭 Tab 级 `sessionStorage` 令牌在 15 秒宽限期内原位恢复席位。
- **Timebox**: 65 分钟总预算（门禁 1 方案 3m / 骨架协议 8m / 服务端权威引擎 16m / 客户端渲染与四态 UI + 门禁 2 16m / 手感打磨 6m / `verify.sh` + 门禁 3 独立验收与精修 16m）。
- **P0 (Must Ship)**:
  - 大厅三入口：一键快速匹配、创建 6 位无歧义房间码（附复制链接）、输入房间码加入。
  - 完整服务端权威状态机：`WAITING → COUNTDOWN → PLAYING → GOAL_PAUSE → FINISHED`（含 `PAUSED_DISCONNECT` 15 秒宽限窗口与双确认 `Rematch`）。
  - 服务端 60Hz（2x sub-step）气垫球物理引擎：四角斜坡防卡死、中线 3 秒停滞自动微推、进球后朝失分方发球、半场边界与最大移动速度硬钳制、1.8s 脉冲急推冷却权威裁决。
  - 客户端 60 FPS Canvas 霓虹视觉、本地预测 + 延迟外推平滑纠偏、40ms 撞击微停帧闪光、方向性火花、4px 衰减微震屏、进球冲击波、3-2-1 己方 `YOU (P1/P2)` 与半场辉光、实时 `RTT (ms)` HUD。
  - 完备四态 UI（空/等待态、连接/倒计时态、规范报错态、本地重连/对手掉线倒计时态）+ 满员房间最多 6 人只读观战隔离。
  - 工程左移 6 条不变量（I1–I6）与高频并发压测套件（S1–S6）+ 双浏览器 Playwright 真联机 E2E。
- **P1 (Stretch)**:
  - Web Audio 零依赖合成街机音效 + 一键静音切换。
  - 4 枚白名单快捷表情气泡（`NICE!`、`WOW`、`⚡`、`GG`，2s 冷却防刷屏）。
  - 移动端/窄屏触控拖拽与独立「脉冲急推」按钮，无横向溢出。
- **Non-Goals (Explicitly Excluded & Why)**:
  - 账号/数据库/持久化天梯：扩大暴露面且偏离“打开即玩”的核心实时联机闭环，房间诚实限定为单进程内存态。
  - 自由文本聊天/语音：引入内容安全与 WebRTC 信令复杂度，以白名单枚举快捷表情替代。
  - AI 人机冒充真人：严格遵守零 Mock 真联机原则。
  - 多节点分布式集群 / 跨区 Rollback Netcode：超出单机 65 分钟时间盒。

## 2. Architecture Overview

```text
Browser A (P1, Tab A) <---- WS /ws (JSON <= 2KB) ----> Single-Origin Node.js Server (http + ws)
Browser B (P2, Tab B) <---- WS /ws (JSON <= 2KB) ---->   ├─ server/security.ts  (URL Origin / Path / timingSafeEqual / TokenBucket)
Browser C (Spectator) <---- WS /ws (Read-only)  ----->   ├─ server/manager.ts   (Caps 64 rooms / 200 conns, atomic quick-match & cleanup)
                                                         ├─ server/room.ts      (FSM, TimerRegistry, Token Rotation, Backpressure >64KB)
                                                         └─ server/physics.ts   (60Hz 2x sub-step, beveled corners, 3s stall nudge)
                                                         └─ GET /health & static dist/client (strict canonical path containment)
```

- `shared/constants.ts` 与 `shared/protocol.ts` 作为前后端唯一契约源，消除协议与常量漂移。
- 客户端仅上报 `(targetX, targetY, dash, seq)`；服务端权威模拟冰球与双方球拍碰撞、进球判定、得分与状态跃迁，以 30Hz 广播权威快照（含最新 `phase` 与 `score`）并在 `paddle_hit`/`dash`/`goal`/`stall_nudge` 时即时推送事件。
- 客户端使用 `sessionStorage` 按标签页隔离 `resumeToken`，支持同机双标签页不串座与断线后 15 秒内原位重连，每次接管立即轮换新令牌（Token Rotation）。

## 3. Key Decisions & Trade-offs (ADR)

| Decision | Chosen Option | Rejected Alternative | Rationale & Trade-off | Human Override / Note |
| :--- | :--- | :--- | :--- | :--- |
| D1. 核心玩法 | 《NEON PUCK》2D 物理气垫球 + 脉冲急推 + 枚举表情 | Ring Out 碰碰球 / 光轮蛇阵 | 3 秒懂规则、强拉锯感、共享冰球天然展示服务端权威价值，同时兼容鼠键触控 | **Approved (Option A)** + 透镜 B 强化 40ms 微停帧闪光、方向火花、4px 震屏与 3-2-1 `YOU (P1/P2)` 标识 |
| D2. 技术栈与部署 | 单源 Node (`http`+`ws`) + React/TS/Vite + 2D Canvas | Manus Webdev Game (需独立云电脑) | 当前环境无独立云电脑；单源部署零脚手架冗余路由，原生兼容回环与沙箱反代 `wss://` | **Approved (Option A)** + 透镜 A 强化 TLS 终止反代下的精确 `hostname + normalized port` Origin 校验 |
| D3. 联机入口与观战 | 快速匹配 + 6 位房间码/链接 + 满员只读观战（≤6 人） | 仅房间码且满员直接拒绝 | 同时覆盖约战与大厅开局，只读观战可验证角色权限隔离 | **Approved (Option A)** + 透镜 A 要求等待玩家断连时在 `close` 中同步摘除 `quickMatchQueue` 空房 |
| D4. 同步与并发边界 | 服务端 60Hz 权威物理 + 15s 宽限重连 + 令牌轮换 + S1–S6 并发压测 | 客户端上报物理位置 | 彻底消除比分漂移与改分作弊；重连接管即轮换令牌杜绝并发双活与重放 | **Approved (Option A)** + 人类明确要求补充 S1–S6 高频并发压测；透镜 A 增加四角斜坡/3 秒防卡死/失分方发球及仅服务端受限 `MATCH_WIN_SCORE` |

## 4. Edge Cases, Security, Privacy & Product Boundaries
- **Edge & Failure Modes**:
  - 所有外部解析（`new URL`、`JSON.parse`、header/query 解析）均外层 `try/catch` 统一转规范 4xx 或结构化 WS `error`，严禁 HTTP 500 或未捕获 `pageerror`。
  - 物理防卡死：四角 45° 斜坡反弹 + 冰球速度 `< 20 u/s` 持续 `> 3s` 自动避墙微推 + 进球后朝失分方发球。
  - 原子切房与单席位不变量：`create_room`/`join_room`/`quick_match` 严格先执行只读预检（容量/满房/房间上限）再脱离旧房，确保失败零副作用；同房跨席位 `resume_seat` 原子解绑旧席位并进入断线宽限，杜绝幽灵引用。
  - 空/加载/报错/断连四态完备；对手掉线触发 15 秒倒计时暂停，超时判负并可回大厅；等待房玩家掉线时 `ws.on('close')` 同步清理匹配队列防止幽灵房。
- **Security & Privacy Controls**:
  - **Origin 精确校验（兼容 TLS 终止反代）**：使用 `try/catch new URL(origin)` 仅放行 `http:`/`https:`，严格比对 `origin.hostname + normalizedPort(origin)` 与校验后的 `req.headers.host`（不盲信 `X-Forwarded-Host`，禁用 `startsWith`）。
  - **静态资源防穿越**：`path.resolve` + `fs.realpathSync` + `path.relative` 严格限制在 `dist/client` 根内，拦截 `..`、空字节与软链逃逸。
  - **重连令牌与全路径 Ingress 限流**：32 字节 `crypto.randomBytes` 生成 `base64url` 令牌，`crypto.timingSafeEqual` 等长 UTF-8 `Buffer` 比较，接管即轮换；令牌仅存 `sessionStorage`，不入 URL/日志；WS `maxPayload = 2048` 字节；在解析最顶层对全部帧（含二进制、畸形 JSON、`ping`、`hello` 与业务动作）实施连接级全路径限流（`140 frames/s` + `32KB/s`），业务层再叠加输入 `90/s`、控制/表情 `10/5s` 细粒度配额；`hello` 明确为可选版本协商与时钟探针（版本不匹配即 `4003` 关闭）；慢客户端 `bufferedAmount > 64KB` 跳过非关键快照、`> 256KB` 或持续堆积 3 秒主动断连（`4009`）；全局上限 `64` 房间 / `200` 连接。
  - **时钟与步进公平性及 HUD 分层**：服务端 60Hz 物理采用 `performance.now()` fixed-timestep accumulator（单帧钳制 `50ms`、最多 3 步防死亡螺旋）；前端基于 `hello_ack`/`pong`/`snapshot.serverTime` 维护平滑 `serverClockOffsetMs` 对齐全部倒计时；顶部状态灯分层区分传输在线（`connected`）、房间恢复中（`resuming`）与快照停滞（`stale > 1.5s`）。昵称输入在 HTML `<input maxLength=16>` 为 UTF-16 码元上限，服务端 `sanitizeNickname` 权威按 Unicode 码点截断至 16 字。
  - **受限环境参数**：`WIN_SCORE` 正式默认固定 `5`，仅允许服务端受限环境变量 `MATCH_WIN_SCORE`（1–20）供 E2E 加速验证，严禁客户端 WS 消息修改规则。
- **Honest Product Boundaries**:
  - 房间状态存单进程内存，服务重启后既有房间失效，前端提供明确恢复引导而非承诺持久化。
  - 6 位房间码为邀请标识，不构成用户身份认证。
  - 服务端权威防止改分、穿墙、越界与冷却绕过，但在无账号休闲场景下无法阻止合法速度上限内的客户端自动追踪指针脚本。
  - Sandbox 转发域名为临时演示链路，非生产多区托管。

## 5. AI Workflow & Human Judgment Notes
1. **并发压测深化（人类追问）**：在门禁 1 阶段，用户明确要求补充高频并发压力测试具体细节，推动方案新增 S1–S6 量化压测模型（抢座竞态、16 房洪泛跨房隔离、慢消费背压、并发重连令牌轮换、Rematch 幂等、硬墙与 100 轮 Churn 零泄漏）。
2. **双专家透镜架构加固（门禁 1 审批覆盖）**：
   - 透镜 A 指出 Manus Sandbox 反代外层终止 TLS 的 Origin 协议差异，将 Origin 校验精修为 `hostname + normalized port` 精确比对（保留严禁 `startsWith` 与不信任 `X-Forwarded-Host`）；同时补充四角斜坡/3 秒防卡死、同步清理快速匹配幽灵房与仅服务端 `MATCH_WIN_SCORE` 环境变量。
   - 透镜 B 强化了街机即时反馈（40ms 微停帧闪光、方向性火花、4px 衰减微震屏）与 3-2-1 倒计时首秒己方 `YOU (P1/P2)` 半场方位锚定。
