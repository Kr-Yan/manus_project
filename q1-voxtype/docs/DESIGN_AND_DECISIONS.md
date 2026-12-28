# Design & Key Decisions — VoxType（语音输入桌面端）

> **门禁 1 审批记录**：已批准（Default-Approve 全部采用 Option A + 双专家透镜 5 项强制加固 + 极端并发剪贴板防御补充）。

## 1. Goal & Scope Control
- **Core User Loop**：用户在 Linux X11 桌面任意应用（浏览器、终端、文档、IM）中按下全局热键（默认 `Ctrl+Shift+Space`，Toggle 模式，因实测 `openbox` 默认占用 `Alt+Space`），直接自然口述；VoxType 在不抢走焦点的前提下通过悬浮胶囊给出实时波形反馈，结束说话后将语音经真实外部 ASR 转写并由真实外部 LLM 按选定风格模板整理为得体书面语，发键前二次复核活跃窗口与 AT-SPI2 密码控件状态并发送粘贴，最后在未被外部改写时还原多目标 MIME（`UTF8_STRING` + `text/html` 等）原剪贴板快照。
- **Timebox**：计划时间盒 70 分钟（门禁 1→门禁 2 垂直切片→门禁 3 独立审查与红转绿精修）。
- **P0 (Must Ship)**：
  1. 可扩展 `OSAdapter` 抽象层 + **完整可运行的 `LinuxX11Adapter`**（`XGrabKey` 四掩码热键 + 活跃窗口与 `WM_CLASS` 锁定 + 有界超时 AT-SPI2 焦点密码框检测 + 发键前焦点复核 + X11 `SelectionOwner`/`SelectionClear` 抢占感知的多目标 MIME 富文本剪贴板快照还原 + 窗口类型感知粘贴）；`MacOSAdapter` / `WindowsAdapter` 在本轮仅保留接口扩展骨架与权限说明，不宣称为已完成原生实现。
  2. 真实 PulseAudio 录音采集（`parec` 16kHz 单声道 PCM + 实时 RMS 波形），隐私模式下音频仅暂存 `/dev/shm`（`0700`/`0600`，不可用时 fail-closed 拒绝落盘 `/tmp`）且转写后立即擦除；全进程树清理覆盖已退出 leader 的存活同组/同会话后代（`pgrp`/`sid` + `starttime` 逐 PID 复核）。
  3. 真实 ASR（`manus-speech-to-text`，支持可插拔 OpenAI Whisper 适配器）+ 真实 LLM 书面润色（`gpt-6-luna`，`reasoning.effort="none"` + strict JSON Schema），支持 7 种语音风格模板（含新增 `正式公文`、`精炼技术文档`、`口语化润色` 及 `书面润色` / `精简要点` / `商务邮件` / `仅去口癖`）与自定义词表，具备断网/超时降级与 Prompt Injection 隔离。
  4. 串行防重入状态机（`IDLE → RECORDING → TRANSCRIBING → POLISHING → INJECTING → IDLE` + `ERROR`/`DEGRADED`），支持 `Esc` 取消、短按/纯静音/截断 WAV 防护、焦点漂移与敏感窗口黑名单拦截。
  5. 双表面桌面体验：① PIL 2x 超采样抗锯齿非抢焦 X11 悬浮胶囊 HUD（`#0F172A` 深色玻璃胶囊 + 状态环 + 7 柱实时波形 + 阶段文案 + `Esc 取消`）；② 本地伴随控制中心（`127.0.0.1` 同源随机 Bearer Token 内联注入、零通配 CORS、完整 `(scheme, hostname, effective_port)` 同源校验、首屏置顶「原始口语 → 书面润色 Diff + 目标应用 + 耗时」卡片与「一键样本试跑」入口）。
  6. 零 Mock 真实桌面 `verify.sh`：独立 `Xvfb :99` + `openbox` + 独立 PulseAudio 虚拟麦 + 真实人声中文口语 WAV + 真实 Chromium / xterm 端到端闭环、安全/极值/泄漏断言及独立边界探针 `tests/adversarial_probe.py`。
