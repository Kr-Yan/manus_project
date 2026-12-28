# Q8 产品宣传视频分镜脚本与素材就绪清单（v2.0 模块化定稿版）

> **核心策略（模块化插槽架构）**：将 75 秒宣传片拆分为 **「已锁定主模块（Hook + SOP 引擎 + Q5 / Q3 / Q6 实拍精剪）」** 与 **「4 个标准化预留插槽（Slot 4: Q1 / Slot 5: Q2 / Slot 6: Q4 / Slot 7: Q7）」**。已完工的 3 个硬核项目此刻即可定稿镜头、运镜焦点与字幕；其余 4 个项目一旦终审冻结，只需按插槽 JSON 替换最终截图与分数数字，即可一键渲染 1080p 60fps MP4 成片，零返工。
> **总时长**：**74 秒**（1920×1080 · 60fps · 116 BPM 精密电子节拍 · 中文自然工作室口播 + 极简中英双语视觉标题）
> **素材存放目录**：`/home/ubuntu/sprint-sop/q8-assets/`（已拉取 **11 张真实产品实拍图**，零 AI 假 UI）

---

## 一、全片 7 作品画面素材就绪总表

| 模块 / 插槽 | 对应作品 | 镜头预算 | 当前素材状态 | 本地实拍文件路径（已核验分辨率） | 待补齐项（极轻） |
| :---: | :--- | :---: | :---: | :--- | :--- |
| **LOCKED-1** | **Q5: MCP Terminal Controller** | `6.5s` | 🟡 需补 1 张 1080p 界面/终端同屏图 | Q5 交互式 Playground 网页 + 真实 `verify.sh 26/26` 终端输出 | 终审完截取 Q5 网页 + 终端 1920×1080 合图（1 分钟） |
| **LOCKED-2** | **Q3: LoomHarness** | `7.0s` | 🟢 **已定稿（已视觉验片）** | `/home/ubuntu/sprint-sop/q8-assets/q3_loom_workbench.webp` (`893×768`) | 可选：从 8787 实机补 1 张 1920×1080 高清版 |
| **LOCKED-3** | **Q6: CipherPeer P2P** | `7.5s` | 🟢 **已定稿（已视觉验片）** | `q6_cipher_wiretap.png` (`1360×840`)<br>`q6_cipher_p2p.png` (`1360×840`)<br>`q6_cipher_lobby.png` (`1360×840`) | 仅终审完填入最新分数 |
| **SLOT-4（预留）** | **Q1: VoxType 语音桌面端** | `6.0s` | 🟢 **已有 2 张实拍图待命** | `staged/slot4_q1_hud.png` (`1280×800`)<br>`staged/slot4_q1_injected.png` (`1280×800`) | 终审完回填最终分 + AT-SPI2 密码拦截数据 |
| **SLOT-5（预留）** | **Q2: NEON PUCK 联机游戏** | `6.0s` | 🟢 **已有 2 张实拍图待命** | `staged/slot5_q2_playing.png` (`1280×800`)<br>`staged/slot5_q2_lobby.png` (`1280×800`) | 终审完回填最终分 + `60Hz P95=17.67ms` |
| **SLOT-6（预留）** | **Q4: Chrome Side Panel Agent** | `6.0s` | 🟢 **已有 3 张实拍图待命** | `staged/slot6_q4_highlight.png` (`1200×820`)<br>`staged/slot6_q4_approval.png` (`360×780`)<br>`staged/slot6_q4_target_changed.png` (`360×780`) | 终审完回填最终分 + `25/25` 探针数据 |
| **SLOT-7（预留压轴）** | **Q7: ShipGate MCP（BYOI）** | `11.0s` | ⏳ **编码中，预留压轴主位** | `staged/slot7_q7_red.png`（预留）<br>`staged/slot7_q7_green_radar.png`（预留） | Q7 门禁 2/3 出图后直接填入「v1 红灯 → v2 全绿雷达」双图 |

---

## 二、已锁定模块逐镜精设计（Opening + SOP + Q5 / Q3 / Q6）

