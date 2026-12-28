# VoxType 独立质量与边界评审

评审日期：2026-12-28。评审者未参与开发；仅新增独立探针、日志和本报告，未修改产品实现。目标为 `/home/ubuntu/voxtype`，预览服务 `127.0.0.1:8765` 始终保留。

## 总分与结论

**Overall Score：2.83 / 5（17 ÷ 6）。Verdict：Linux X11 核心闭环成立，但当前验收不通过，不能按“跨平台完成、全进程树零泄漏、精确同源”交付。**

真实 Chromium 与 xterm 注入不是录音转文字页面的替代演示，产品方向和主要实现值得肯定。新增探针仍捕获五项缺陷。另有平台完成度和隐私文案与实现不一致的问题，须在交付前纠正。

## 实际执行证据

| 执行 | 结果 | 证据 |
|---|---|---|
| 第一次 `bash verify.sh`（开始前确认 :99 空闲） | **退出 1**；token 文件已生成但端口尚未监听，`ConnectionRefusedError` 中断 readiness 循环 | `artifacts/audit_verify_baseline.log`；`tests/test_full_suite.py:362–366` |
| 第二次原样 `bash verify.sh` | 原有 **10/10 PASS**；自动执行新增探针后 **退出 1** | `artifacts/audit_verify_second.log` |
| 单独运行 `python3 tests/adversarial_probe.py` | **54/59 PASS，5 FAIL，退出 1**；之后 verify 集成运行再次复现同样五类失败 | `artifacts/adversarial_probe.log`、`artifacts/adversarial_results.json` |
| 真实浏览器操作预览 | 点击样本试跑，看到处理中与成品；原文自纠为“后天下午3点”，真实链路 2680ms，`degraded=false` | 浏览器操作及控制台返回值 |
| 浏览器恶意文本渲染检查 | transcript、polished text、filler、app label 注入 HTML 字符串，渲染为文本，未创建脚本元素 | `static/index.html:925–953`；DOM 实测 `safeText=true` |
| 收尾检查 | 无本次 :99/探针 daemon/测试 sleep 存活，`/dev/shm/voxtype_s*` 为零；8765 预览仍运行 | 本次终端 `ps`、`find`、HTTP 检查 |

第二次 H1：真实热键 → 虚拟麦 → ASR → LLM → Chromium，`paste=1`，`RMS_peak=0.093`，处理总时长 2492ms，剪贴板还原。H2 实际向 xterm 落字并纠正 PostgreSQL。H3 三种新增模板与 SSE 通过。E1–E7 原有边界测试全部通过。**原套件的零泄漏断言主要检查所列 leader PID，新增“leader 先退出”用例补上了它未覆盖的分支。**

已逐模块阅读 `src/voxtype/*.py`、`static/index.html`、两份设计/调试文档及现有完整套件。已用 `read` 目视检查三张指定截图：录音 HUD、Chromium 落字结果和控制中心。控制中心旧截图只有四个重润色按钮；当前 HTML 和运行页面已包含七种模板，未把旧截图当作新面板证据。

## 六维度评分

| 维度 | 分数 | 观察证据与扣分 |
|---|---:|---|
| 产品审美与交互判断 | **4/5** | 顶部 Diff 说明价值快；深色胶囊状态、波形、目标应用及 Esc 提示清楚，截图呈现真实非抢焦 HUD。当前模板面板七种风格有说明与预览；空态、忙态、错误条和 SSE 断线提示有实现。扣分：预览麦克风已标“受限”，顶部仍绿色“就绪”；“无损还原”“自动核验”绝对文案超过实际确认能力；多个配置按钮在忙态仍可排队。未做物理多屏/缩放实测。 |
| 工程实现与调试 | **3/5** | 音频、管线、FSM、HTTP、OS、进程和 HUD 分层可辨。真实全套第二次 10/10 PASS；调试日志具体记录 BadAccess、Chromium 空粘贴、parec 缓冲及 ASR 副产物。扣分：首次 readiness 竞态直接退出；退出 leader 的子孙残留复现；新增五项红灯。没有依赖清单/安装入口，复现依赖沙箱预装环境。 |
| 技术设计与架构 | **3/5** | OSAdapter 抽象、FSM 锁、更新前合并验证、剪贴板事务锁、SelectionClear 检测和 ADR 均存在。扣分：`os_adapter.py` 1271 行聚合多个职责；`trigger_mode=push_to_talk` 接受但完全无消费；平台适配多处空实现。焦点仅注入事务开始检查，之后快照剪贴板可耗时，再发键前未复核。 |
| AI 辅助开发与效率 | **2/5** | 有真实语音和语义结果、可复现验证及具体调试，不是零内容模板。扣分：文档写“原生适配已实现”，实际 Windows 注入永远返回 unsupported，热键没有 RegisterHotKey；macOS 没有 CGEventTap。设计中的“FastAPI”“启动 <50ms”等宣传性描述也缺少对应测量。人工决策仅有文档自述，本次未取得原开发对话，不能额外给流程执行高分。 |
| 时间规划、优先级与范围控制 | **3/5** | Linux X11 闭环完成；Wayland、流式识别、同步和安装包的 Non-Goals 清楚，模板不是空按钮。扣分：把 macOS/Windows 原生实现列入 P0 却只提供骨架；未实现的 push-to-talk 仍暴露为可配置能力。70 分钟是文档计划，本次不认定它就是实际耗时。 |
| 边界、安全、隐私与产品边界 | **2/5** | UTF-8 bytes `hmac.compare_digest`、精确 Host allowlist、无通配 CORS、大小限制、tmpfs 0700/0600、正常清理和前端 textContent 均有证据。畸形长度、非 ASCII Bearer、非法路径、数值边界等返回安全 4xx，未观察 HTTP 500。扣分：Origin 漏 scheme；截断 WAV 与 NUL 被接受；进程清理缺口；tmpfs 不可用时静默落 `/tmp`；云 ASR/LLM 与“纯本地隐私工具”文案冲突。 |

