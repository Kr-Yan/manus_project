# VoxType 人机协同决策日志与时间盒账单（Human-AI Collaboration Log）

本文件记录 Wave 2A 题目 1（VoxType 桌面端语音输入产品）从门禁 1 到终轮独立复核全过程中的**真实人类决策、追问纠偏、双专家透镜覆盖意见、独立红灯探针驱动的修复迭代，以及计划时间盒与实际耗时对照**，为 D4（AI 辅助开发与人机协同）与 D5（时间规划与范围控制）提供可核查的一手依据。

---

## 1. 真实人机决策与人工纠偏台账

| 阶段 | 触发源（人类 / 双专家透镜 / 独立评审） | 原始问题或纠偏指令 | AI 原始草案 / 偏差 | 采纳后的工程落盘结果与证据路径 |
|---|---|---|---|---|
| **Gate 1 方案追问** | **人类用户** | 追问「决策 2 剪贴板备份在极端并发条件下的防御细节」以及「H1 在真实 Xvfb 环境如何模拟语音输入并校验 Chromium DOM 注入」 | 初版方案仅描述基础备份-还原与普通测试构想 | 明确设计单事务锁 + X11 `SelectionOwner` / `SelectionClear` 抢占感知；制定 `PulseAudio null-sink + monitor` 注入真实中文口语 WAV → `XGrabKey` 捕获 → Chromium DOM `paste` 事件与落字双重核验（`docs/DESIGN_AND_DECISIONS.md`） |
| **Gate 1 审批覆盖** | **控制塔双专家透镜（透镜 A + 透镜 B）** | 强制内置 5 项左移加固：`xclip` DEVNULL + ≤2s 超时 + PGID/`starttime` 防泄漏；GUI 350ms/终端 250ms 还原等待 + `try/finally` 回落 `IDLE`；同源内联随机 Bearer Token + 零通配 CORS；步骤 0 先实测真实中文 WAV 跑通 `manus-speech-to-text`；PIL 2x 超采样 HUD + 控制中心首屏置顶 Diff 卡 | 若无强制前置约束，易在后期出现 `xclip` 孤儿卡死 `verify.sh` 或中文 ASR 样本不稳 | 全部 5 项于编码前写入 `docs/DESIGN_AND_DECISIONS.md` 并落地至 `proc_guard.py`、`x11_clipboard.py`、`server.py`、`hud_x11.py`、`static/index.html`（门禁 3 进一步在 `proc_guard.py` 修补了 leader 先退孤儿边界） |
| **Gate 2 → Gate 3 范围扩增** | **人类用户** | 在核心闭环跑通后，明确要求在控制中心新增「语音风格模板选择（正式公文、精炼技术文档、口语化润色等）」配置面板并全量跑通 `verify.sh` + 门禁 3 独立审查 | 原 MVP 仅含 4 种基础润色风格 | 在不破坏核心闭环前提下，将模板扩展为 7 种（新增 `formal_doc`、`tech_doc`、`conversational`）并同步加入 `H3` 端到端+SSE 用例，全量 10/10 绿灯（`pipeline.py`、`static/index.html`、`test_full_suite.py`） |
| **Gate 3 红转绿分诊** | **独立审查官（`2.83/5`）** | 独立编写 59 项探针 `tests/adversarial_probe.py` 暴露 2 P0 + 6 P1（leader 先退后代存活、跨平台过度宣称、Origin 缺 scheme、46B 截断 WAV、NUL 词表与 `push_to_talk`、发键前未二次复核焦点） | 自测仅覆盖 happy path 与常规恶意输入，遗漏 leader 早退孤儿与 Origin scheme 错配 | **严格坚持「不改一行探针断言」**（SHA-256 锁定 `15f1d5b7...`），1 轮内修完全部 P0/P1，独立 Round-1 复核由 `2.83 → 3.50/5`（`docs/ASSESSMENT_REPORT.md`） |
| **Round-1 尾项发现与纠偏** | **独立复核官 + 人类追问** | 独立复核精准定位 `os_adapter.py` 中 `pre_paste_win` 早退仍在 `try:` 内触发 `finally` 还原（P1-6 残留）；随后人类用户追问剩余扣分项并直接拍板「立即执行高 ROI 提分包」 | 原 Builder 仅修补了逻辑分支但未拆分 1,312 行巨型 `os_adapter.py`，也未建分支回归单测与 `pyproject.toml` | 拆分为 5 模块、移除死字段 `sha256`、`pre_paste_win` 移至 `try:` 外并加 `if claimed:` 守卫、补齐 7 项分支回归与 `pyproject.toml` + Git 基线，独立 Round-2 复核升至 `3.83/5`（commits `de49d24`, `53797c4`） |
| **终轮 Gap 质询与封口** | **人类用户 + Round-2 复核官** | Round-2 指出 `wheel` 未打包 `static/index.html`、390px「知道了」按钮换行、缺人机日志/耗时账单、缺键盘交互与临界值实证；人类直接质疑「不该由我来追问扣分项」并下令一次性闭环 4 个 Gap | 仅做了可编辑安装验证，掩盖了独立 wheel 缺失静态资源问题 | 补齐 `package-data` 与包内静态加载（commit `8f5271d`），新增隔离 `/tmp` wheel 实装 + 真实 Chromium 键盘 Tab/Enter/Space + 390px 按钮高度回归脚本（`tests/test_packaging_and_a11y.py`），扩展分支单测至 10 项（含 `/proc/mounts` tmpfs 校验、LLM 精确临界值 `200/201` & `240/241`、`verify.sh` 缺依赖负向门禁） |