### 镜头 01｜开场强冲突 Hook（`00:00 – 00:07`，7.0s）
- **视觉画面**：深空暗底 `#070B14`，中央终端高速生成代码后弹出巨大绿色 `✓ AI Self-Test Passed`；第 3.2 秒节拍重音「咔哒」切红光，三条真实实测漏洞日志从左右滑入冲击画面：`[FAIL] os.link sandbox escape`、`[FAIL] 20x async replay`、`[FAIL] HTTP 500 on malformed URL`。
- **大字叠加**：`AI 写得快 ≠ 能上线` / 副标 `Fake Green → Real Red`
- **口播旁白**：“AI 五分钟就能写完代码、跑通自己的测试。但真正决定产品能不能上线的，从来不是 Happy Path，而是阴影里的并发、边界与安全逃逸。”
- **音效**：键盘极速敲击 → 清脆通过音 → 低频红灯告警切入。

### 镜头 02｜自进化工程流水线 SOP v1.2.1（`00:07 – 00:16`，9.0s）
- **视觉画面**：横向精密节点连线依次点亮 4 枚荧光徽章：`门禁 1 双专家透镜` → `6 条左移工程不变量` → `门禁 3 独立红灯探针` → `原 Builder 红转绿 + Delta Re-Verify`。画面右下角同步拉起真实分数曲线：`3.00 → 3.67 → 4.00 → 4.42+`。
- **大字叠加**：`4 小时 · 自进化交付流水线` / 副标 `SOP v1.0 → v1.2.1`
- **口播旁白**：“在这四小时里，我们先在 Manus 里搭建了一套多任务共享的自进化流水线：编码前用双专家透镜拷问底层原语，交付前用零上下文独立评审实跑红灯探针，驱动原 Builder 闭环红转绿。”

### 镜头 03｜LOCKED-1 — Q5 `MCP Terminal Controller`（`00:16 – 00:22.5`，6.5s）
- **视觉设计（双屏精密同框）**：
  - 左侧 60%：Q5 交互式 PTY Playground & 8-Tool Schema 架构图（聚焦 `terminal_create` / `read` / `write` / `signal` / `kill` 持久会话流与 `RingBuffer` 游标）；
  - 右侧 40%：真实终端滚动 `verify.sh` 绿灯矩阵 + 内核级高亮标签 `os.pidfd_open · PR_SET_CHILD_SUBREAPER · 0 Zombies`。
- **运镜**：全景落位 1.5s → 推近 `pidfd` 原子发信与 `26/26 PASS` 绿框。
- **角标数据**：`Q5 · MCP 终端控制器` ｜ `26/26 实测全绿 · 架构 4.5 / 综合 4.42+`
- **口播旁白**：“第一款硬核底座，是面向 Agent 的持久化 MCP 终端控制器——内置环形缓冲增量游标、Linux `pidfd` 内核原子进程回收，二十六项实跑测试零孤儿零僵尸。”

### 镜头 04｜LOCKED-2 — Q3 `LoomHarness` 本地可插拔 AI Agent Harness（`00:22.5 – 00:29.5`，7.0s）
- **视觉设计（基于已验片真实截图 `q3_loom_workbench.webp`）**：
  - `0–2.0s`：三栏工作台全景轻推（左栏 `CHECKPOINTS (4) immutable` SQLite WAL + 中栏任务流 + 右栏 `PLUGIN SANDBOX DOCK`）；
  - `2.0–4.5s`：平滑缩放聚焦中央金色 **`HUMAN APPROVAL REQUIRED · HIGH RISK`** 拦截卡片，高亮标注 `policy-guard` 拦截 `fs_write_file` 与正文中的 **`[REDACTED:API_KEY]`** 自动脱敏；
  - `4.5–7.0s`：镜头横摇至右侧热插拔插件坞，依次亮起框选 **`Workspace Ops (PID 3263, ON)`**、**`Policy Guard (PID 3264, fail_closed)`** 与底部红色 **`Install rogue-probe`** 异常越权演练按钮。
- **角标数据**：`Q3 · LoomHarness 自研插件引擎` ｜ `39/39 对抗探针 · 4.00 / 5.0`
- **口播旁白**：“第二款是完全自研的本地插件化 Agent Harness：任务运行到中途也能热插拔插件、即时生效审批拦截与密钥脱敏，连刻意越权崩溃的恶意测试插件也被隔离在独立子进程之外。”