## 新增探针的五项红灯

探针启动自己的自由端口 daemon，指定无现存桌面的 `:19876` 与 `--no-hud`，不占 :99、不连接 8765、不 mock 生产组件；readiness 捕获连接未就绪，清理仅处理自身进程。缺陷断言保持期望安全行为，未改成“已知错误也通过”。

| 红灯用例 | 实际行为 | 根因位置 |
|---|---|---|
| 词表 `['a\\x00b']`（实际 JSON NUL） | 200，保存了控制字符 | `models.py:160–181` 仅禁止换行和尖括号 |
| `trigger_mode: push_to_talk` | 200；系统仍只有 toggle/KeyPress 路径 | `models.py:141,200`；`engine.py:273–284`；`os_adapter.py:880–888` |
| `Origin: https://127.0.0.1:<port>` → HTTP daemon | 200，期望 403 | `server.py:30–38,80–87` 只返回/比较 netloc，丢弃 scheme |
| 合法 500ms WAV 截到 46 bytes（仅剩一个 PCM sample） | 返回 `(500, 0.1220703125)`，未拒绝声明帧数与实际数据不符 | `audio.py:97–121` 未校验 `len(raw)` 与 `n_frames*channels*sampwidth` |
| parent 启动 `sleep 60` 后正常先退出，再 `terminate_all()` | 子进程仍为 S 状态存活；探针 finally 再精确清理其自有 PGID | `proc_guard.py:103–138` 在 leader `poll()!=None` 时直接 return |

这里的 WAV 证据是**本地验证器错误放行**，没有把它描述成已实证的 ASR 崩溃、远程代码执行或 HTTP 500。scheme 错配用例携带合法 token，属于同源契约缺口；未声称已实现无 token 越权。

通过项包括负数/零/超大数/非整浮点/非法字符串，1-byte ASCII/汉字/Emoji/64 字符词表往返，65 字符/51 项/脚本标签拒绝，非法 record id，错误方法，空 body 的端点合法语义，非 ASCII 认证，Origin null/path/localhost 错配，负数及非数字 Content-Length，零帧/8-bit/6-channel WAV，空窗口/大写 1PASSWORD/sudo 终端。整数浮点与数值字符串按 Pydantic 规则转换，未人为报为安全缺陷。

**排除误报**：HTML 的 `Cache-Control: no-store` 实际正确；所有三种新模板同时存在于 `/api/state` 和 HTML；没有不安全的用户 transcript `innerHTML`。初版探针响应头大小写造成的缓存误报已在测试自身修正并重跑，不列入产品缺陷。

## 优先级缺陷清单

### P0 (Must Fix)

1. **进程树零泄漏不成立。** leader 已退出则 `terminate()` 放弃处理仍存活的同组后代；leader 在 SIGTERM 后先退出时也可能跳过对剩余组员的强杀。应保持可核验的组/后代生命周期，既清理仍在的自有后代，也避免 PID/PGID 复用误杀。现有 E7 不能用 leader 消失证明全树消失。
2. **跨平台交付能力陈述不实，须撤回承诺或完成实现。** `os_adapter.py:1153–1165,1237–1262` 的监听/取消/停止为空或仅赋值，Windows 注入无条件 unsupported；`main.py` 仍统一装配 PulseAudio 和 X11 HUD。不是单纯“未在物理机验证”。本轮可先明确只交付 Linux X11，并在 UI、P0 范围、ADR 中同步标为其他平台未实现；无需为了修正文案扩建平台。

### P1 (High-Value Fix in 10-15m)

1. **Origin 比较加入 scheme。** 比较规范化 `(scheme, hostname, effective_port)`，不要只校验 authority。保持已有 Host allowlist、Bearer 和零 wildcard CORS。
2. **WAV 数据完整性校验。** 校验声明帧数与读取字节数/帧对齐，遇截断直接 `AudioError`，在写 tmpfs 和调用 ASR 前失败。
3. **收紧配置可承诺范围。** 删除或拒绝未实现 push-to-talk；词表拒绝 NUL 等不适合文本词条的控制字符。保持当前先验证后副作用的顺序。
4. **修复验证 readiness 竞态。** token 文件存在只说明文件写完；health 连接失败须在有界重试循环内处理，进程退出则附日志早失败。
5. **隐私承诺改为真实策略。** `audio.py:44` tmpfs 失败会落 `/tmp`，应在隐私模式 fail closed 或明确取得用户降级授权。UI 要说明音频/转写会提交外部 ASR 与 LLM 服务；“历史不落盘”与“数据不出设备”必须分开。
6. **缩小误贴/假成功窗口。** `os_adapter.py:991–1049` 在可能耗时的剪贴板读取后再次检查焦点；未知 window id 应暂存。`injected_ok` 目前仅表示 xdotool 返回零，`paste_consumed` 也只是 selection request，UI 不应直接写“已自动注入输入框”。修正文案和复核可短修；控件级验证另列 P2。

### P2 (Defer to Known Limitations)

1. X11 窗口标题/类名黑名单无法识别同一浏览器窗口内密码输入框，窗口 ID 也不能识别 tab/控件切换。应明确默认保护边界，后续采用 accessibility/控件信息并覆盖富文本、IDE、密码字段等真实矩阵。
2. 剪贴板只保留一个首选 MIME；富文本多格式/持久 owner 退出后的内容寿命没有无损保证，`ClipboardSnapshot.sha256` 存储后未用于还原判定。应移除“Owner+SHA256 双因子”“无损”绝对宣传，再扩展多格式回归。
3. Wayland、真正 macOS/Windows 原语、安装包与依赖引导留待独立平台迭代；长处理阶段不支持取消、动态历史保留语义和多显示器布局需独立设计。当前 `keep_history=false` 清 deque 但仍保留 latest_record，应清楚说明“最新预览”是否属于保留数据。
4. favicon 404、键盘可访问性及小屏细节属于后续体验补齐，不应挤占 P0 修复时间。