- **P1 (Stretch)**：
  1. 控制中心一键重新按另一风格润色并复制。
  2. 热键在线改绑（带冲突预检，失败零副作用回滚）。
  3. 按目标应用类型自动建议风格（终端→仅去口癖，浏览器/文档→书面润色）。
- **Non-Goals (Explicitly Excluded & Why)**：
  - **macOS (`CGEventTap`) / Windows (`RegisterHotKey` + `SendInput`) 原生桌面实现**：本轮仅提供 `OSAdapter` 接口骨架，未实现原生热键监听与 Windows 注入，留待独立平台迭代与对应物理机实测。
  - **长按说话（`push_to_talk`）触发模式**：本版本仅支持并校验 `toggle` 模式，后端拒绝接受 `push_to_talk` 配置。
  - **Linux Wayland 原生全局热键与注入**：受 Wayland 合成器隔离限制需 `xdg-desktop-portal` + `ydotool`（`/dev/uinput` root 权限），超出时间盒与沙箱验证边界。
  - **无 AT-SPI2 应用的控件级识别 & >8 MB 专有二进制剪贴板**：开启 D-Bus/AT-SPI2 无障碍树的应用（已实测 Chromium `<input type="password">`）现支持控件级拦截，且剪贴板已支持 `UTF8_STRING` + `text/html` 多目标富文本快照；未暴露无障碍树的应用仍回退至 X11 窗口级分类，>8 MB 媒体选区安全暂存不覆盖。
  - **流式边说边吐字**：书面化润色与口语自我纠正需要整句语义上下文，`manus-speech-to-text` 亦为整段转写引擎。
  - **云端账号/跨设备同步**：无账号登录与历史云同步，保持本地最小暴露面（I5）；但推理阶段音频与文本会提交至配置的外部 ASR/LLM 服务。
  - **桌面安装包（DMG/MSI/AppImage）**：聚焦源码架构分层与可复现运行验收。

## 2. Architecture Overview
```text
[外部桌面应用: Chromium / xterm / 编辑器]
      │ 1. Ctrl+Shift+Space (XGrabKey四掩码) ▲ 6. 发键前焦点二次复核 + Ctrl+V / Ctrl+Shift+V
      │    + 锁定 Window ID/WM_CLASS/AT-SPI2 │    + SelectionClear 抢占感知多目标 MIME 还原
      ▼                                      │
┌────────────────────────────────────────────┴───────────────────────────┐
│                      VoxType Local Daemon (Python 3.12)                │
│  OSAdapter (LinuxX11 完整实现; macOS/Windows 接口扩展骨架)              │
│    ├─ x11_bindings.py (libX11 ctypes 结构体、掩码与 XInitThreads)      │
│    ├─ window_classifier.py (16 类终端 + 15 条敏感窗口规则)              │
│    ├─ atspi_inspector.py (有界超时 AT-SPI2 密码控件 ROLE_PASSWORD_TEXT) │
│    ├─ x11_clipboard.py (SelectionOwner/SelectionClear + 多目标 MIME 快照) │
│    ├─ os_adapter.py (LinuxX11Adapter: XGrabKey/焦点二次复核/原子粘贴)   │
│    ├─ platform_skeletons.py (MacOSAdapter/WindowsAdapter 扩展骨架)     │
│    └─ FloatingHUD (override_redirect 非抢焦 + PIL 2x 超采样 XPutImage)  │
│  DictationEngine (asyncio.Lock + 单调 session_id + 250ms 防抖 FSM)      │
│    ├─ PulseAudioRecorder (parec 16kHz PCM + 实时RMS + /dev/shm 0600)   │
│    ├─ ASRBackend (manus-speech-to-text 独立进程组 + 超时强杀)           │
│    └─ LLMPolisher (gpt-6-luna effort=none + <transcript>隔离 + 降级)    │
│  ControlServer (FastAPI 127.0.0.1 + 同源Bearer + 严格Origin/Host + SSE) │
└────────────────────────────────────────────────────────────────────────┘
```
守护进程统一编排全局热键、录音、ASR、LLM 润色与目标注入，所有状态变更实时广播至非抢焦 X11 悬浮胶囊与本地控制中心（SSE），并确保所有外部子进程与剪贴板事务在 `try/finally` 内原子回收。