### 镜头 05｜LOCKED-3 — Q6 `CipherPeer` P2P 端到端加密聊天室（`00:29.5 – 00:37.0`，7.5s）
- **视觉设计（基于已验片真实双图 `q6_cipher_p2p.png` → `q6_cipher_wiretap.png`）**：
  - `0–2.5s`：切入 `q6_cipher_p2p.png`，展示真 WebRTC DataChannel P2P 直连与右上角绿色 **`指纹已核验`** 安全码；
  - `2.5–7.5s`：硬切至 **`q6_cipher_wiretap.png`**（最具视觉冲击力的反证画面！）——先高亮左侧聊天框发出的明文 **`TOP_SECRET_V12_8812`**，随即一道青色连线扫向右侧 **`SERVER-EYE WIRETAP LOG`** 橙框特写：**`BLIND_RELAY_CIPHERTEXT (280 B) · iv=AAAAAQAAAAKkFZYr · ct: 0ABkxomAbM...`**，大字弹出 `服务端零明文 · 纯 'self' CSP`。
- **角标数据**：`Q6 · CipherPeer P2P 加密聊天室` ｜ `WebRTC E2EE · 18/18 探针 · 0 CSP 违规`
- **口播旁白**：“第三款 `CipherPeer` 直接把加密边界摊在阳光下：WebRTC 端到端直连、前向安全密钥轮换；就算降级到盲中继，右侧实时抓包仪当场证明服务器只能看到 280 字节不可读密文。”

---

## 三、标准化预留插槽规范（Slots 4–7，待终审冻结即插即用）

> **统一视觉模板**：每个插槽均采用相同的「暗色科技画框 + 左上角产品编号徽章 + 右下角真实探针数据胶囊 + 1.05x Ken Burns 缓动 + 0.35s 故障风轻转场」，替换文件与 JSON 指标即可直接出片，无需重剪时间轴。

### 插槽 SLOT-4｜Q1 `VoxType` 语音输入桌面端（`00:37.0 – 00:43.0`，6.0s）
- **画面占位结构（分屏 2 帧，实拍图已就位）**：
  - `0–3.0s`：`staged/slot4_q1_hud.png` — 聚焦悬浮在真实 X11 桌面上的不抢焦毛玻璃录音胶囊；
  - `3.0–6.0s`：`staged/slot4_q1_injected.png` — 聚焦润色后书面语直落 Chromium 输入框 + 弹出徽章 `AT-SPI2 密码框级拦截 · /dev/shm 零落盘`。
- **动态指标占位**：`[SLOT4_PROBES: 59/59]` ｜ `[SLOT4_SCORE: 待终审回填]`
- **口播旁白**：“跨到桌面原生层：`VoxType` 用不抢焦悬浮胶囊把语音直接润色落进任意应用输入框，并用系统级 AT-SPI2 精准识别密码控件、无损还原富文本剪贴板。”

### 插槽 SLOT-5｜Q2 `NEON PUCK` Web 实时联机游戏（`00:43.0 – 00:49.0`，6.0s）
- **画面占位结构（实拍图已就位）**：
  - `0–1.8s`：`staged/slot5_q2_lobby.png` — 霓虹房间大厅速切；
  - `1.8–6.0s`：`staged/slot5_q2_playing.png` — 60 FPS 霓虹气垫球双人对决实景 + 速度线与右上角性能遥测胶囊 `60Hz Tick · P95 = 17.67ms`。
- **动态指标占位**：`[SLOT5_PROBES: 14/14 + 16 房满载压测]` ｜ `[SLOT5_SCORE: 待终审回填]`
- **口播旁白**：“再到高并发实时交互：`NEON PUCK` 用 60 赫兹服务端权威物理撑起双人霓虹气垫球对决，十六房并发洪峰下依然保持 17.6 毫秒 P95 丝滑帧率。”