## 五个面试追问

1. **leader 消失后，你如何证明仍存活的 PGID 成员属于本任务，并在不误杀复用 PID/PGID 的前提下终结它们？为什么现有 E7 的 leader PID 检查会给出假安全感？**
2. **剪贴板快照期间用户切换窗口，或同一 Chromium 窗口切到密码框，你会在哪个时刻复核哪个身份？什么证据才足以在 HUD 写“已注入”，而不是“已发送粘贴”？**
3. **请逐行指出 macOS CGEventTap 与 Windows RegisterHotKey/SendInput 的实际调用；若没有，为什么 P0 和权限面板仍说“已实现原生适配”？今天如何收缩承诺而不继续堆骨架？**
4. **隐私模式下 /dev/shm 不可用、ASR 已上传、LLM 超时、用户关闭历史时，音频和文本分别在哪里、由谁保留？哪项必须 fail closed，哪些需要事前告知？**
5. **给你 15 分钟，你如何同时修复 scheme 丢失、46-byte 截断 WAV 与 readiness 竞态，并证明不会扩大权限、引入副作用或把红灯测试改成绿色假证据？**

## 交付状态

新增脚本 `tests/adversarial_probe.py` 已通过语法编译，独立运行和 verify 集成均真实失败返回 1。产品缺陷尚未修复。当前保留红灯作为后续修复门禁；报告只认本次已执行证据，不沿用原文档的“全部通过”结论。

## 增量复核结论（Delta Re-Verify）

复核时间：2026-12-28 15:27–15:29（UTC+8）。本评审未参与修复；只追加本节和独立证据日志，未修改产品代码或测试。原始 Gate 3 审计与红灯结论全部保留。

**Overall Score：3.50 / 5（21 ÷ 6），Before：2.83 / 5。Final Verdict：自动化门禁通过；2 项 P0 已关闭，5 项 P1 已关闭，P1-6 部分关闭但仍有中止分支剪贴板副作用，暂不签发“全部 P0/P1 关闭”的最终验收。** 当前交付范围为 Linux X11，其他平台只作未实现骨架披露。

### P0 / P1 关闭核验

| 原问题 | 状态 | 本次证据 / 剩余项 |
|---|---|---|
| P0-1 leader 先退出后的后代清理 | Verified Closed（原复现范围） | `proc_guard.py:55–95,153–196` 扫描 pgrp/sid、记录并在发信号前复核各 PID starttime，不再因 leader 已退出直接放弃；TERM 后再次扫描并 KILL。原 `exited_parent_descendant` 探针通过；E7 检查组/会话后代，`leaked_procs=0`。这是本次受测进程组/会话路径的关闭证据，不将其扩写为任意 setsid 逃逸或所有 PGID 复用情形的形式化保证。 |
| P0-2 平台完成度失实 | Verified Closed | `os_adapter.py:1123–1300` 明示 `skeleton_not_implemented`，macOS/Windows 热键入口抛 `NotImplementedError`；权限报告与设计范围同步披露仅 Linux X11 完整实现。`DESIGN_AND_DECISIONS.md:9,20–23,57,62` 已撤回三端完成承诺。 |
| P1-1 Origin 丢失 scheme | Verified Closed | `server.py:30–64,110–126` 规范化 scheme/hostname/effective_port；本地 HTTP daemon 对 `https://127.0.0.1:<port>` 返回 403，对匹配 HTTP Origin 返回 200。已有 Bearer、Host allowlist、零 wildcard CORS 测试保持通过。 |
| P1-2 截断 WAV 放行 | Verified Closed | `audio.py:123–130` 比较读取长度与声明帧字节数，并检查帧对齐；原 46-byte WAV 探针返回 `TRUNCATED_WAV`。 |
| P1-3 NUL / 未实现 trigger_mode | Verified Closed | `models.py:141,175–176,200` 拒绝词条内 ASCII 控制字符/NUL，只接受 toggle。原 NUL 配置返回 400 且配置不变；push_to_talk 返回 422 且配置不变。 |
| P1-4 readiness 竞态 / E7 覆盖不足 | Verified Closed | `test_full_suite.py` 在 15s 有界循环中捕获连接异常，检查 daemon 提前退出并附日志；E7 从 leader 扩为 pgrp/sid/starttime 后代检查。本次完整首次运行退出 0。 |
| P1-5 隐私策略与外部推理披露 | Verified Closed（当前 tmpfs 环境） | `audio.py:42–60` 在 RAM-only 模式下不再降级 `/tmp`。隔离模拟 `/dev/shm` 不存在，得到 `TMPFS_UNAVAILABLE`；本机 `findmnt` 确认为 tmpfs。UI 顶部与历史区明确外部 ASR/LLM、音频/文本出设备；本地清历史与外部请求有区分。 |
| P1-6 未知窗口 / 发键前复核 / 假成功文案 | **Remaining（部分关闭）** | 未知 window ID 拦截、快照后再检查焦点与敏感性、文案改为“已发送粘贴/已读取剪贴板”均已实现。但 `os_adapter.py:1047–1064` 的中止 return 位于 try 内，仍执行 `1091–1105` 的 finally。未取得临时剪贴板所有权时也可能 `claim(snapshot.data)`，返回却写 `preserved_untouched`。隔离调用真实方法确认焦点 101→202 后返回 hold，同时调用 `claim(OLD_SNAPSHOT)`。需让未 claim 的中止分支不执行还原，再补回归测试。 |

P1-6 的剩余风险是：用户在快照后改了剪贴板并切换焦点，中止流程仍可能用旧快照覆盖新内容。当前 owner 尚未 claim，本轮 `SelectionClear` 状态未建立可靠的新事务起点。隔离检查使用替代窗口、快照与 selection 依赖，只证明真实方法的控制流副作用；没有把它描述成已经观察到的真实桌面数据丢失事件。证据见 `artifacts/delta_branch_checks.log`。本次评审不代 Builder 修改实现。