## 3. Key Decisions & Trade-offs (ADR)
| Decision | Chosen Option | Rejected Alternative | Rationale & Trade-off | Human Override / Note |
| :--- | :--- | :--- | :--- | :--- |
| D1 桌面形态 | Python 本地守护进程 + 非抢焦 X11 悬浮胶囊 HUD + FastAPI SSE 控制中心 | 纯 Electron | 无需重型桌面运行时，`override_redirect` 物理不抢焦点，沙箱可真实截屏验收 | **透镜 B 加固**：PIL 2x 超采样抗锯齿 `#0F172A` 深色玻璃胶囊 + 7 柱波形 + 首屏 Diff 置顶与一键样本试跑 |
| D2 注入与剪贴板 | 多目标 MIME（`UTF8_STRING` + `text/html`）快照 → 发键前二次焦点/AT-SPI2 密码框复核 → 窗口感知粘贴 → SelectionClear 抢占感知还原 | `xdotool type` 逐字击键 | 完美支持中文 CJK/Emoji/多行与富文本无损保留；通过 `clipboard_tx_lock` + `SelectionClear` 感知与消费等待避免覆盖外部剪贴板；开启 D-Bus/AT-SPI2 时可拦截 Chromium `<input type="password">` 控件 | **透镜 A + 门禁 3 + 路线 2 加固**：`xclip` 重定向 `DEVNULL` 且 `<=2s` 超时；发键前再次复核窗口 ID、敏感窗口与 AT-SPI2 密码控件；GUI `350ms`/终端 `250ms` 可配等待 + `try/finally` `if claimed:` 守卫 |
| D3 ASR + 润色 | 外部 `manus-speech-to-text` + `gpt-6-luna`（`effort=none`, strict JSON Schema） | 本地 `faster-whisper` + 规则 | 零 Mock 真实效果好、可处理口语自纠；断网/超时降级保留原文；明确披露音频与文本会发往外部推理服务 | **透镜 A 加固**：步骤 0 先实测真实中文 WAV 出字；新增截断 WAV 帧字节完整性校验 |
| D4 热键与平台范围 | 仅 Toggle 模式（默认 `Ctrl+Shift+Space`，`Esc` 取消）+ `OSAdapter` 抽象（当前仅 Linux X11 完整实现） | 仅长按 / 宣称三端全部完成 | 规避 X11 `KeyRepeat` 假释放，注册四组 CapsLock/NumLock 掩码；macOS/Windows 诚实降级为扩展骨架，拒绝未实现的 `push_to_talk` | **透镜 A + 门禁 3 加固**：同源内联随机 Bearer Token、零 `*` CORS、规范化 `(scheme, hostname, effective_port)` 同源校验、禁用 `startswith` 与 `X-Forwarded-Host` 盲信 |

## 4. Edge Cases, Security, Privacy & Product Boundaries
- **Edge & Failure Modes**：<300ms 短按误触、纯静音、以及头声明与实际字节不符的截断 WAV 均在落 tmpfs 前拦截；>60s 录音自动截断；快速连按 250ms 防抖与 `asyncio.Lock` 串行隔离；未知窗口、焦点漂移（注入前及发粘贴键前两次复核）或命中 `1Password`/`Bitwarden`/`Polkit`/`Keychain` 等敏感窗口拒绝粘贴并暂存；LLM 超时（12s）或断网降级输出原始 ASR 文本并标 `degraded=true`；任何 X11 异常经 `try/finally` 必回落 `IDLE`。
- **Security & Privacy Controls**：**本地零落盘（fail-closed）**——隐私模式录音仅写 `/dev/shm/voxtype_*`（`0700`/`0600`），若 `/dev/shm` 不可用则直接报错拒绝降级落 `/tmp`，转写结束后截断并删除；关闭历史时同步清空内存队列与最新预览；**外部推理披露**——音频与转写文本在推理期间会发往所配置的外部 ASR（`manus-speech-to-text`）与 LLM（`gpt-6-luna`）服务，本地清历史不撤回已发出的推理请求。本地 API 严格绑定 `127.0.0.1`、UTF-8 bytes 常量时间 Bearer 校验、规范化 `(scheme, hostname, effective_port)` 同源校验、词表拒绝 NUL/控制字符与尖括号、JSON 限 16KB / 音频限 10MB、零 HTTP 500；全进程树清理通过 `/proc` 核验 `(pgrp/sid, starttime)` 逐 PID 回收，覆盖 leader 先退出场景。
- **Honest Product Boundaries**：当前交付版本仅完整实现并真机验证 **Linux X11**；macOS (`CGEventTap`) 与 Windows (`RegisterHotKey`/`SendInput`) 当前仅为 `OSAdapter` 扩展骨架（`implementation_status="skeleton_not_implemented"`）；Linux Wayland、未暴露 AT-SPI2 无障碍树应用的控件级识别、内核原子焦点事务、物理麦克风声学环境、多屏 HiDPI 与真实读屏软件听测均列为明确客观边界。