### 插槽 SLOT-6｜Q4 `Chrome Side Panel Agent` MV3 浏览器插件（`00:49.0 – 00:55.0`，6.0s）
- **画面占位结构（左主网页 + 右 360px 侧栏组合画框，实拍图已就位）**：
  - `0–2.5s`：`staged/slot6_q4_highlight.png`（网页 `#2563EB` 元素高亮）+ 右侧贴合 `staged/slot6_q4_approval.png`（高风险动作审批卡）；
  - `2.5–6.0s`：右侧翻牌为 `staged/slot6_q4_target_changed.png`（演示页面 DOM 篡改触发 `TARGET_CHANGED` 实时急停）。
- **动态指标占位**：`[SLOT6_PROBES: 25/25 边界探针]` ｜ `[SLOT6_SCORE: 待终审回填]`
- **口播旁白**：“而在浏览器侧边栏里，MV3 Agent 一边用蓝色高亮透明展示每一步计划，一边在提交前零毫秒重验 DOM 指纹——目标一旦漂移，立刻拦截急停。”

### 插槽 SLOT-7（压轴高潮）｜Q7 `ShipGate MCP`（BYOI 红蓝对抗门禁，`00:55.0 – 01:06.0`，11.0s）
- **画面占位结构（双阶段红转绿对比大特写，待 Q7 出图直接 drop-in）**：
  - `0–4.5s`：`staged/slot7_q7_red.png` — 选中带病 `v1` MCP 靶场，SSE 终端实时炸出一排红灯（JSON-RPC 畸形帧 / 路径穿越 / 解析 500），左侧弹出双专家透镜修复指令包；
  - `4.5–11.0s`：清脆绿灯转场切入 `staged/slot7_q7_green_radar.png` — 切换加固 `v2` 点击 `Delta Re-Verify`，全部红灯逐条翻绿，六维能力雷达图由红胀绿！
- **动态指标占位**：`[SLOT7_PROBES: 12+ 真实 MCP 红蓝探针]` ｜ `[SLOT7_DELTA: v1 2.xx → v2 4.xx]`
- **口播旁白**：“最后，我们把这四小时锤炼出的红蓝对抗方法论本身，从零做成了第七个作品 `ShipGate MCP`——专门面向 MCP Server 与 Agent 工具，一键把 AI 写的‘假绿灯’打成可复现的红灯证据，再通过增量复核验证成真正能上线的绿灯。”

---

## 四、尾版定格 Outro（`01:06 – 01:14`，8.0s）
- **视觉画面**：7 张真实产品卡片（3 张已锁 + 4 个插槽实图）迅速拼合为 3+4 精密实拍矩阵墙 → 顶部动态计数器依次定格：
  - `7 Real Products` · `200+ Automated & Adversarial Probes` · `Zero Mocks` · `4 Hours`
  - 最终淡出至黑底极简双行收尾标语：
    **`AI builds at light speed.`**
    **`Architecture, adversarial proof & human judgment make it ship-ready.`**
- **口播旁白**：“四小时，七款横跨底层、安全、桌面、联机与扩展的真实作品，两百多项零 Mock 自动化与边界验证。AI 让我们拥有光速构建的能力，而架构敬畏与人类判断，决定了它最终能不能真正交付。”

---

## 五、插槽一键合片清单（当最后 3–4 题收敛后执行，预计 18 分钟出成片）

1. **补齐最后 2 组图（2 分钟）**：截取 Q5 1080p Playground/终端同框图 + 从 Q7 提取 `slot7_q7_red.png` / `slot7_q7_green_radar.png`，更新 `slots_manifest.json` 中的最终分数；
2. **并行生成配音 + 配乐（3 分钟）**：用 `tts-prompter` 生成 74s 中文自然工作室配音（分 9 段精确对轨，便于卡点剪辑）+ `music-prompter` 生成 76s 116 BPM 深空科技电子纯器乐 BGM；
3. **程序化合成 1080p 60fps MP4（10 分钟）**：通过 HTML/Canvas 高精度分镜帧 + FFmpeg / Remotion 合成真实截图 Ken Burns 运镜、局部框选放大动效、红转绿转场与中英硬字幕；
4. **抽帧质检 + 交付（3 分钟）**：抽查关键帧确认零文字溢出、零音画错位，交付最终 1080p MP4！