### 原探针未弱化核验

逐项检查 `tests/adversarial_probe.py`：NUL 仍是实际 `a\x00b` 输入，要求 4xx 且配置不变；push_to_talk 仍要求拒绝；HTTPS Origin 仍要求 403；截断 WAV 仍使用 `wav()[:46]` 且要求 `AudioError`；leader 先退出的用例仍先 wait 再 terminate_all，并要求后代消失或为 Z，而非放行活进程。失败仍计入汇总且退出 1，无 skip/xfail 或捕获断言后假通过。

原 `artifacts/adversarial_probe.log` / `audit_verify_second.log` 的同名五类失败与现有断言语义一致。文件修改时间为修复前的 07:16:51 UTC；本次执行前后 SHA256 同为 `15f1d5b74dcc60adf27c06ae72cfbf06c10faa9d9c3853acacc72baeb7269d6f`。目录没有 Git 历史或修复前独立哈希，故字节级历史未编辑无法独立证明；当前五项原始安全断言完整、未弱化已核实。

### 独立运行与视觉检查

本人执行 `bash /home/ubuntu/voxtype/verify.sh`，日志保存为 `artifacts/delta_reverify.log`，真实退出码 **0**。H1–H3 与 E1–E7 **10/10 PASS**；独立探针 **59/59 PASS、0 FAILED**。H1 Chromium DOM 有实际落字，`paste=1`、`RMS_peak=0.102`、总耗时 3148ms；H2 xterm 实际落字且 PostgreSQL 词表纠偏通过。E7 报告 `leaked_procs=0 | shm_files=0`。收尾额外检查 `/dev/shm/voxtype_s*` 为零，未见本次 Xvfb :99、探针 daemon、测试 sleep 或临时目录关联活进程；8765 的原 PID 5891 保持监听，未重启或调用预览服务。

已通过 `read` 目视检查 `artifacts/h1_control_center_ui.png`：琥珀色“部分桌面/麦克风权限受限”徽标可见；Linux X11 范围、外部推理与单 MIME 快照说明可见；7 种模板与 Diff 主层级清楚。源码存在内联 SVG favicon，并在 busy 状态禁用模板、重润色、配置提交、样本与上传等主要操作。本轮未追加物理多屏和窄屏实测。`requirements.txt` 已列运行 Python 依赖与 Linux 系统工具；尚未做全新机器安装验证。

### Before → After 六维复评分数表

| 维度 | Before | After | 增量依据与保留扣分 |
|---|---:|---:|---|
| 产品审美与交互判断 | 4 | **4** | 受限徽标、隐私/粘贴文案和主要 busy 控件改善；仍保留小屏、可访问性与物理桌面矩阵边界。 |
| 工程实现与调试 | 3 | **4** | 独立首次全套和五项原红灯均转绿；readiness、退出 leader、依赖清单已有实证修正；P1-6 尚需分支回归。 |
| 技术设计与架构 | 3 | **3** | 配置能力收缩、发键前复核合理；OS 适配仍为大模块，事务 finally 在中止路径执行错误还原。 |
| AI 辅助开发与效率 | 2 | **3** | 一轮定向修复保留红灯门禁并形成可复现证据；原始人机决策对话和实际时间预算仍未取得。设计旧架构图仍留有“所有权令牌&SHA-256双校验还原”旧描述，应按单 MIME / SelectionClear 实现统一。 |
| 时间规划、优先级与范围控制 | 3 | **4** | 撤回平台过度承诺、拒绝未实现配置，未为本轮修复扩建原生平台；按 P0/P1 聚焦。 |
| 边界、安全、隐私与产品边界 | 2 | **3** | Origin、WAV、NUL、RAM-only 与外部推理披露已改善；P1-6 的“未触碰”返回与实际 claim 不一致，保留为未关闭项。 |

新总分为 **3.50/5**。原有 P2（控件级密码框识别、多 MIME 剪贴板、真正跨平台、安装包与物理环境矩阵）继续延期，不用本次测试通过替代这些能力的验收。

### Builder 终态补丁注记（P1-6 收尾）
- 根据上述增量复核定位的控制流缺陷，Builder 已将 `os_adapter.py` 中 `pre_paste_win` 二次焦点/敏感窗口复核移出 `try:` 块，并仅在 `claimed is True` 时执行 `finally:` 剪贴板还原；同时同步清理 `docs/DESIGN_AND_DECISIONS.md` 架构图旧描述并重跑全量 `bash verify.sh`（含该分支零剪贴板触碰回归断言）全绿冻结。

## Round-2 Delta Re-Verify（提分包专项复核）

复核时间：2026-12-28 15:43–15:45（UTC+8）。本轮仅审查增量、运行验证并追加报告与证据日志，未修改产品实现或测试断言。

**Round-2：3.83 / 5（23 ÷ 6）。结论：运行门禁通过，Round-1 剩余 P1-6 在受测分支内关闭；标准分发包仍有前端资源遗漏，不签发“独立完整安装已通过”的结论。**

### 逐项核验表