## 5. AI Workflow & Human Judgment Notes
- 控制塔与双专家透镜在门禁 1 阶段提前识别出 5 项高风险隐患并前置固化为编码不变量：`xclip` 选区守护进程孤儿泄漏、GUI/终端差异化剪贴板还原窗口、控制中心同源 Token 注入与严格 Origin/Host 校验、步骤 0 先验证真实中文 ASR 样本、以及 HUD 2x 超采样视觉质感与首屏 Diff 可验证性。
- 人工追问推动补充了极端并发剪贴板防御（X11 `SelectionOwner`/`SelectionClear` 双因子校验 + `clipboard_tx_lock` + 消费探测自适应窗口）与 H1 真实 `Xvfb` + PulseAudio 虚拟麦 + Chromium CDP 真值校验细案。
- 门禁 2 实跑调优与用户增量需求：① 实测发现 `openbox` 默认占用 `Alt+Space` 触发 `BadAccess`，将默认全局热键切换为 `Ctrl+Shift+Space`；② 修复 `wait_consumed` 严格遵守 GUI `350ms`/终端 `250ms` 下限解决 Chromium 异步读取空粘贴；③ 优化 `parec --process-time-msec=20 --raw` + `os.read` 让 HUD 波形实时跳动；④ 按用户要求在控制中心新增「语音风格模板选择」面板（正式公文、精炼技术文档、口语化润色等 7 模板与效果预览）。
- 门禁 3 独立审查后的一轮红转绿精修（原 Builder 执行，不修改探针断言）：修复 `proc_guard.py` leader 早退残留子进程漏洞、补齐 `server.py` Origin scheme 校验、`audio.py` 截断 WAV 完整性校验与 `/dev/shm` fail-closed、`models.py` 拒绝词表 NUL/控制字符及未实现的 `push_to_talk`、`os_adapter.py` 发键前焦点二次复核与未知窗口拦截、`test_full_suite.py` readiness 竞态修复与 E7 全后代核验，并如实收缩跨平台与隐私/粘贴状态文案。
- 增量复核后的架构与质量提分包：将 1,312 行 `os_adapter.py` 拆分为 5 个职责单一模块并移除 `ClipboardSnapshot.sha256` 死字段；新增 `tests/test_unit_branches.py`（7 项安全/降级分支回归）与 `verify.sh` 依赖前置巡检；补齐 PEP 621 `pyproject.toml`（可安装 `voxtype` CLI）、前端键盘无障碍与「保留内存历史」开关及 390px 窄屏验证，并初始化 Git 仓库建立可审计提交历史。
- 路线 2 硬核突破冲刺：新增 `src/voxtype/atspi_inspector.py` 并在真实 Xvfb + D-Bus + Chromium 中零 Mock 实证拦截普通标题页内的 `<input type="password">`；升级 `x11_clipboard.py` 为多目标 MIME（`UTF8_STRING` + `text/html`）并发快照与字节级还原；升级独立分发测试为真实隔离 `venv` `pip install <.whl>` + `<venv>/bin/voxtype` CLI + 全量 `console.error`/四态键盘回归；完整人机协同决策与原文引文见 `docs/HUMAN_AI_LOG.md`。