---

## 2. 计划时间盒 vs 实际耗时账单（SOP v1.2.1 目标 65–75 分钟核心交付）

说明：以下表格严格区分「**文件 `stat` / `git log` 可独立复核的精确时间戳**」与「**无自动埋点阶段的会话估算耗时（标注为估算）**」，不将事后估算表述为同期自动埋点数据。

| 阶段 | 原计划时间盒 | 可核查产物时间锚点（UTC+8） | 估算耗时 | 偏差说明与范围控制动作 |
|---|---:|---|---:|---|
| **Gate 1**：方案设计与双专家透镜审批 | 10 min | 方案落盘于 `docs/DESIGN_AND_DECISIONS.md` | 约 12 min（估算） | 人类追加并发剪贴板与 H1 Xvfb 模拟追问，前置补齐方案细节 |
| **Gate 2**：核心垂直切片（中文 WAV 实测 + X11/HUD/ASR+LLM/控制中心 + 截图） | 35 min | `artifacts/h1_desktop_recording_hud.png` (`15:07:48`) | 约 16 min（估算） | 步骤 0 先跑通 `manus-speech-to-text` + `gpt-6-luna` 后并行搭建核心切片 |
| **Gate 3A**：补齐 H1–H3/E1–E7 + 7 种风格模板 + 独立 59 项探针审查 | 15 min | `tests/adversarial_probe.py` (`15:16:51`) | 约 14 min（估算） | 按用户指令扩展为 7 种模板；独立探针首次即暴露 2 P0 + 6 P1 |
| **Gate 3B**：原 Builder 1 轮红转绿精修 + Round-1 独立复核 | 10–15 min | `docs/ASSESSMENT_REPORT.md` Round-1 复核 (`3.50/5`) | 约 13 min（估算） | 保持探针零修改，1 轮收敛 P0/P1；核心主闭环总耗时控制在 65–75 min 预算内 |
| **赛后加练（用户主动指令）**：5 模块拆分、打包、无障碍与边界闭环 | 范围外加练 | `git log`: `de49d24` (`15:42:57`) → `53797c4` (`15:43:36`) → `8f5271d` (`15:47:05`) → `c44bb1b` (`16:03:16`) | 约 25+ min（持续至终轮清理提交） | 严格按用户明确指令聚焦高 ROI 缺陷收敛，不扩建 macOS/Windows 真机范围 |

---

## 3. 范围控制取舍摘要（Scope Discipline）