| 核验项 | Pass / Fail | 本轮实跑与源码证据 |
|---|---|---|
| 模块拆分与职责 | Pass | `wc -l`：`os_adapter.py` 625、`window_classifier.py` 79、`x11_bindings.py` 200、`x11_clipboard.py` 252、`platform_skeletons.py` 192 行。分别承担适配协议/热键及注入编排、窗口分类、ctypes 绑定、SelectionOwner/快照、平台骨架。主模块仍较大，但职责抽离真实存在。 |
| 死字段与事务早退 | Pass | `ClipboardSnapshot` 仅有 has_content、mime、data、too_large_media，无 sha256。`os_adapter.py:525–590` 中 pre_paste_win 检查位于 try 前；finally 内由 `if claimed:` 守卫还原。焦点漂移、敏感窗口各断言 claim 为 0；claim 失败断言总调用仅 1 次。这里的“零触碰”准确含义是零 claim/写入，流程此前仍读取快照。 |
| 七项分支回归 | Pass | Step 1 **7/7**。两项发键前中止、未知窗口/claim 失败、tmpfs fail-closed、LLM 空输出/超长退回原文、关闭历史清空 deque 与 latest_record、两平台热键抛 NotImplementedError 均执行生产方法并断言结果。分支测试有显式依赖替身，不应把整个 verify 宣称为完全零 mock。 |
| pyproject 与 CLI | Pass（当前可编辑安装） | 元数据、Python >=3.11、运行依赖、setuptools 构建及 `voxtype.main:main` 入口齐全。`pip show voxtype` 显示 0.2.0 可编辑安装指向本仓库；实跑 `/usr/local/bin/voxtype --help` 成功。`pip wheel --no-deps --no-build-isolation .` 退出 0。日志：`artifacts/round2_packaging.log`。 |
| 标准安装包完整性 | **Fail** | 新构建 wheel 的 20 个成员无 `static/index.html`。`server.py:23,217–219` 仍按 `Path(__file__).resolve().parents[2] / 'static'` 寻找资源，缺失时返回 404。现有可编辑安装依赖源码目录，掩盖了独立 wheel 的控制中心资源缺失。需打包资源并改用包内资源路径；本轮未修改。 |
| 脚本前置巡检 | Pass（源码与本机通过路径） | verify 在测试前用 command -v 检查 python3、Xvfb、openbox、xdotool、xclip、xprop、pulseaudio、pactl、parec、paplay、chromium、xterm、manus-speech-to-text；缺项列出并退出 1。`set -euo pipefail` 保留。未另行模拟缺依赖执行路径。 |
| 独立探针完整性 | Pass | 实测 SHA-256 为 `15f1d5b74dcc60adf27c06ae72cfbf06c10faa9d9c3853acacc72baeb7269d6f`，与指定基线逐字一致，未改动探针；Step 3 **59/59、0 FAILED**。 |
| 全量实跑与清理 | Pass | 本人执行 `bash /home/ubuntu/voxtype/verify.sh`，退出 0；Step 1 **7/7**，Step 2 **10/10**，Step 3 **59/59**，Step 4 通过；随后 find `/dev/shm/voxtype_s*` 无输出。H1 真实 Chromium DOM 落字，paste=1、RMS_peak=0.102、3051ms、clipboard=restored。完整日志：`artifacts/round2_delta_verify.log`。 |
| 前端无障碍与窄屏证据 | Pass（有限范围） | HTML 有 focus-visible、动态 aria-pressed、role=status/aria-live、带 label 的 keepHistoryToggle 与更新事件。已目视读取 `artifacts/h1_control_center_mobile.png`，尺寸 **390×844**，显示单栏布局。截图中的“知道了”按钮文字换行明显，不能以存在截图替代键盘、读屏和全页面交互实测；本轮未重跑移动端浏览器。 |
| Git 基线与干净度 | Pass（审查开始时） | `git status --short` 空输出；HEAD 为 `53797c4 test(ui): verify 390px narrow-screen layout zero horizontal overflow & a11y controls`，前一提交 `de49d24 feat(voxtype): modular Linux X11 voice input daemon, 7 style templates, branch regression tests & zero-mock verify suite`。该历史建立了当前基线，不追溯证明更早修改过程。本轮追加报告后工作树会有评审变更，未替用户提交。 |

### 六维度分数演进

| 维度 | Initial | Round-1 | Round-2 | 本轮评分依据与扣分 |
|---|---:|---:|---:|---|
| 产品审美与交互判断 | 4 | 4 | **4** | 增补无障碍语义与 390px 截图，但无读屏、完整键盘矩阵及物理多屏验证；窄按钮文字仍换行。不因少量属性直接升至 5。 |
| 工程实现与调试 | 3 | 4 | **4** | 七项分支回归、全量实跑和 CLI 构建有证据；独立 wheel 遗漏前端资源，维持 4 而非满分。 |
| 技术设计与架构 | 3 | 3 | **4** | 五模块职责拆分、移除死字段、事务早退与 claimed 守卫均核实；保留单 MIME 与控件识别限制。 |
| AI 辅助开发与效率 | 2 | 3 | **3** | 增量修复收敛且保留独立门禁；没有新增原始人机决策记录或真实效率测量，不凭代码变多提分。 |
| 时间规划、优先级与范围控制 | 3 | 4 | **4** | 针对既有缺陷补回归、收缩平台承诺，未扩建跨平台；原始计划实际耗时仍缺证据。 |
| 边界、安全、隐私与产品边界 | 2 | 3 | **4** | 原 P1-6 零写入回归成立；tmpfs、LLM 降级和历史清空分支全过。焦点窗口级而非控件级、外部服务留存与平台矩阵仍有边界。 |
| **平均分** | **2.83 / 5** | **3.50 / 5** | **3.83 / 5** | **17 → 21 → 23，均按六维等权计算。** |

### 剩余客观局限

标准 wheel 缺前端资源是本轮新增的明确交付缺陷，建议按 P1 修复并在隔离安装目录验证首页，不能用源码可编辑安装代替分发验收。Linux X11 仍是唯一完整运行平台；macOS/Windows 仅骨架。七项单测为确定性分支验证，未覆盖 `/dev/shm` 所有挂载/权限失败方式、LLM 长度阈值临界值或真实桌面并发竞态的全部时序。

窗口 ID 无法识别浏览器 tab/密码控件，焦点检查与发键之间仍非操作系统原子事务。剪贴板只备份单个首选 MIME；外部 ASR/LLM 的服务端留存不受本地清历史控制。390px 截图与无障碍属性已核对，但读屏、完整键盘路径、物理多屏及全新机器依赖安装未在本次两分钟增量复核中实测。

## Round-3 Final Delta Re-Verify（4 Gap 闭环终审）

复核时间：2026-12-28 16:03–16:05（UTC+8）。本轮亲自阅读源码、测试及协同日志，目视移动端截图并执行完整验证；仅追加本报告与 `artifacts/round3_delta_verify.log`，未修改业务或测试代码。

**终分：3.83 / 5（23 ÷ 6），维持 Round-2。自动化运行门禁通过；4 Gap 尚未全部按声明闭环。** 包资源遗漏、键盘操作和指定安全边界已修复；独立安装测试的描述及协同时间账单仍有证据缺口，不以全绿测试替代这两项审计。

### 逐项 Pass / Fail 与实跑证据

| 核验项 | 结果 | 源码及本次实跑证据 |
|---|---|---|
| Gap B：wheel 静态资源完整性 | Pass | `pyproject.toml` 的 package-data 为 `voxtype = ["static/*.html"]`；包内 HTML 与仓库 HTML 经 cmp 一致。`server.py:218–220` 优先包内资源，再回退源码路径。Step 4 实际构建 wheel（21 成员），断言包含 `voxtype/static/index.html`；隔离服务首页 HTTP 200、no-store、Token 正确且包含全部 7 模板。原资源遗漏已关闭。 |
| Gap B：真正安装并执行独立 CLI 的测试声明 | **Fail（部分完成）** | `test_packaging_and_a11y.py:125–153` 实际使用 `ZipFile.extractall(site_dir)`，再以 `python -c` 导入 `voxtype.main.main`，没有 pip 安装或调用生成的 `voxtype` 控制台脚本。移除继承的源码 PYTHONPATH 后，将 PYTHONPATH 设为 `/tmp/.../isolated_site` 并断言模块来源；cwd 为 `/tmp/voxtype_wheel_iso_*`，不是字面 `/tmp`。这证明脱离源码的 wheel 载荷可运行，不证明标准安装/CLI 完整链。测试文档“installs”与实现有差距；隔离仍共用现有 Python 依赖。 |
| Gap B：空 PATH 前置巡检负向测试 | Pass | `test_unit_branches.py` 用 `/bin/bash`、空临时目录 PATH 运行 verify，断言非零退出及 Missing required runtime binaries、Xvfb、xdotool。Step 1 本次确实执行该测试并通过；dirname 也缺失不改变所断言的 Step 0 错误输出。 |
| Gap C：真实键盘交互 | Pass | Step 4 启动真实 headless Chromium；CDP `Input.dispatchKeyEvent` 逐次 Tab 寻焦，Enter 切 formal_doc，断言 aria-pressed=true 及 `/api/state` config.style；继续 Tab/Space，断言 checkbox=false 及后端 keep_history=false。不是用 JS click 冒充键盘。两项本次均 PASS。 |
| Gap C：390px 按钮与溢出 | Pass（受测页面状态） | 亲自目视 `h1_control_center_mobile.png`（390×844），「知道了」单行。Step 4 本次布局断言 scrollWidth=390、clientWidth=390，按钮高28px。尚非所有页面状态或读屏验收；测试收集 Runtime.exceptionThrown，不等同完整 console.error 审计。 |
| Gap D：tmpfs 挂载与 fail-closed | Pass（指定分支） | `audio.py:43–61` 从 `/proc/mounts` 按最长匹配挂载点确定 tmpfs，读取失败返回 False；创建目录同时要求存在、可写及 tmpfs。本机 `/proc/mounts` 显示 /dev/shm 为 tmpfs。Step 1 通过不存在、mock 非tmpfs、mock 无写权限拒绝分支。非tmpfs/无权限为确定性替身测试，并未实际重挂载或变更宿主权限；没有伪称完整挂载解析矩阵。 |
| Gap D：LLM 精确临界长度 | Pass | `test_llm_length_guardrail_exact_boundary` 直接调用生产 polish 方法，以假客户端返回可控响应；200、240字符保留，201、241退回对应原文并标 degraded。Step 1 本次执行通过。该项是单测，不是外部 LLM 实际生成临界输出。 |
| Gap A：人机协同与真实时间账单 | **Fail（证据部分吻合，声明未闭环）** | `HUMAN_AI_LOG.md` 的HUD 15:07:48、探针15:16:51与 stat 相符；de49d24/53797c4/8f5271d 与 git log 对应，设计文档亦记录追问和范围收缩。但日志 mtime 为16:01:19，却把加练15:36–16:05写成已完成的实际29分钟；本次启动16:03:33时结束时间仍在未来。Gate 1起点及55分钟实际账单缺同期原始记录；文件mtime和后建Git不能证明人工对话与全程耗时。“全程零 Mock”与分支测试中的 mock.patch/假客户端直接矛盾，“编码期零返工”“全部一次性落地”也未获本轮证据支持。保留D4扣分，不擅改该日志。 |
| 独立探针完整性 | Pass | 执行前后 SHA-256 均为 `15f1d5b74dcc60adf27c06ae72cfbf06c10faa9d9c3853acacc72baeb7269d6f`，与指定字节基线一致；Step 3 59/59、0 FAILED。 |
| 全量实跑及收尾 | Pass（受测进程范围） | 亲自执行 `bash /home/ubuntu/voxtype/verify.sh`；日志记录 ROUND3_EXIT_CODE=0。Step 1 10/10、Step 2 10/10、Step 3 59/59、Step 4 5/5、Step 5通过。E7 leaked_procs=0、shm_files=0；16:04:57另查 /dev/shm/voxtype_s* 无输出，未见测试临时目录关联活进程、Xvfb :99 或测试sleep。既有8765预览PID8312保持运行，不当作孤儿清除。 |

证据主入口：`artifacts/round3_delta_verify.log`，含本次完整stdout/stderr、真实退出码及独立收尾检查。无孤儿结论限定本轮可识别测试进程，不扩大为所有进程逃逸情形的保证。

### 六维评分演进总表