- **果断砍掉/撤回的过度承诺**：撤回 macOS/Windows「已完成」宣称，改为诚实抛出 `NotImplementedError` 的扩展骨架；下线未实现的 `push_to_talk` 枚举防止配置假成功；坚持本地 `/dev/shm` 零落盘与外部 ASR/LLM 云端推理诚实区分。
- **坚持不妥协的 P0 红线**：核心端到端主闭环（Step 2 `test_full_suite.py`）、独立边界探针（Step 3 `adversarial_probe.py`）与隔离分发/真实键盘测试（Step 4 `test_packaging_and_a11y.py`）坚持**零 Mock 真运行**（真实 Xvfb + Chromium + xterm + PulseAudio + 真实 ASR/LLM）；Step 1 分支回归单测（`test_unit_branches.py`）显式使用确定性依赖替身（`mock.patch` / 假客户端）覆盖真实环境中难以按需构造的极端故障分支（如非 tmpfs 挂载、LLM 精确 200/201 临界长度）；独立探针断言零削弱；进程树按 `(pgrp/sid, starttime)` 核验零孤儿残留。
- **明确延期的 P2 项（不硬造假）**：macOS/Windows 物理真机适配、AT-SPI2 控件级密码框检测、多 MIME 组合富文本剪贴板、物理多屏/HiDPI 与真实读屏软件实测。
- **路线 2 冲刺已升级移出 P2**：多目标 MIME 富文本剪贴板快照（`UTF8_STRING` + `text/html`）与 Linux `AT-SPI2` 控件级 `<input type="password">` 拦截已于本轮完成实现并在 Xvfb 真实 Chromium/xterm 中零 Mock 实测通过（`tests/test_hardcore_breakthroughs.py`）；仍客观保留的 P2 边界为 macOS/Windows 真机、Wayland、物理麦克风/多屏 HiDPI 与真实读屏软件。

---

## 4. 关键人类原文指令附录（可核查引文）

以下按时间顺序原样摘录本任务中由用户下达的关键决策与纠偏原文。其中系统消息保留了精确秒级时间戳的轮次直接附实测 UTC+8 时间戳；前期经上下文压缩的轮次保留完整原文并诚实标注无单条秒级时间戳，绝不补造时间。

1. **前期冲刺轮次（Gate 1 方案追问；上下文压缩后保真保留原文）**：
   > 「请对决策 2 中关于剪贴板备份与哈希校验的边界场景再补充一个极端并发条件下的防御细节。请详细展开测试集中 H1 用例在真实 Xvfb 环境中如何模拟语音输入并校验 Chromium 注入结果。」

2. **前期冲刺轮次（Gate 2 → Gate 3 模板扩展与审查指令；上下文压缩后保真保留原文）**：
   > 「请运行完整自动化验证脚本 verify.sh 并输出 H1-H3 与 E1-E7 的全量测试通过报告。请针对控制中心新增一个“语音风格模板选择”（如正式公文、精炼技术文档、口语化润色）的配置面板及其前端代码。请开始执行【门禁 3】独立面试官审查，并输出最终答辩准备材料与项目总结。」

3. **前期冲刺轮次（复盘追问；上下文压缩后保真保留原文）**：
   > 「请问还有什么扣分项？有什么我可以 close 这个分数的 gap 的地方吗？」

4. **前期冲刺轮次（高 ROI 提分包拍板；上下文压缩后保真保留原文）**：
   > 「立即执行高 ROI 提分包：拆分 os_adapter.py 并补齐测试与 pyproject.toml / 详细审查 tests/adversarial_probe.py 中的 59 项边界探针的具体测试用例 / 分析当前代码中的异常恢复与降级策略设计」

5. **`2026-12-28 15:57:57+08:00`（质询剩余扣分项）**：
   > 「请问还有什么扣分项？有什么我可以 close 这个分数的 gap 的地方吗？这是你需要问的问题？」

6. **`2026-12-28 15:59:23+08:00`（拍板关闭 4 个 Gap）**：
   > 「关闭这 4 个 Gap 并做终轮独立复核」

7. **`2026-12-28 16:09:47+08:00`（再次确认剩余 Gap 与决策问题）**：
   > 「请问还有什么扣分项？有什么我可以 close 这个分数的 gap 的地方吗？或者你需要问的问题？」

8. **`2026-12-28 16:11:24+08:00`（授权路线 2 硬核技术突破冲刺）**：
   > 「再花 10–15 分钟冲刺 4.33–4.50 / 5，路线 2（硬核技术突破），在本轮中下达的几条关键原文指令（带系统消息真实 UTC+8 时间戳）直接原样附录进 docs/HUMAN_AI_LOG.md 作为可核查引文」