| 维度 | Initial | Round-1 | Round-2 | Round-3 | 终轮判断 |
|---|---:|---:|---:|---:|---|
| 产品审美与交互判断 | 4 | 4 | 4 | **4** | 指定键盘路径、窄屏按钮均有实证；读屏与物理桌面矩阵未验，不给满分。 |
| 工程实现与调试 | 3 | 4 | 4 | **4** | 全套绿灯且wheel资源已补；解压执行仍未覆盖标准安装生成CLI路径及全新环境。 |
| 技术设计与架构 | 3 | 3 | 4 | **4** | 包内资源优先及挂载识别合理；本轮未增加足以授予5分的系统级架构实证。 |
| AI辅助开发与效率 | 2 | 3 | 3 | **3** | 新增协同日志有用，但未来时间写为实际、零Mock绝对表述和原始对话证据缺口仍在。 |
| 时间规划、优先级与范围控制 | 3 | 4 | 4 | **4** | 定向修复未扩建跨平台；维持范围控制得分，不为未证实的55分钟账单加分。 |
| 边界、安全、隐私与产品边界 | 2 | 3 | 4 | **4** | tmpfs失败与四个长度临界值均补回归；控件级误贴和外部推理留存边界不变。 |
| **平均分** | **2.83/5** | **3.50/5** | **3.83/5** | **3.83/5** | **17 → 21 → 23 → 23，六维等权；不因修复局部缺陷自动升满分。** |

### 仍客观存在的硬边界

Linux X11在Xvfb、虚拟PulseAudio与真实Chromium/xterm下的闭环已实跑；macOS/Windows仍是未实现骨架，Wayland未交付，不能称跨OS真机通过。顶层窗口ID/类名不能识别同窗密码框或tab/控件切换，焦点复核与发键仍非OS原子事务；剪贴板仅单MIME快照。物理麦克风、多屏/HiDPI与真实读屏未验。音频和文本会提交外部ASR/LLM，本地清理不控制外部服务留存。指定两条键盘路径和390px当前状态通过，不外推全部无障碍合规。

## Round-4 Independent Final Re-Verify（路线 2 硬核突破终审）

复核时间：2026-12-28 16:21–16:23（UTC+8）。亲自阅读源码及五项增量提交，运行完整 verify.sh。仅更新本报告及 `artifacts/round4_delta_verify.log`，未改业务或测试代码。

**终分：4.00 / 5（24 ÷ 6）。运行门禁通过；路线 2 的全部严格声明尚未闭环。** 真安装、密码角色检测与双MIME恢复均有真实增量；严格超时、指定现场标题及全时段错误审计仍有缺口，不按目标分数倒推结论。

### 增量提交核验

| 提交 | 结果与证据 |
|---|---|
| `0c9fdad` | Pass（当前终态）：真实venv安装替代解压执行，修订协同日志时间纪律；其pip入口由下一提交修正。 |
| `ff0742c` | Pass：使用venv自己的Python执行 `-m pip`。 |
| `5d9ca82` | 部分Pass：增加独立AT-SPI模块、多目标分发和真实桌面回归；严格超时及完整错误审计见下表Fail。 |
| `b89a723` | Pass：告警Enter包括rawKeyDown、char、keyUp，实际关闭断言通过。 |
| `bbe4084` | Pass：SIGKILL模拟daemon突断，实际断连横幅断言通过；不是正常退出测试。 |

### 逐项 Pass / Fail 与实跑证据

| 核验项 | 结果 | 源码及本人实跑证据 |
|---|---|---|
| 真实venv、pip安装及CLI（Round-3 Gap B） | **Pass，关闭** | `test_packaging_and_a11y.py:132–175` 使用 `venv.create(..., with_pip=True)`、venv Python执行 `pip install --no-deps --force-reinstall <wheel>`。模块路径断言在venv且不在仓库；删除PYTHONPATH、cwd字面为 `/tmp`，直接执行venv/bin/voxtype。首页HTTP 200、no-store、token和七种模板全部通过。venv开启system_site_packages=True，产品包隔离成立，依赖仍共享宿主，未证明全新机器依赖安装。 |
| AT-SPI密码控件真实阻断 | **Pass（受测角色）** | Step 5实际使用Xvfb :97、dbus-run-session、at-spi-bus-launcher、Chromium force-renderer-accessibility。输出 `reason=atspi_password_control:password-text`，断言injected=False、hold_reason=sensitive_window、preserved_untouched，外部canary内容保持字节一致。`os_adapter.py:272–276`集成角色检测；注入在快照之前检查敏感性并早退，支持本路径未读写剪贴板。canary本身仅证明最终内容不变。 |
| 指定普通标题及现场分类器对照 | **Fail（证据不完整）** | HTML确实设置Acme Notes Workspace；但is_sensitive=False只对硬编码标题调用classify_window断言，未对现场标题或现场窗口纯窗口分类结果断言。本次输出实际是 `title='Untitled - Chromium'`。密码角色阻断成立，指定标题页面就绪与现场窗口级分类对照未完整验证。 |
| 深度/节点限制与无D-Bus回退 | **Pass（遍历范围）** | 默认深度14、节点600，每节点至多64子项、至多32应用；异常返回None。本人移除DBUS_SESSION_BUS_ADDRESS直接调用，实际返回None。None表示退回窗口规则，并非拒绝所有注入。 |
| 严格有界总超时 | **Fail** | `atspi_inspector.py:50–95`只在同步调用之间检查deadline，get_desktop/get_child_count/get_role无本预算控制的取消或隔离。本人以延迟250ms的get_child_count依赖替身调用生产函数，timeout_ms=30，实际250ms才返回None。此为确定性分支实验，不是现场D-Bus故障实测；证明函数没有所声明的严格总时限。 |
| UTF8_STRING + text/html恢复 | **Pass（正常双目标事务）** | Snapshot.targets保存bytes映射，SelectionRequest按目标分发，finally传回完整targets。Step 5真实xterm粘贴前后，xclip分别读两目标，均字节一致，输出multi_mime_utf8_and_html_clipboard_restored_byte_for_byte。快照实际逐目标顺序读取，并非并行/原子快照，未覆盖读取期间外部owner变更。 |
| 全量console/error审计 | **Fail（部分实现）** | 已监听Runtime.exceptionThrown、consoleAPICalled(error)、Log.entryAdded(error)，并启用Runtime/Log。但零错误断言仅在331–333行，早于告警关闭和daemon断连；后续继续收集却未再断言或最终排空。全绿仅证明该断言时点之前已收集错误为零，未证明所有状态全程零错误。 |
| 空态、告警键盘关闭、断连与390px | **Pass（指定断言）** | emptyHero可见、Enter移除alertBox.show、断连banner.show均实跑通过；sw=390/cw=390，按钮28px。告警用JS focus定位后发真实Enter，不是完整Tab寻焦；断连后未重新断言窄屏溢出。 |
| 协同日志纪律（Round-3 Gap A） | **Pass（文档修正），引文真实性来源受限** | 删除未来结束时间、全程零Mock、零返工绝对表述；区分stat/git锚点、阶段估算和Step 1确定性替身。Git四个时间锚点吻合。附录8条引文，前4条标压缩后保留、后4条标秒级UTC+8时间。本独立上下文没有早期消息原件，只核实来源分级与内部一致性，不追认逐字真实性或实际总耗时。旧P2列表与下一行明确移出P2条目并存，存在轻微文档可读性残留。 |
| 探针零修改 | **Pass** | 前后SHA-256均为 `15f1d5b74dcc60adf27c06ae72cfbf06c10faa9d9c3853acacc72baeb7269d6f`；相对Round-3基线c44bb1b，该文件Git diff为空。 |
| 全量验证及收尾 | **Pass（本轮可识别进程范围）** | 日志 `ROUND4_VERIFY_EXIT_CODE=0`；Step 1 10/10、Step 2 10/10、Step 3 59/59、Step 4 6/6、Step 5 2/2、Step 6零残留。H1真实DOM落字、paste=1、RMS_peak=0.183、2610ms、clipboard=restored。E7 leaked_procs=0/shm_files=0。16:22:33独立find无输出；未见本轮:97/:99 Xvfb、测试临时目录相关活动进程或测试sleep。 |

保留既有8765预览PID8312。AT-SPI PID13188、13194、13196及系统/会话D-Bus在本轮早期已存在，未误认作本次泄漏或擅自终止。日志含完整输出、退出码、哈希、独立超时分支结果及收尾进程列表。

### 六维评分演进总表

| 维度 | Initial | Round-1 | Round-2 | Round-3 | Round-4 | 本轮评分依据 |
|---|---:|---:|---:|---:|---:|---|
| 产品审美与交互判断 | 4 | 4 | 4 | 4 | **4** | 指定状态及窄屏通过；完整键盘、读屏和所有状态布局未验。 |
| 工程实现与调试 | 3 | 4 | 4 | 4 | **4** | 真安装及桌面突破有价值；超时和错误审计缺口阻止满分。 |
| 技术设计与架构 | 3 | 3 | 4 | 4 | **4** | 独立检查器与目标分发合理；同步IPC预算及跨目标一致性未封闭。 |
| AI辅助开发与效率 | 2 | 3 | 3 | 3 | **4** | 针对独立红灯持续纠偏并保留探针，补真实安装与技术实证；来源分级和估算纪律明显改善，升1分。自述耗时和压缩引文不作满分依据。 |
| 时间规划、优先级与范围控制 | 3 | 4 | 4 | 4 | **4** | 聚焦明确授权突破，不扩建跨OS；初期耗时仍无同期完整记录。 |
| 边界、安全、隐私与产品边界 | 2 | 3 | 4 | 4 | **4** | 密码角色和双MIME突破真实；不可用回退、总时限与原子性边界保留。 |
| **平均分** | **2.83/5** | **3.50/5** | **3.83/5** | **3.83/5** | **4.00/5** | **17 → 21 → 23 → 23 → 24，六维等权。** |

### 剩余缺口与硬边界

**P1：** 给AT-SPI同步IPC提供真正可控的总预算；补现场标题及纯窗口分类对照；在告警关闭与断连之后完成最终错误审计，并明确预期网络断连日志策略。当前全绿门禁未覆盖这些声明强度。

**P2/硬边界：** 仅Linux X11已形成受测闭环。macOS/Windows仍为未实现骨架，Wayland未交付。绑定、可访问性桥或D-Bus不可用时返回None，退回窗口规则；未覆盖全部应用，焦点检查与粘贴非OS原子事务。双MIME正常恢复不涵盖任意格式、INCR大载荷、并发owner变更或进程退出后持久性。venv共享宿主依赖，尚非全新机器安装。物理麦克风、多屏/HiDPI、真实读屏及跨OS硬件未验；外部ASR/LLM服务端留存不受本地清理控制。

## SOP Retro
- **双专家透镜与独立红灯探针价值显著**：门禁 1 提前消除了 `xclip` 孤儿进程与同源 CORS 隐患，门禁 3 独立探针与轻量增量复核又真实捕获了 leader 早退后代存活、Origin scheme 丢失、46-byte 截断 WAV、NUL 词表、以及发键前中止分支误触发 `finally` 的 6 处隐蔽缺陷。
- **诚实边界优于铺大范围**：本轮果断撤回 macOS/Windows “原生已实现”的过度宣称、下线未实现的 `push_to_talk` 并明确区分本地 `/dev/shm` 零落盘与外部 ASR/LLM 云推理，比强行堆骨架更能经受面试追问。
- **下次可优化点**：在编码初期即初始化 `git` 仓库并编写 `requirements.txt` 与独立分支级单测（覆盖 `try/finally` 早退路径），可让增量复核获得精确的 `git diff` 审计基线。
