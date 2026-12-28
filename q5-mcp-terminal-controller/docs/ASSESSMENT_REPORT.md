# 独立面试官审计报告

**总体评分：3.17 / 5（19 ÷ 6）。结论：有条件不通过交付验收，必须先修复两个 P0。**

项目确实实现了可由 Agent 使用的持续 PTY 会话，不是单次 shell 包装。真实 MCP 客户端能完成创建、状态保持、交互输入、增量读取及终止闭环。但“终止后无遗留进程”和“结构化错误代表操作未执行”两个关键可靠性承诺被独立测试推翻。当前适合可信单用户原型，不应以 README 的“production-oriented / zero zombie-orphan”表述验收为稳定终端能力。

审计日期：2026-12-28。审计未修改生产源码。检查范围包括 `src/mcp_terminal/` 全部模块、README、examples、两份设计及调试文档、全部现有测试和启动脚本。评分基于当前实现及实测，不预先计入开发者后续修复。

## 1. 运行与独立证据

亲自运行 `bash /home/ubuntu/mcp-terminal-controller/verify.sh`，退出码为 0。15 个测试在 **15.66 秒**内全部通过；stdio 客户端示例完成 REPL、确认提示、流式读取、Ctrl+C 和终止。脚本最后报告零僵尸。完整原始输出在 `audit_evidence/verify.log`。

另行编写 `audit_evidence/probe_client.py`，使用已安装的官方 **mcp 2.4.1 ClientSession**，启动真实 stdio / Streamable HTTP 服务和真实子进程，不使用 mock。复现方式：

```bash
cd /home/ubuntu/mcp-terminal-controller
.venv/bin/python docs/audit_evidence/probe_client.py
```

脚本使用临时工作区，完成后主动清理自己制造的遗留进程。结构化结果在 `audit_evidence/probes.json`；输出在 `audit_evidence/probes.log`；鉴权异常堆栈在 `audit_evidence/http_stderr.log`。脚本第一次运行因审计客户端对非 ASCII 头默认使用 ASCII 编码而中断；改为 Latin-1 字节头后完整重跑成功，报告引用完整第二轮结果。

| 独立探测 | 实测结果 |
|---|---|
| P0 Agent 闭环 | shell 中 `export AUDIT_VAR=42`、`cd state` 后下一次命令保持状态；看到 `AUDIT_PROMPT:`，写入 `yes` 后收到 `ANSWER=yes`；HTTP 官方 SDK 收到 `HTTP_AUDIT_OK`。 |
| 负游标、零读取长度、过大等待、65537 字节写入 | 返回 `INVALID_ARGUMENT`，服务继续运行。空写入是成功的 0 字节 no-op，NUL 写入允许作为原始 PTY 输入。 |
| 创建参数及 env | 空 `command` 静默变为 shell；NUL command 返回 `SPAWN_FAILED`；数值型 env 由 SDK 类型校验拒绝；NUL env 值返回 `INVALID_ARGUMENT`。显式 PATH、LD_PRELOAD 和 AUDIT_TOKEN override 被允许。 |
| 错误命令副作用 | `terminal_run_command(command='echo EXECUTED_DESPITE_REJECTION > unexpected_side_effect', wait_ms=-1)` 返回 `INVALID_ARGUMENT`，文件却实际生成。 |
| 未来游标 | `cursor=10**12` 成功返回，并把共享 last_read_cursor 推至该值；新输出已产生，默认读取仍为空且 unread_bytes=0；显式旧游标能读到新输出。 |
| UTF-8 小读取 | 运行中的会话输出完整“你”（3 字节），连续两次 `max_bytes=1` 都返回空、next_cursor=0、unread_bytes=3、has_more=false。 |
| 跨块 OSC | 先输出 `ESC ] 0;PRIVATE_TITLE`，延迟后输出 BEL + VISIBLE；默认 strip_ansi 首次仍暴露 `0;PRIVATE_TITLE`。 |
| 非 UTF-8 / 密码 PTY | 非 UTF-8 输出变为替换字符，NUL 被清洗；getpass 的 ECHO-off 密码没有出现在读取输出中。 |
| 无界输出与并发读 | `yes` 输出约数 MB，32 KiB buffer 保持有界，force terminate 约 0.1 秒返回且 leader PID 消失；12 个并发显式游标读取结果一致。 |
| 交互 shell 前台任务清理 | Python 前台任务忽略 SIGHUP；force terminate 返回 terminated，shell PID 已退出，但任务 PID **5904 仍为 S（存活）**。审计脚本随后清理并回收。 |
| stdio / HTTP 断连 | stdio 客户端正常关闭后直接 sleep PID 消失；HTTP SDK 正常关闭 MCP transport 后终端 sleep PID 仍为 S，直到服务退出。 |
| HTTP Origin / Host / Bearer | 非法 Origin 前缀返回 200；正常恶意外站 Origin 为 403；三个恶意 Host 均为 421；错误 ASCII token 为 401，Latin-1 `Bearer é` 为 500。 |

额外在 SessionManager 层重复 30 次创建、强制终止及 remove：`/proc/self/fd` 为 **8 → 8**，未观察到 fd 增长（`audit_evidence/fd_cycles.json`）。审计收尾后所有跟踪 PID 均消失，容器中未见僵尸。此前遗留任务是活进程泄漏，并非僵尸；不能用“零 Z 状态”检查代替孤儿进程检查。

## 2. 六维评分

| 维度 | 分数 | 具体依据与扣分 |
|---|---:|---|
| 产品审美与交互判断 | **3 / 5** | 八个工具命名一致，cursor、truncated、exit_code 等结构化字段方便 Agent 使用，客户端配置清楚。扣分：schema 没有数值边界或 special_key enum；空 command 语义含糊；`ok:false` 工具结果与 SDK `is_error` 类型错误为两套错误契约；未来游标和小读取产生误导的“无输出”状态。 |
| 工程实现与调试 | **3 / 5** | 实际双传输 E2E、15 个测试和自验证通过；30 次 fd 周期稳定；模块划分紧凑，调试文档有 SDK 迁移和启动双回显根因。扣分：独立探测确认错误返回后的真实副作用和前台任务遗留；verify.sh 的僵尸检查只是 WARN，不查孤儿，仍会宣称 ALL PASSED；依赖最低版本与使用的 v2 API 不匹配。 |
| 技术设计与架构 | **3 / 5** | 协议、manager、PTY、buffer、security 分层清楚；有界缓冲和已退出会话保留有实际价值；ADR 解释了 quiet settle 与 direct-command 的取舍。扣分：把 shell PGID 当成全部任务边界；共享默认游标可被任意显式读取污染；清洗器无跨块状态；文档将路径校验称为“non-bypassable”，实现仍有路径 TOCTOU 窗口。 |
| AI 辅助开发与效率 | **4 / 5** | 设计文档明确记录用户 pre-code critiques、`all a` 选择、Gate 2 反馈及落实项；源码聚焦，无无关 UI 或大型脚手架。扣分：人类评审记录属于仓库内开发者记录，没有独立对话证据；“zero orphan / non-bypassable”等绝对承诺未被相应对抗回归支撑。 |
| 时间规划、优先级与范围控制 | **4 / 5** | 明确 55 分钟时间盒、P0/P1/Non-Goals，P0 正常路径完整；resize 已接通，未出现半成品 UI。扣分：把两种 transport 和 remote handshake 同时铺开后，遗漏终止隔离和先校验再执行这些更核心的可靠性问题；设计图仍写 7 tools 并引用不存在的 audit.py。 |
| 边界、安全、隐私与产品限制 | **2 / 5** | 默认 loopback、Bearer 常量时间比较、Host allowlist、host env allowlist、配额、watchdog、审计输入省略及 ECHO-off 实测有效。扣分：Origin 是字符串前缀比较，非法头进入初始化；未授权非 ASCII 头触发异常；终止边界失效；HTTP 断连保留终端缺少明确所有权契约。README 的 OS 权限边界说明是正确的，不因没有容器本身扣分。 |

## 3. 优先缺陷清单

### P0 (Must Fix)

**P0-1：先执行，后校验读取参数，错误返回有真实副作用。**

证据：`invalid_run_side_effect`；`pty_session.py:449–457` 先调用 write，再由 read 在 `358–363` 校验 wait/settle/max_bytes。Agent 看到 INVALID_ARGUMENT 后可能修正参数重试，重复部署、写文件或付款类脚本。必须在任何 PTY 写入前校验全部参数，并添加“非法 wait_ms / settle_ms / max_bytes 不产生文件或进程副作用”的真实 MCP 回归测试。不能只换错误消息。

**P0-2：强制终止无法清理交互 shell 的前台进程组，却报告 terminated。**

证据：`interactive_foreground_job_teardown`，PID 5904 在返回后仍存活。`pty_session.py:474–487, 489–521` 只对最初 shell PGID 发信号；交互 bash 的 job control 会创建其他 PGID。任务无须主动 setsid，仅忽略 SIGHUP 即可逃过清理。应识别 PTY 前台 PGID并处理 session 内其他任务；强保证需更可靠的 OS 进程归属机制。必须覆盖普通 foreground、后台任务、HUP-ignore 与 leader 提前退出，并避免 PID 复用误杀。对主动 daemonize 的限制可以单独声明，不能掩盖正常 shell job-control 情形。

### P1 (High-Value Fix in 10-15m)

| 缺陷 | 证据、根因与最小修复方向 |
|---|---|
| **P1-1：Origin 非法前缀放行** | `http_auth.py:70–83` 使用 startswith；`http://localhost:80.evil.example`、`http://127.0.0.1:123@evil.example`、`http://localhost:bogus` 均初始化 200。应解析 scheme/hostname/port，拒绝 userinfo、路径及非法端口，精确比较规范化 origin；增加回归。测试携带正确 token，未发现 Bearer 绕过；这些头部分不是浏览器会生成的规范 Origin，严重度不夸大为无认证 RCE。 |
| **P1-2：非 ASCII Bearer 触发 500** | `http_bad_auth` 与真实 ASGI 堆栈：`hmac.compare_digest(str,str)` 不支持非 ASCII。头可由未授权请求提交。拒绝非 ASCII token 输入或使用固定编码 bytes 比较，统一返回 401，并验证服务继续可用。 |
| **P1-3：未来游标污染默认读取** | `future_cursor_poison`；ring_buffer.py:154–162 原样返回未来 cursor，PTY read:412–413 更新共享默认游标。应拒绝 cursor > total_bytes 或 clamp，并保证显式读取不把默认游标推进到不存在的字节位置。 |
| **P1-4：合法小读取不前进且 has_more 错误** | `utf8_small_read_stall`；ring_buffer.py:182–186 把 max_bytes 截出的完整字符前缀误当作“等待更多数据”，实际完整字符已在 buffer。应允许最多补齐一个 UTF-8 字符，或明确拒绝过小读取值；给出可恢复信号，不能永久返回 has_more=false。 |
| **P1-5：声明的依赖版本不可复现** | pyproject.toml 接受 `mcp>=1.10.0`，server.py 却导入 v2 的 `mcp.server.mcpserver.MCPServer`，测试还直接依赖 httpx2。实际环境为 2.4.1，调试文档也承认 v2 破坏性迁移。限定已验证的 v2 区间或真正兼容 v1，补充锁定/最低版本安装检查。此项为代码契约缺陷，审计未另建 v1 环境执行。 |
| **P1-6：验收脚本对泄漏不失败** | verify.sh:23–29 发现 zombie 只 WARN，未关联本次启动 PID，也未检测活孤儿，随后输出 ALL PASSED。改为跟踪测试进程树、前后 fd/PID 基线，新增泄漏应非零退出；容器已有无关 zombie 不应被误归责。 |

以上“10–15m”指单项聚焦修复与回归，不是承诺全部可在一轮内完成；P0-2 可能涉及架构取舍，应优先处理而不是用超时等待掩盖。

### P2 (Defer to Known Limitations)

- **P2-1：无状态 ANSI/OSC/CR 清洗。** split_osc 实测泄出标题控制序列内容；CR 跨读取边界也不能保证终端最终渲染语义。短期声明是“单块最佳努力清洗”，后续实现流式状态机。不能宣称终端输出天然可信，Agent 仍需把进程输出当作不可信数据。
- **P2-2：HTTP 终端与 MCP transport 无所有权绑定。** 官方 SDK 关闭 transport 后 sleep 仍存活。可信单用户的重连持久化可以保留，但须明确 disconnect、TTL、人工终止及重连恢复语义；不适合共享 token 的多租户。stdio 正常断连清理在本轮通过；强杀整个 server 的保证未测试。
- **P2-3：安全边界文案与路径竞态。** realpath/commonpath 能拒绝静态 traversal，但校验与 Popen 使用路径之间没有 dirfd pinning。建议去掉“non-bypassable”绝对表述，说明 cwd 校验不是隔离；若以后承诺抗竞态，再用目录句柄固定启动位置。本轮没有成功复现 symlink race，不将其写为已确认逃逸。
- **P2-4：env、secret 与输入语义。** 显式 env 能覆盖 PATH/LD_PRELOAD 并传入 secret，在允许任意 shell 的单用户模型下属于授权能力，应说明其与 host-secret scrubbing 的区别。`sensitive=true` 仅保护 audit，不保证所有 PTY 输出脱敏；ECHO-off 实测有效。空 create command 应规范为拒绝或明确 shell 模式；完整二进制输出保真不在当前文本接口能力内。

## 4. 五个面试追问

1. 你的 killpg 为什么能覆盖交互 bash 的全部任务？请画出 shell SID、shell PGID、前台 Python PGID，再解释 leader 已退出时如何清理、回收并避免 PID 复用误杀。
2. Agent 收到 INVALID_ARGUMENT 时，能否安全重试？请说明写入与参数验证的原子边界，以及 PTY 部分写入超时后如何避免重复执行。
3. 显式游标读取为什么要修改共享默认游标？两个 Agent 同时读同一 session 时，游标归属、future cursor、UTF-8 小读取和 buffer eviction 应有什么一致性契约？
4. Origin 允许任意端口为什么可以用 startswith？请区分浏览器规范 Origin 与任意 HTTP 头、Host 检查与 Bearer 的责任，并解释非 ASCII token 怎样被处理为稳定的 401。
5. HTTP 客户端 DELETE/断连后终端应该继续运行多久、由谁拥有？在没有租户身份和 kernel sandbox 的设计下，你愿意对 fd、孤儿、secret 与任意 MCP 客户端兼容性分别承诺什么，并用哪条测试证实？

## Post-Assessment Human Triage & Polish Log

本节为 2026-12-28 独立 Delta 审计追加，原报告保留不变。仅根据当前源码、亲自执行的测试及额外反例判断；不把开发者的修复声明当作关闭证据。

### **Fixed in Bounded Polish Round**

- **P0-1 已关闭**：`run_command` 在 PTY 写入前统一校验 wait/settle/max_bytes、命令和长度；真实 MCP 非法参数测试确认没有创建副作用文件。
- **P0-2 部分修复、尚未完全关闭**：新增 SID 枚举、`tcgetpgrp` 前台组发现及残留成员清扫；force/non-force 的前台 HUP-ignore、后台任务测试均通过。但旧 PID/PGID 仍无身份复核即被发信号，leader 提前退出与 PID 复用安全要求未完整覆盖。
- **P1-1 部分修复、尚未完全关闭**：改为 `urlsplit` 精确匹配，原列举的前缀攻击均被拒绝；解析异常未被捕获，新增畸形 Origin 反例仍抛异常。
- **P1-2、P1-3、P1-4、P1-5 已关闭**：UTF-8 bytes 常量时间 token 比较；拒绝未来游标且显式读取不推进默认游标；公开读取下限为 4，UTF-8 分段有进展；声明 `mcp>=2.0.0,<3.0.0` 并补齐开发依赖 `httpx2`。
- **P1-6 部分修复、尚未完全关闭**：新增僵尸基线差分及发现泄漏后的非零退出，但活进程检查仍只按硬编码命令关键字筛选，不能覆盖任意测试子进程。
- **空/NUL command 规范化已实现**：create 拒绝空串、纯空白及 NUL，返回 `INVALID_ARGUMENT`；省略 command 保留交互 shell 模式。
- **独立 verify.sh 结果**：亲自运行 `bash /home/ubuntu/mcp-terminal-controller/verify.sh`，退出码 **0**，**21 passed in 28.84s**，官方 stdio walkthrough 成功，脚本报告 **0 新增僵尸 / 0 命中的活孤儿**。另行 `ps` 未观察到僵尸；这属于本次运行观测，不是对任意子进程零泄漏的证明。原始执行输出保存于 `/home/ubuntu/terminal_full_output/2026-12-28_06-30-24_730684_413.txt`。额外探测所创建的进程已主动终止并回收。

### **Intentionally Deferred (Known Limitations & Next Steps)**

- **P2-1**：ANSI/OSC/CR 仍是单块最佳努力清洗；后续需跨 chunk 状态机，不能把清洗后输出当作可信指令。
- **P2-2**：HTTP 重连持久化适用于可信单用户；transport 与终端无多租户所有权绑定，需后续定义租户、disconnect、TTL 和恢复契约。
- **P2-3**：cwd 使用 realpath/commonpath，没有 dirfd 固定目录，TOCTOU 抗竞态保证未实现；应用路径校验不等于 OS 隔离。
- **P2-4**：调用者显式 env override（含 PATH/LD_PRELOAD/secret）仍是授权能力，不能与 host-secret scrubbing 混淆；文本接口不承诺无损二进制输出，sensitive 仅保护审计而非所有输出。空/NUL command 子项已修复。
- **主动 setsid() daemonization**：脱离原 SID 的进程不在当前归属边界内，强保证需要 cgroup 或 PID namespace/container 隔离。

上述 P2 延期边界在 README 和设计文档已有披露。架构图与 ADR 已同步 **8 tools**，未再引用不存在的 `audit.py`，未见 `non-bypassable` 绝对宣称；设计范围中的“7 P0 + resize stretch”是阶段划分，不是当前工具数。仍残留范围条目中的“zero zombies/orphans”绝对措辞以及文末孤立 D4 表格行，不能据此视为完全完成文档清理。本次未取得新的独立人类决策记录，不替开发者补造授权历史。

## Delta Re-Verification & Updated Scores

### **Defect Closure Table**

| ID | Status (CLOSED / OPEN) | Observed Verification Evidence |
|---|---|---|
| P0-1 | CLOSED | `pty_session.py:477–494` 在写入前校验读取边界及命令长度；真实 MCP 4 组非法参数均返回 INVALID_ARGUMENT，文件副作用为零。 |
| P0-2 | OPEN | SID/tcgetpgrp 根因修复有效，force/non-force HUP-ignore 前台及后台任务测试通过；但 `519–610` 无条件加入历史 self.pid/self.pgid，随后直接 kill/killpg，无 starttime/pidfd 或信号前身份复核。已退出会话仍可凭残留 SID 进入清理，因此旧 PID/PGID 复用误杀风险未消除；未新增 leader 提前退出专项回归。`629–642` 有限清扫后也未要求剩余成员为零就报告 terminated。这里是源码确认的未满足要求，不宣称已实测发生 PID 复用误杀。 |
| P1-1 | OPEN | 原 7 种坏 Origin 均返回 403，规范 localhost:80 返回 200；独立调用真实中间件，`Origin: http://[localhost` 在 `_parse_origin_strict` 的 urlsplit 处抛出未捕获 ValueError，未产生拒绝响应。`http://[not-ip]` 也抛异常；此外空端口和空 fragment 分隔符仍被接受。应包住完整解析并严格拒绝畸形语法。不是 Bearer 绕过结论。 |
| P1-2 | CLOSED | provided/auth token 使用 UTF-8 bytes 的 hmac.compare_digest；真实 HTTP Latin-1 Bearer é 返回 401，后续 health 为 200。 |
| P1-3 | CLOSED | `439–465` 拒绝 cursor > total_bytes；`413–417` 仅隐式读取或 run_command 推进默认游标；未来游标及显式重放后默认读取测试通过。 |
| P1-4 | CLOSED | 公开 read/run_command 拒绝 max_bytes < 4；buffer 非 tip 切片保留进展，tip 才等待不完整尾字节；你好以 max_bytes=4 得到 next_cursor 3→6，首段 has_more=true。原 UTF-8 holdback 测试仍通过；底层 buffer 的 <4 行为不等于公开文本接口保真承诺。 |
| P1-5 | CLOSED | pyproject 限定 mcp v2 区间并声明 httpx2>=2.0.0；当前环境 21 项含双传输测试成功。关闭的是已确认的依赖声明不匹配；本次未另建 mcp 2.0.0 最低版本环境或证明全区间兼容。 |
| P1-6 | OPEN | 新增僵尸/命中活进程会 exit 1，亲自运行当前 suite 为 0；但 scanner 未建立本轮进程树归属，只筛 mcp_terminal/sleep 60/sleep 30 等关键字。独立在 baseline 后创建 `python -c 'import time; time.sleep(17)'`（PID 9952），执行脚本原扫描体，输出为空，确认任意 payload 子进程可漏报；探测进程随后回收。该反例验证筛选盲区，不将受控仍有父进程的 probe 误称为已发生的产品孤儿泄漏。 |

闭合数量为 **5/8**：P0 **1/2**，P1 **4/6**。21 项通过说明原正常路径和覆盖范围内回归未见失败，但不能抵消新增反例，不能宣布“全部 P0/P1 关闭且无回归”。本次没有改动生产代码。

### **Before → After 6-Dimension Scores Table**

| 维度 | Before | After | Delta | 证据与剩余扣分 |
|---|---:|---:|---:|---|
| 产品审美与交互判断 | 3.0 | 4.0 | +1.0 | 未来游标、默认 cursor 隔离、小读取和空命令语义均有实测修复；schema 数值边界、enum 及两套错误契约未改善，不给满分。 |
| 工程实现与调试 | 3.0 | 3.5 | +0.5 | 21 项真实回归、双传输、30 周期 fd 与 ECHO-off 成功，预写校验已修；新增 Origin 异常、PID 身份和漏报检查仍需修复，不能提升至稳定生产级。 |
| 技术设计与架构 | 3.0 | 3.5 | +0.5 | 终止从单 PGID 升为 SID/前台组扫描，显式 cursor 隔离合理；进程身份仍是历史整数，跨块 sanitizer、dirfd 和 HTTP 所有权仍延期。 |
| AI 辅助开发与效率 | 4.0 | 4.0 | 0.0 | 有针对性的小范围修复及永久回归，但没有新增可独立核验的人类判断证据，且“关闭全部”未被反例支持，不因增加测试数量自动加分。 |
| 时间规划、优先级与范围控制 | 4.0 | 4.0 | 0.0 | 修复聚焦原缺陷并披露 P2，无额外 UI 范围扩张；核心 P0 未全部达到原要求，文档仍有少量绝对措辞，不奖励未完成的闭环。 |
| 边界、安全、隐私与产品限制 | 2.0 | 3.0 | +1.0 | 原 Origin 前缀、非 ASCII token、参数副作用修复实质有效，Known Limitations 更诚实；畸形 Origin 未稳定拒绝、PID 复用风险及多租户/TOCTOU 边界仍限制评分。 |

**Overall Score (Before: 3.17/5.0 -> After: 3.67/5.0)**。After 为 (4 + 3.5 + 3.5 + 4 + 4 + 3) ÷ 6 = 3.6667，四舍五入到两位小数。

**Updated Verdict**：**有实质改善，但本次 bounded polish 未关闭全部 P0/P1，仍不通过完整交付验收。** 可作为已明确边界的可信单用户原型使用；不能据当前 verify.sh 的绿色输出承诺通用零孤儿或生产级终止安全。下一步应优先解决 P0-2 的身份/最终清理状态，再补 Origin 全解析异常拒绝及基于进程归属而非命令关键字的泄漏验收。以上属于本轮复验结论，不授权额外开发轮次。

## SOP Retro
- **Keep**：门禁 1 编码前批判性自查 + 全新独立对抗 Subagent + Delta Re-Verify 三段闭环，真实拦截了先写后校验副作用、交互前台任务孤儿、Origin 前缀/畸形括号解析异常与非 ASCII 500 等深层工程缺陷。
- **Fix**：单轮精修中仍遗漏 `urlsplit` 自身抛 `ValueError`（如 `http://[localhost`）、历史 PID 复用身份复核（starttime/pidfd）以及 `verify.sh` 基于进程归属而非关键字的孤儿扫描。
- **Next Rule**：所有外部头/URL 解析器（含 `urlsplit`）必须包裹异常转 4xx 并用模糊畸形语法用例测试；进程终止与泄漏验收脚本默认按 starttime/session 归属（或 subreaper）校验，不再依赖裸整数 PID 或命令名关键字。

## Round-2 Delta Re-Verification & Final Scores

本节为 2026-12-28 第二轮独立增量复核，仅追加，不修改前述历史判断。本轮聚焦 Round-1 剩余的 P0-2、P1-1、P1-6，并复跑全部验证以检查已关闭项目是否回退；未修改生产源码。

### 实际执行与独立边界证据

亲自执行 `bash /home/ubuntu/mcp-terminal-controller/verify.sh`，**退出码 0，22 passed in 28.73s**。官方 stdio MCP walkthrough 完成状态保持、REPL、确认输入、流式读取、Ctrl+C、终止与保留读取。末尾严格归属扫描报告 **0 leaked zombie / 0 live orphan**。完整原始输出位于 `/home/ubuntu/terminal_full_output/2026-12-28_06-59-16_634382_413.txt`。这是本轮进程归属范围内的观测，不是任意环境下零泄漏的绝对保证。

独立直接调用 `_parse_origin_strict`：`http://[localhost`、`http://[not-ip]`、`http://localhost:`、`http://localhost#`、`http://localhost?` 全部返回 `None`，无未捕获 `ValueError`；完整真实 HTTP 回归也对这五个头逐一验证 **403 / ORIGIN_FORBIDDEN**，合法 localhost:80 仍为 200。

独立提取并执行 `verify.sh` 原嵌入 Python 定义，在当前探针启用 `PR_SET_CHILD_SUBREAPER`，让短命父进程创建 `python -c 'import time; time.sleep(15)'`，且该子进程使用新的 SID。父进程退出并回收后，原 `find_leaked_processes` 在**空 tracked_pgids / tracked_sids**下仍捕获 PID **15741**（S 状态，PPID 已变为探针 supervisor 15738），证明按收养后的进程树归属捕获任意 payload，而非依赖名称或原 SID。最后 SIGKILL + waitpid 主动回收，确认 `/proc/15741` 不存在。该探针验证检测能力，不冒充产品实际泄漏；脚本发现 leaks 后返回 1 的控制流另经源码确认，未把整套测试故意污染后重跑。

### Final Defect Closure Table

| ID | Final Status | 本轮实际证据与关闭边界 |
|---|---|---|
| P0-1 | CLOSED | 完整 suite 的真实 MCP 非法 wait/settle/max_bytes 回归通过，四组参数拒绝且文件副作用为零；预写统一校验仍保留。 |
| P0-2 | CLOSED | `_read_proc_stat` 在 comm 的最后右括号后解析，索引 19 对应完整 stat 字段 22 starttime；spawn 捕获 leader_starttime，leader 不匹配不加入目标，逐 PID 发信号前再次核对身份，`_sid_retired` 阻止退休会话再次扫描。真实 force/non-force 前后台 HUP-ignore 回归和新增 leader 提前退出回归均通过；残留子进程消失、cleanup_complete=true、第二次 terminate 幂等，模拟旧 PID/starttime 不匹配的 decoy 未受信号。有限清扫后仍有活成员时返回 ok=false / TERMINATION_INCOMPLETE。关闭原已确认的常规 job-control 遗留和历史 PID 无条件信号问题；不宣称 PID 复用压力实测或 pidfd 级原子性。 |
| P1-1 | CLOSED | urlsplit 自身 ValueError 被捕获，裸 ?/# 和空端口被显式拒绝；独立五个反例均为 None，无解析异常；真实 HTTP suite 五例及原前缀攻击均 403，合法 Origin 200。 |
| P1-2 | CLOSED | UTF-8 bytes compare_digest 保留；真实 HTTP 非 ASCII Bearer 回归 401，后续 health 200，通过完整 suite。 |
| P1-3 | CLOSED | 未来 cursor 拒绝、显式读不推进共享默认 cursor 的真实 MCP 回归仍通过；AFTER_FUTURE_OK 可由隐式读取取得。 |
| P1-4 | CLOSED | 公开 max_bytes<4 拒绝；max_bytes=4 分别读出“你”“好”，cursor 3→6，首段 has_more=true；原 UTF-8 holdback 测试未回退。 |
| P1-5 | CLOSED | 既有 mcp v2 区间和 httpx2 开发依赖声明修复未回退；当前环境完整双传输及 22 项测试通过。本轮仍未另建最低 mcp 2.0.0 环境，不扩大为全版本区间兼容保证。 |
| P1-6 | CLOSED | verify.sh 使用 Linux subreaper、进程树闭包、PGID/SID/starttime 归属，不再用命令名关键词筛选；prctl 失败和发现任何 leak 均返回非零。独立跨 SID 任意 Python 子进程被收养后检出并主动回收；实际完整运行扫描零泄漏、退出 0。 |

**最终闭合：8/8（P0 2/2，P1 6/6），相对 Round-1 新关闭 3 项。** 22 项全通过，本轮覆盖范围内未发现回归。设计文档中孤立 D4 表格行已删除，范围项的 zero zombies/orphans 绝对措辞已移除，架构图仍为 8 tools；“7 P0 + resize stretch”是阶段范围而非工具数错误。

### Before → Round-1 → Final (Round-2) 6-Dimension Scores Table

| 维度 | Before | Round-1 | Final | Δ Final−Round-1 / Final−Before | 证据与保留扣分 |
|---|---:|---:|---:|---:|---|
| 产品审美与交互判断 | 3.0 | 4.0 | **4.0** | 0.0 / +1.0 | cursor、UTF-8、非法参数语义稳定，新增 cleanup_complete 与失败报告可解释；schema 数值边界、enum 和两套错误契约未补全。 |
| 工程实现与调试 | 3.0 | 3.5 | **4.5** | +1.0 / +1.5 | 22 项完整真实回归、官方 walkthrough、leader 早退专项及任意 payload 泄漏探针均通过，验收不再仅关键词猜测；未做最低依赖矩阵、长期负载或真实 PID 复用压力测试。 |
| 技术设计与架构 | 3.0 | 3.5 | **4.0** | +0.5 / +1.0 | starttime、SID retirement、最终清理状态形成有界闭环；仍基于 /proc 快照与非原子 kill/killpg，跨块 sanitizer、dirfd 和 HTTP 所有权延期，不给满分。 |
| AI 辅助开发与效率 | 4.0 | 4.0 | **4.0** | 0.0 / 0.0 | 修复局部且留下永久回归，独立反例能复验；未新增可独立核验的人类决策记录，不因测试增加自动提分。 |
| 时间规划、优先级与范围控制 | 4.0 | 4.0 | **4.5** | +0.5 / +0.5 | 仅处理最后三项并完成闭合，文档残留清理，无 UI 或多租户范围扩张；额外修复轮次本身仍是时间盒成本，不视为一次完成。 |
| 边界、安全、隐私与产品限制 | 2.0 | 3.0 | **4.0** | +1.0 / +2.0 | 畸形 Origin 稳定拒绝、旧身份 decoy 不受信号、残留清理失败显式报告，检测覆盖任意子进程；内核隔离、跨块输出可信性、路径竞态及多租户所有权不在本轮闭合承诺内。 |

**Final Overall Score：4.17 / 5.0**，计算为 `(4 + 4.5 + 4 + 4 + 4.5 + 4) / 6 = 4.1667`；Before **3.17** → Round-1 **3.67** → Final **4.17**，本轮增加 **0.50**。

**Final Verdict：通过已明确边界的可信单用户 POSIX/Linux MCP 终端交付验收；8/8 P0+P1 已关闭，本轮未发现覆盖范围内回归。** 这不是通用生产级安全隔离认证。P2 的跨 chunk ANSI/OSC/CR、HTTP 多租户/断连所有权、cwd TOCTOU、env override 与文本/敏感输出限制仍应保留；主动 setsid daemonization 的产品清理由 cgroup/PID namespace 承担。

额外保留工程风险：逐 PID starttime 核对与发送信号之间仍有极窄 TOCTOU，批量 killpg 不具备逐成员 pidfd 身份原子性；本轮测试是模拟身份不匹配，不是真实 PID/PGID 高压复用。当前修复足以关闭原常规生命周期和历史整数无条件信号缺陷，但不能将源码注释“eliminate PID reuse races”解读为严格内核级证明。此项作为后续强化方向并反映在架构/安全扣分中，不隐去、不夸大为已发生的误杀。

## Round-3 Independent Rubric Critic Review

本节为 2026-12-28 第三轮全新上下文独立审查，仅追加；前述 Initial、Round-1、Round-2 的历史结论不变。依据更新后的六维 rubric、当前生产代码、本人执行的验证脚本及真实客户端反例评分。审查未修改生产代码、测试或验证脚本，只增加审计证据及本节。不把“测试标题说已经统一”或开发者记录当作实际闭合证据。

### Live Verification & Independent Probe Evidence

**完整验证：退出码 0，23 passed in 30.91s。** 本人执行 `bash /home/ubuntu/mcp-terminal-controller/verify.sh`，亲自检查全部输出。官方 stdio walkthrough 实际完成 `cd/export` 持久状态、Python REPL 得到 42、确认输入得到 `ANSWER_RECEIVED=Y`、四段流式输出、Ctrl+C、资源读取和终止后保留读取。最后严格进程树 / PGID / SID / starttime 检查输出 `[OK] Zero leaked zombie or live orphan processes attributed to verification run.`。原始日志：`docs/audit_evidence/round3_verify.log`。这证明本次现有覆盖通过，不能证明所有生命周期路径都无泄漏；本轮没有重跑公网反向代理集成。

**真实独立 MCP 探针：** 使用官方 `ClientSession`，分别通过 stdio 和本地真实 Streamable HTTP 服务执行同一组 14 个边界调用，另有创建与终止；两个 transport 共 32 次调用。原始 `list_tools()` schemas 分别保存为 `round3_stdio_schemas.json` 和 `round3_http_schemas.json`，调用结果在 `round3_probes.json`，日志在 `round3_probe.log`，均位于 `docs/audit_evidence/`。复现：`.venv/bin/python docs/audit_evidence/round3_probe.py`。首次探针因审计脚本自定义 idle 上限 10 秒而未同步默认 600 秒导致 KeyError 中止；修正为默认 5 秒后从头重跑成功，引用的是完整第二次结果，不归责为产品崩溃。

| 独立输入 / 检查 | 精确观测与判断 |
|---|---|
| 8 个工具的原始 schema | 都有工具/参数描述；create/resize 的 cols 为 20..300、rows 为 5..120；read/run 的 wait 为 0..10000、max_bytes 为 4..65536，run 的 settle 为 0..10000；session_id、shell、command 的非空约束和 18 项 special_key enum 已暴露。nullable 字段约束位于 `anyOf` 的非 null 分支，不能因未在顶层出现就误判缺失。 |
| `cursor=-1`、`special_key=123`、`cols=True`、`wait_ms=None` | 双传输全部返回 `is_error=True`、`INVALID_ARGUMENT`、非空 message/hint，text JSON 与 structured_content 完全相等；服务继续可用。`cols=True` 被转为 1 后因下限 20 拒绝，不证明整数类型严格校验。 |
| `terminal_write` 只有 session_id，无 data/key | 双传输均为 `is_error=True / INVALID_ARGUMENT`，message 为 `Either 'data' or 'special_key' must be provided.`，有有效 hint。运行时正确拒绝；schema 却仅 required session_id，没有表达至少一个非 null payload 的条件。空字符串 data 是允许的 no-op，不能简单添加 minLength=1 破坏该语义。 |
| `wait_ms=True`、`wait_ms="0"` | 双传输均成功、`is_error=False`。Pydantic 宽松转换接受 bool/数字字符串，与原始 schema 的 integer 类型不完全一致，但未绕过数值上限。 |
| 附加 `unexpected=123` 的 read；附加 `unexpected=True` 的 run | 双传输均成功，参数被忽略。stdio 的 run 实际生成 `extra_marker`，`stdio_extra_marker_exists=true`。schema 均未设置 `additionalProperties:false`，所以这不是“当前 schema 已禁止仍被绕过”，也不是无授权执行；它是缺少明确未知字段策略，可能掩盖 Agent 参数拼写错误。 |
| 未知工具、SESSION_NOT_FOUND、WORKSPACE 边界现有回归 | 未知工具实测双传输为 `UNKNOWN_TOOL / is_error=True`，缺会话为 `SESSION_NOT_FOUND / is_error=True`，均有 hint、两份 JSON 一致；完整 suite 的 WORKSPACE_VIOLATION 也通过。SDK 验证错误已走同一包装路径，原有“SDK 纯文本错误 vs 业务成功通道错误”主要分裂确已消除。 |
| `terminal_create_session(command="   ")`、`cwd="\u0000"` | 双传输均为 `is_error=True / INVALID_ARGUMENT`，text 与 structured_content 一致，**两处均没有 hint 字段**，并非空字符串 hint。例如空白 command 的 payload 只有 ok、error_code、message。这直接推翻“每个领域错误都有完整四字段 envelope”。 |
| 自定义 SecurityConfig | `max_wait_ms=50, max_read_bytes=64, max_idle_timeout_sec=10, default_idle_timeout_sec=5` 下直接调用真实服务器：schema 仍宣传 wait 上限 10000；`terminal_read(wait_ms=100)` 被运行时拒绝为 INVALID_ARGUMENT，message 为 `wait_ms must be between 0 and 50.`，仍没有 hint。静态默认 schema 与自定义更严格限制不同步，安全限制实际生效，问题是发现性与契约精度。此项使用 `server.call_tool` 直接入口，不把它的 is_error 行为误当作 wire-handler 证据。 |
| HTTP 外层鉴权错误 | 无 Authorization 的真实 POST 返回 401，JSON 为 ok/error_code/message 三字段，无 hint。它发生于建立 MCP 会话前，不可能要求包含 MCP CallToolResult 的 content/structured_content；应区分 transport HTTP 错误与工具错误。已认证 HTTP 的工具错误与 stdio 在本轮输入上具有一致行为及同样的缺口。 |

**额外真实生命周期反例（不是 mock，不主动 setsid 脱离归属）：** 使用 SessionManager、合法 `closed_retention_sec=0.1`、watchdog interval=10，创建直接命令：

```sh
trap "" HUP; python3 -c "import time; time.sleep(10)" >/dev/null 2>&1 & echo CHILD=$!; exit 0
```

等 leader 自然退出约 0.3 秒后，session `term_9364acbe19d3` 状态为 exited、exit_code=0、cleanup_complete=null；leader PID/SID 为 **23590**，子进程 **23591** 仍为 **S**，PGID/SID 均为 23590。显式执行 `reap_expired_once()` 后会话列表为空；再执行 `close_all()`，子进程仍为 **S**。探针启用 subreaper 仅为自主回收；它改变 PPID 不改变子进程仍属原 SID 的事实。最后主动 SIGKILL + waitpid 回收，确认 `/proc/23591` 不存在。原始证据：`docs/audit_evidence/round3_retention_probe.json`。短保留期用于加速，与源码 TTL / closed-cap 分支的同一删除逻辑对应；未等待默认 300 秒，不把加速测试描述为默认配置长期负载实测。

### Defect Status & Any New Findings

**新增 P0：0。新增 P1：2。** 原有 2 P0 + 6 P1 的专项回归本轮继续通过，特别是预写校验、显式 terminate 的前后台 HUP-ignore、leader 早退后显式 terminate、身份不匹配 decoy、畸形 Origin、非 ASCII Bearer、游标、小 UTF-8 读取及基于归属的验收仍有效。不能因新反例抹去这些实际改进；也不能再用原 8/8 关闭等同于所有生命周期和契约路径已闭合。

| 优先级 / 编号 | 缺陷、根因与最小修复方向 |
|---|---|
| **P1 (High-Value Fix) — R3-1：统一错误契约仍缺必备 hint** | `errors.py:25–35` 只在 truthy hint 时输出该字段，多个 InvalidArgumentError 默认 hint=None；`pty_session.py:698–701` 手工生成 TERMINATION_INCOMPLETE 也没有 hint（后者为源码确认，未制造不可杀进程实测）。双传输空白 command/NUL cwd 已直接复现。建议在唯一序列化/错误结果工厂补非空兜底 hint，覆盖全部领域错误和手工失败 payload；测试要断言完整 text == structured_content 及四字段，不只抽查少数有 hint 的错误。HTTP 401/403 若文档也承诺四字段，应另补 transport 级 hint，但不强行套 MCP wrapper。 |
| **P1 (High-Value Fix) — R3-2：自然退出后，保留淘汰会遗忘活子进程** | `_watch_exit` 发现活 SID 成员时不设置 cleanup_complete，也不启动残留清理；`manager.py:64–99` 对非 active 会话仅当 closed buffer 处理，TTL 或 max_closed_sessions 淘汰直接 pop，不调用 terminate。该子进程不是主动 daemonize 的已声明 Non-Goal；会话删除后 close_all 无目标可清理，且 active quota 已释放。建议将进程归属清理与输出保留分开：自然退出后处理同 SID 成员，至少任何淘汰前先清理并检查 cleanup_complete；失败不得静默丢弃清理责任。新增自然退出 → TTL/cap 淘汰 → 服务关闭全过程真实回归。原显式 terminate 的 P0 修复未回退，但自动生命周期是另一个尚未闭合分支。 |
| **P2 (Defer) — R3-3：schema 仍非完全准确的运行时契约** | 未知参数默认忽略、整数允许 bool/数字字符串、write 的跨字段 payload 条件未表达；自定义上限与静态 schema 不同步，UTF-8 写入字节上限也未在描述中明确。默认主要数值界限/minLength/enum 已补齐，应给实质信用，但不能称“全部完整准确”。可采用明确 forbid/strict 策略、动态有效上限及条件 schema；若保持宽松转换，需清晰记录接受范围。未知字段目前并未被 schema 禁止，不虚报为安全绕过。 |
| **P2 (Defer) — R3-4：部分绝对措辞与并发声明仍需收窄** | `DESIGN_AND_DECISIONS.md:65` 仍称 `zero uncaught server crashes`，`pty_session.py:506` 仍称 `zero side effects on error`：预写参数验证不等于部分 PTY 写入失败后的事务回滚，不能推广到任意错误。manager 的 `Thread-safe/asyncio coordinator` docstring 没有跨线程锁/调度契约，实际应限定单 event loop。已移除原 `eliminate PID reuse races` 语句，新的 signaling 注释明确 narrow window 与 pidfd/cgroup 原子性边界，这是有效改善。`tcgetpgrp` 当前 tty 归属的内核陈述不等于后续 killpg 无竞态保证；建议注释限定为调用瞬间。ADR 的 `100% focus` 是范围措辞，sanitizer/test 的 `100%` 是进度输出示例，不将它们虚报为“100% secure”；测试表的零计数/历史审计引用也不是新的通用安全保证。 |
| **P2 (Defer) — 原架构边界保留** | 跨 chunk ANSI/OSC/CR 无状态清洗、HTTP 无多租户/transport 所有权绑定、cwd realpath 到 spawn 的 TOCTOU、显式 env override、文本接口与 sensitive 仅保护 audit 的限制仍存在；/proc 快照与 kill/killpg 之间也非 pidfd 原子操作。未新增抗竞态攻击或真实高压 PID 复用实测，不夸大为已发生安全逃逸。任意 shell 本来就有 OS 用户权限，不能因缺少容器重复作为新增漏洞。 |

**D4 的独立核验：** Section 5 现在按 Gate 1 → Gate 2 → 初审 → Round-1 → 限定 Round-2 → 验收后扣分整改排列，具体点到三个残留编号、实现机制、测试/示例文件及 3.17→3.67→4.17；这些编号和机制确与历史报告、当前源码、`examples/test_manus_integration.py`、connector 配置及新增 contract 回归对应。不再只是笼统“AI 提效”记述，可给予增分。但目录不是 Git 工作树（`git status` 返回 not a git repository），没有独立用户对话/授权记录或提交时间线，不能据文档证明“<=6 分钟”和真实授权原话，也不能将开发者自述认作独立的人类决策证据。

### 6-Dimension Score Progression Table (Before → Round-1 → Round-2 → Round-3)

| 维度 | Before | Round-1 | Round-2 | Round-3 | 具体信用与诚实剩余扣分 |
|---|---:|---:|---:|---:|---|
| **D1 产品交互 / Tool Schema 与错误契约** | 3.0 | 4.0 | 4.0 | **4.0** | 主要数值界限、minLength、完整 key enum 和真实双传输 is_error/text/structured 一致性确已提升；但必备 hint 反例、write 条件、类型宽松和配置 schema 差异阻止升到 4.5/5，不因已有测试名称给满分。 |
| **D2 工程实现与调试** | 3.0 | 3.5 | 4.5 | **4.0** | 23 项与真实 walkthrough 全过，原可靠性修复稳定，FD/过程归属已有回归；新增自然退出后淘汰遗忘活子进程是实际工程扣分，不能被绿色 suite 抵消。仍未做最低依赖矩阵或长期负载。 |
| **D3 技术设计与架构** | 3.0 | 3.5 | 4.0 | **4.0** | protocol/manager/PTY/security/buffer 分层紧凑，SID/starttime/retirement 与有界缓冲合理；进程责任与 retained output 的生命周期还未完全解耦，且非原子 signal、无状态 sanitizer、dirfd/HTTP 所有权均有边界。 |
| **D4 AI 辅助开发与人类判断** | 4.0 | 4.0 | 4.0 | **4.5** | 新 Section 5 具体、按轮次排列并可与历史审计和实现文件交叉核对，最新 targeted contract polish 与复用 SOP 的决策已记录；实际用户授权、精确耗时和完整四个 SOP 教训仍缺仓库内独立来源，不给 5。 |
| **D5 时间、优先级与范围控制** | 4.0 | 4.0 | 4.5 | **4.5** | 最新改动聚焦字段注解、统一 handler、对抗回归和文档，没有 UI/多租户或新服务扩张；正常路径无回归。多轮成本仍真实存在，精确时间盒不可独立确认；两项新 P1 应定点处理而非再扩范围。 |
| **D6 边界、安全、隐私与诚实文案** | 2.0 | 3.0 | 4.0 | **4.0** | Origin/token/旧 PID 身份保护的真实回归有效，注释明确 signal 竞态需要内核原子身份，文档主要 Non-Goals 诚实；仍有少量绝对文案、输入契约粗糙和未自动回收的同 SID 子进程，不提升为通用生产级安全认可。 |

### Overall Score & Final Verdict

**Round-3 Overall Score：4.17 / 5**，为 `(4.0 + 4.0 + 4.0 + 4.5 + 4.5 + 4.0) / 6 = 4.1667`。总体进展为 **3.17 → 3.67 → 4.17 → 4.17**。本轮 D4 加 0.5、D2 减 0.5；均分相同不表示缺陷状况相同，更不表示所有最新扣分都已关闭。

**最终结论：正常可信单用户 POSIX/Linux MCP 终端闭环可用，原 8 项修复保持有效；但第三轮“完整统一契约与生命周期稳定性”的无条件最终验收暂不通过，须先处理新增两项 P1。** 未发现新增 P0，也未发现认证绕过或实际路径逃逸；不以 P2 的容器、状态机、多租户等延期项要求无限扩张。最小下一步应是补全错误 hint、在自然退出/保留淘汰前保留并完成进程清理责任，然后复跑既有 suite 和这两个独立反例。当前不能无保留复述“所有 P0/P1 已闭合”或“任意错误零副作用/终止后无遗留”。

## Round-4 Final Delta Re-Verification & Sign-Off

本节为 2026-12-28 全新上下文的定点复核，只追加、不改历史判断。范围为 R3-1、R3-2 及相关回归；目录仍不是 Git 工作树，无法取得真实 Git diff，因此直接核查指定源码和新增测试，不虚称审阅了提交差异。

### Closure Table 与独立证据

| 项目 | 状态 | 本人实际观测与边界 |
|---|---|---|
| **R3-1 / P1：失败 hint 缺失** | **关闭（已核验路径）** | `TerminalError.to_dict()` 对 None、空白及非字符串 hint 使用 `DEFAULT_ERROR_HINT`；服务器唯一返回边界对 `ok=False` 重新构造一致的错误结果；`TERMINATION_INCOMPLETE` 也有专用 hint。本人重跑原 `round3_probe.py`，退出码 0：stdio/http 的 `domain_no_hint`、`nul_cwd` 均为 `is_error=True`、非空 hint、text JSON == structured_content。自定义 max_wait_ms=50 的 read_wait_100 直接入口得到 INVALID_ARGUMENT、非空 hint；额外真实 stdio 自定义配置调用也通过 is_error/hint/相等断言。额外自定义 HTTP 启动探针连接失败，**该配置的 HTTP wire 路径未完成独立验证**，不能冒充双传输实测。手工制造不可杀进程未做，TERMINATION_INCOMPLETE 依据源码而非实测。 |
| **R3-2 / P1：自然退出后淘汰遗忘活子进程** | **关闭** | `_evict_closed_session_if_clean()` 在 TTL/cap 删除前处理活 SID 成员；若仍存活或 cleanup_complete=False 则不删除；remove=True 同样保留未完成清理责任。新增真实 TTL/cap 回归通过。本人另外原样运行 `closed_retention_sec=0.1`、watchdog=10 与 Round-3 的 sleep(10) 命令：leader 自然 exited，子 PID **28053** 当时为 S，PGID/SID 均为 **28052**；等待 0.15 秒并执行 reap_expired_once() 后会话为空，`/proc/28053` 不存在，**未手工 kill**，检查发生在 close_all 前。证据：`docs/audit_evidence/round4_retention_probe.json`。 |
| **R3-4 / P2：措辞收窄** | **相关源码已改善，不等同全项关闭** | manager 限定单 event loop；预写注释限定参数校验，不声称任意写入错误可回滚；tcgetpgrp 限定调用瞬间。保留非原子 /proc→signal 边界，不宣称消除所有 PID 复用竞态；本轮不扩大为全面文档审计。 |

**完整验证由本人执行：** `bash verify.sh` 退出码 **0**，**24 passed in 31.54s**；真实官方 stdio walkthrough 完成持久状态、REPL=42、确认输入、流式读取、Ctrl+C 和保留读取。末尾输出 `[OK] Zero leaked zombie or live orphan processes attributed to verification run.`。这是本次归属检查零泄漏，不是任意负载的普遍保证。日志已保存为 `docs/audit_evidence/round4_verify.log`、`round4_probe.log`。T21 扩展断言包含 blank command/NUL cwd、非空 message/hint 及两份完整 JSON 相等；新增 TTL/cap 测试覆盖两条淘汰分支。未发现本次测试范围内的新回归。

原探针的 HTTP 401 仍只有三字段，属于 MCP 会话建立前 transport 边界，不计为此次工具 envelope 修复失败。R3-3 的静态 schema/自定义上限差异、未知字段策略及宽松类型转换仍延期；现有架构 Non-Goals 不因本轮两项关闭而消失。

### Updated 6-Dimension Score Progression Table

| 维度 | Before | R1 | R2 | R3 | Final R4 | 增分依据 / 剩余扣分 |
|---|---:|---:|---:|---:|---:|---|
| D1 产品交互 / Schema 与错误契约 | 3.0 | 4.0 | 4.0 | 4.0 | **4.5** | 两项真实缺 hint 反例已闭合；schema 精度仍未满分，自定义 HTTP 补核存在证据缺口。 |
| D2 工程实现与调试 | 3.0 | 3.5 | 4.5 | 4.0 | **4.5** | 24 项全过，独立原样自然退出→TTL 反例不再泄漏；未做长期负载/依赖矩阵。 |
| D3 技术设计与架构 | 3.0 | 3.5 | 4.0 | 4.0 | **4.0** | 清理责任不再因淘汰丢失，但仍沿用现有架构及原子性边界，不借定点修复过度增分。 |
| D4 AI 辅助开发与人类判断 | 4.0 | 4.0 | 4.0 | 4.5 | **4.5** | 维持 R3 已核信用；未新增独立授权/精确时间线证据。 |
| D5 时间、优先级与范围控制 | 4.0 | 4.0 | 4.5 | 4.5 | **4.5** | 改动聚焦两项 P1，无额外产品范围扩张。 |
| D6 边界、安全、隐私与诚实文案 | 2.0 | 3.0 | 4.0 | 4.0 | **4.5** | 自动淘汰清理闭合、相关源码绝对措辞收窄；保留 OS 权限、非原子信号及原 P2 边界。 |

### Overall Score & Final Sign-Off Verdict

**Final R4 Overall Score：4.42 / 5**（26.5 / 6，四舍五入）；总体进展 **3.17 → 3.67 → 4.17 → 4.17 → 4.42**。

**最终签署：两项新增 P1 的定点修复通过，可信单用户 POSIX/Linux 的既定交付范围可限定验收；本次完整 suite 与原样生命周期反例未发现回归。** 不签署“所有配置、所有传输、任意错误及长期运行均全面验证”的无条件承诺：自定义配置 HTTP wire 补核未完成，P2/Non-Goals 继续明确延期。该证据缺口是审计限制，不是已复现的产品缺陷。

## Round-5 High-ROI Re-Verification & Updated Scores

**Round-5 overall: 4.42 / 5.0. Sign-off is withheld for the new implicit-cursor replay regression (R5-1 / P1). No new P0 was found.** The architectural separation and strict wire validation are real improvements, but a green verification suite does not close the independently reproduced regression below.

### Scope and real Git-diff review

Reviewed the actual `git diff af76029..f0c9933` (`HEAD` at review time), not a reconstructed directory comparison: **9 files changed, 1,201 insertions, 342 deletions**. `af76029` is the committed Round-4 baseline. Initial working-tree status was clean; `git diff --check af76029..HEAD` also passed. Read the previous assessment from line 240 through its end, all six requested source modules, the regression additions, and changed design/debug documentation. Production code and tests were not modified by this review.

The main design change is substantive: `SessionProcessTracker` owns OS identity and cleanup, `RetainedSessionOutput` owns post-exit replay, and the manager coordinates three containers. Linux per-PID signaling now has real pidfd calls. The server replaces SDK argument metadata to bypass string coercion, forbids extra fields, and injects configuration-specific limits/defaults. `SecurityPolicy` also clamps default timeouts to tighter caps. These changes remain inside the requested product scope.

The new retained object snapshots a mutable read cursor, however. Its lifetime is separate from a still-running read operation on the old active object. This is a state-handoff defect, rather than a missing OS cleanup container. The schema implementation also depends on private SDK internals (`_tool_manager._tools` and function metadata); the declared dependency range remains `mcp>=2,<3`, with no compatibility matrix exercised.

### Verification and independent evidence

**Full verification personally executed:** `bash verify.sh` exited **0**; **26 passed in 33.49s**. The real official stdio walkthrough completed persistent shell state, Python REPL, confirmation input, streaming, Ctrl+C, termination, and retained reads. Its final attribution check reported **zero leaked zombie or live orphan processes**. Evidence: `docs/audit_evidence/round5_verify.log`.

Independently authored and executed `docs/audit_evidence/round5_probe.py` against real stdio and an authenticated, live custom-config Streamable HTTP server. The custom configuration used `max_wait_ms=1500`, `max_read_bytes=128`, `max_write_bytes=16`, `max_idle_timeout_sec=10`, and `max_lifetime_sec_cap=30`. Both transports completed **21 calls**, including **11 expected invalid-argument responses** each. Every captured text JSON equaled `structured_content`. Evidence: `round5_probe.json` and `round5_probe.log` in the same directory.

| Boundary | Independently observed result |
|---|---|
| Strict primitive types | Both transports rejected `wait_ms="10"`, `force="true"`, `cols=True`, `idle_timeout_sec=True`, `idle_timeout_sec="10"`, and `wait_ms=10.0` with `is_error=True`, `INVALID_ARGUMENT`, and a nonempty hint. |
| Unknown fields and missing write input | Unknown write fields, neither payload field, and explicit `data=null` were rejected before dispatch. All eight listed tool schemas advertised `additionalProperties: false`. |
| Special keys | Numeric `special_key=123` was rejected. `"ctrl-c"` succeeded and returned canonical `"CTRL_C"`. |
| Dynamic configuration | Captured live HTTP schemas reflected the custom read/wait/write/timeout limits and clamped read/run defaults. Default session creation succeeded with tighter configured timeout caps. The previously open custom-HTTP evidence gap is closed. |
| UTF-8 writes | Over-limit UTF-8 byte payloads were rejected on both transports even when their character count fitted `maxLength`. Exact-limit ASCII succeeded. With HTTP limit 16, six Chinese characters (18 bytes) failed while 16 ASCII bytes succeeded. |
| Aggregate write size | `data` at the limit plus newline plus `ENTER` wrote 18 bytes under the 16-byte custom limit (65,538 under the default 65,536 limit). This is the existing data-only limit behavior, unchanged from Round-4; it is not reported as a new regression. The quota description should specify whether it limits data or the entire encoded payload. |
| Natural exit / termination / ordinary spawn failure | Twelve natural-exit/remove cycles and twelve force-terminate/remove cycles ended with saved trackers' `_leader_pidfd=None`. Six missing-executable spawn failures also ended with no tracker pidfd. FD count remained **8 → 8**. This covers those tested failure paths, not every possible exception after `Popen`. |
| Actual pidfd signal | Independently instrumented the real `signal.pidfd_send_signal`, called the per-PID path without a preceding `killpg`, and observed one SIGTERM call, process exit `-15`, and closed leader pidfd. This proves more than the suite's `signal_method` label assertion. |
| Natural leader exit with surviving same-SID child | Leader **41254** exited; live child **41255** remained in that SID. Active membership disappeared, output was a `RetainedSessionOutput`, and cleanup remained in `_pending_cleanups`. `force=True, remove=True` killed/reaped the child, closed the leader pidfd, and removed all three container entries. No manual kill was needed for this lifecycle case. |
| Probe cleanup | The independent probe used a Linux subreaper, reaped adopted children, and finished with an empty `/proc/.../children` list. Temporary syscall-fallback test processes were explicitly killed and waited. |

The suite separately passed natural-exit TTL and retention-cap cleanup. Existing process-attribution evidence is therefore retained, but it is not used to excuse the cursor defect.

### Findings and severity

#### R5-1 — P1 (new regression): active-to-retained cursor snapshot replays already-consumed output

**Reproduction over both real transports:** create an interactive shell, consume its initial output, call `terminal_run_command` with `command="printf END; exit"`, `wait_ms=1000`, `settle_ms=500`, then call `terminal_read` without `cursor` after exit. Stdio run-command returned bytes **138 → 174**, but the next implicit read returned **138 → 174 again**, including `printf END; exit\nENDexit\n`. Custom HTTP run-command also returned **138 → 174**; its next implicit read restarted at **128**, repeating the command result along with the previously unread prompt tail.

**Causal path:** `PtySession._watch_exit()` invokes the manager archive callback (`pty_session.py:284–307`). `to_retained_output()` copies `_last_read_cursor` (`309–335`) before the suspended `read()` resumes and advances that cursor (`482–484`). `run_command()` likewise advances only the old active object through `_advance_default_cursor=True`. The retained snapshot keeps the earlier cursor, so subsequent implicit reads replay consumed bytes and status reports stale unread bytes.

**Baseline control:** ran the same independent manager-level shell-exit probe five times against HEAD and five times against source exported directly from `af76029`. HEAD replayed bytes **114 → 170 in 5/5 runs**. Round-4 returned an empty subsequent read at **170 → 170 in 5/5 runs**. Evidence: `round5_cursor_head.json`, `round5_cursor_baseline.json`; reproducer: `round5_cursor_compare.py`. This is a confirmed delta, not an inferred race or an inherited limitation. It breaks the established implicit incremental-read contract on a normal exit path. The fix needs a cursor state handoff/shared ownership mechanism and a permanent regression covering reads/run-command finishing after archive; changing only the advertised schema will not fix it.

#### R5-2 — P2 (new fallback gap): syscall availability is mistaken for runtime pidfd support

`HAS_PIDFD` checks Python attributes, while `_try_open_pidfd()` returns `None` for every `OSError`. On a runtime where the syscall returns `ENOSYS`, attach advertises `signal_method="proc_starttime_fallback"`. Nevertheless `_signal_pid_atomic()` enters the `HAS_PIDFD` branch and returns when open fails (`process_tracker.py:207–210`), never reaching the starttime/`os.kill` fallback.

Injected `ENOSYS` while using a real, separately spawned process: it remained alive after the per-PID SIGTERM call. It was then explicitly killed/waited by the probe. Ordinary tree termination still has its `killpg` sweep, so this test does **not** demonstrate a normal Linux process leak or justify P1 severity. It does show that the advertised fallback is incomplete on older kernels or restricted runtimes. Distinguish unsupported-syscall errors from exited/inaccessible targets and test the runtime-unavailable path.

#### R5-3 — P2 (new schema precision gap): required payload key can still be null

The new `terminal_write` top-level `anyOf` requires key presence only, while the property schema permits null. Thus `{session_id: ..., data: null}` satisfies the advertised presence condition but fails the model's non-null payload validator. Both transports correctly returned `INVALID_ARGUMENT`; there was no write side effect. Tighten the conditional schema if the claim is schema/runtime agreement, rather than just an approximate client aid. Likewise `maxLength` is a character bound, not a UTF-8-byte validator; runtime byte checking remains necessary and was verified.

**Residual boundaries and claims:** per-PID pidfd sends are real, but `signal_tree()` still calls `os.killpg()` before those sends (`process_tracker.py:239–246`). That inherited group-discovery-to-signal race is not removed by adding pidfds, so whole-tree atomicity is not signed off. Retained-output eviction also still waits for successful cleanup (`manager.py:121–127`); buffers are representationally separated, but cannot yet be independently purged while cleanup remains incomplete. The new tracker docstring's stronger claim that output memory is not retained solely for teardown exceeds that behavior. T24's description claims zero pidfd leak, but its body directly checks neither FD counts nor closed descriptors; this review supplies separate positive evidence above. Existing isolation, stateful-sanitizer, HTTP-ownership, and path-TOCTOU Non-Goals remain unchanged.

### Updated 6-Dimension Score Progression Table

| Dimension | Before | R1 | R2 | R3 | R4 | R5 | Round-5 justification |
|---|---:|---:|---:|---:|---:|---:|---|
| D1 Product interaction / tool schema and errors | 3.0 | 4.0 | 4.0 | 4.0 | 4.5 | **4.5** | Strict types, unknown-field rejection, dynamic defaults/bounds, and custom HTTP wire behavior are verified. Null-payload schema mismatch and the implicit-read contract regression prevent an exceptional score. |
| D2 Engineering implementation and debugging | 3.0 | 3.5 | 4.5 | 4.0 | 4.5 | **4.0** | Full suite and independent FD/process cleanup pass, but a normal exit path regresses cursor continuity in both transports. Baseline-controlled reproduction outweighs green tests. |
| D3 Technical design and architecture | 3.0 | 3.5 | 4.0 | 4.0 | 4.0 | **4.5** | Real process/output/manager separation and actual kernel pidfd signaling earn +0.5. Cursor ownership is not safely transferred; group signaling remains non-atomic and runtime fallback is incomplete. |
| D4 AI-assisted development and human judgment | 4.0 | 4.0 | 4.0 | 4.5 | 4.5 | **4.5** | A real reviewable baseline/upgrade history and focused rationale improve traceability. Earlier user decisions and exact timebox history still lack new independent provenance; no automatic score uplift. |
| D5 Time planning, prioritization and scope control | 4.0 | 4.0 | 4.5 | 4.5 | 4.5 | **4.5** | The diff targets the authorized two areas and avoids new product surfaces. Finish by repairing the state-handoff regression, not by widening into deferred infrastructure. |
| D6 Boundaries, security, privacy and honest claims | 2.0 | 3.0 | 4.0 | 4.0 | 4.5 | **4.5** | Strict invalid-input envelopes, byte-limit rejection, descriptor closure, and cleanup attribution hold. Keep runtime-fallback, group atomicity, and buffer-independence claims bounded. No new authentication bypass or path escape was found. |

### Final Round-5 Overall Score and Sign-Off Verdict

**Final Round-5 Overall Score: 4.42 / 5.0**, calculated as `(4.5 + 4.0 + 4.5 + 4.5 + 4.5 + 4.5) / 6 = 4.4167`, rounded to two decimals. Progression: **3.17 → 3.67 → 4.17 → 4.17 → 4.42 → 4.42**. The unchanged average reflects D3's improvement offset by the D2 regression; it is not a clean acceptance.

**Verdict: Round-5 unconditional sign-off withheld. One new P1, two new P2 findings, and no new P0.** The trusted single-user Linux core remains operational, the requested structural improvements are present, and the verifier has zero attributed leaks. Before signing off the upgrade as regression-free, fix R5-1 and rerun the full verifier plus the baseline-controlled and dual-transport cursor probes. R5-2/R5-3 and the explicitly inherited boundaries can remain documented P2 work within the existing scope.

## Round-5.1 Final Delta Re-Verification & Sign-Off

Independent focused review on 2026-12-28 of commit `4df0354` (`HEAD=4df0354b0b7f092aedfa1e600c1779d1c1f60b83`). Read Round-5 lines 289–360 and personally inspected `git diff f0c9933..4df0354 -- src/ tests/`: five files, 177 insertions and 43 deletions. The initial working tree was clean. No production source, tests, or verification scripts were modified. This section is append-only; historical Round-5 evidence was preserved, with new results stored separately as `docs/audit_evidence/round5_1_*`.

### Closure table and directly observed verification

Personally ran all three requested commands and inspected stdout and captured JSON, rather than treating exit status alone as proof. `bash /home/ubuntu/mcp-terminal-controller/verify.sh` exited **0**, with **27 passed in 36.01s**, the real official stdio walkthrough completed, and the attribution scanner reported **zero leaked zombie or live orphan processes**. Evidence: `docs/audit_evidence/round5_1_verify.log`.

| Finding | Final status | Directly observed evidence and closure boundary |
|---|---|---|
| **R5-1 / P1 — active-to-retained cursor replay** | **CLOSED** | Source now shares a monotonic `ReadCursorState` between active and retained objects, rather than copying the cursor before an in-flight read finishes. `.venv/bin/python docs/audit_evidence/round5_cursor_compare.py` exited 0: **0/5 duplicate replay**; every run returned bytes 114→170, followed by empty implicit output at 170→170 and status `unread_bytes=0`. The real stdio and custom-config authenticated Streamable HTTP probe both returned `CURSOR_DUPLICATE False`: run-command 138→174, then empty retained read 174→174. The permanent regression covers five manager runs and official stdio. Evidence: `round5_1_cursor_compare.json`, `round5_1_probe.json` and `round5_1_probe.log`. |
| **R5-2 / P2 — runtime pidfd ENOSYS fallback gap** | **CLOSED** | `_try_open_pidfd_status` distinguishes unsupported syscalls from other open failures, and the per-PID path reaches verified-starttime `os.kill` on unsupported errors. The probe injected `os.pidfd_open` ENOSYS against a real separate process: `advertised_method="proc_starttime_fallback"`, **`alive_after_per_pid_signal=false`**. The new suite regression independently requires exit `-SIGTERM`. Actual supported pidfd signaling still produced one real SIGTERM send and exit -15; FD cycles remained **8→8**, and the probe ended with no direct children. ENOSYS is a shared OS-layer probe, not a transport-specific RPC test; both transport exercises also passed. EOPNOTSUPP/send-syscall fallback branches were inspected, not independently fault-injected. |
| **R5-3 / P2 — terminal_write anyOf permits null payload** | **CLOSED** | Both live `list_tools()` schemas now place `properties: {data: {type: string}}` / the corresponding `special_key` constraint inside their required-key `anyOf` branches. Independently validated both captured schemas with `Draft202012Validator`: missing payload, data-only null, key-only null and both null fail; empty-string data remains valid. Both transports returned `is_error=True / INVALID_ARGUMENT` with nonempty hints for explicit `data:null` and missing payload. Each transport completed **21 calls / 11 expected errors**, with text JSON equal to structured content throughout. Custom HTTP schemas retained wait=1500, read=128 and data maxLength=16. |

The independent dual-transport probe exited **0** on both executions; the second complete run supplies the preserved R5.1 JSON/log. Its same-SID surviving-child case again retained cleanup responsibility, then removed the child and all three manager entries with no manual kill. The tightened FD regression directly checks descriptor counts and closed leader pidfd. No new P0/P1 was observed in this focused delta. Source/test `git diff --check` passed; the whole-commit check only flagged pre-existing trailing whitespace on the new historical `round5_probe.log` line `REMAINING_CHILDREN `, a nonblocking evidence-formatting nit left unchanged.

### Updated 6-dimension progression

| Dimension | Before | R1 | R2 | R3 | R4 | R5 | Final R5.1 | Objective rationale / retained deduction |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| D1 Product interaction / tool schema and errors | 3.0 | 4.0 | 4.0 | 4.0 | 4.5 | 4.5 | **4.5** | Normal implicit-read continuity and non-null payload schema agreement are restored on both wires; strict inputs and dynamic limits remain verified. SDK-private schema integration, character-versus-byte limits and aggregate-write quota clarity still prevent 5.0. |
| D2 Engineering implementation and debugging | 3.0 | 3.5 | 4.5 | 4.0 | 4.5 | 4.0 | **4.5** | Restore the 0.5 temporarily docked for the independently reproduced normal-exit regression: original five-run and both wire reproductions now pass, alongside 27 tests, real walkthrough, zero attributed leaks and FD checks. No dependency matrix, long-duration load or true PID-reuse stress was run. |
| D3 Technical design and architecture | 3.0 | 3.5 | 4.0 | 4.0 | 4.0 | 4.5 | **4.5** | Preserve R5's genuine tracker/output separation credit; shared monotonic cursor ownership closes its handoff defect and runtime fallback is repaired. Whole-tree killpg remains non-atomic, and retained-buffer eviction still depends on successful cleanup. |
| D4 AI-assisted development and human judgment | 4.0 | 4.0 | 4.0 | 4.5 | 4.5 | 4.5 | **4.5** | Reviewable baseline, targeted fixes, permanent regressions and independently rerunnable evidence retain earned credit. No new independent provenance for earlier human decisions or exact timebox was supplied. |
| D5 Time planning, prioritization and scope control | 4.0 | 4.0 | 4.5 | 4.5 | 4.5 | 4.5 | **4.5** | Delta closes precisely the three Round-5 findings without adding product surfaces. Multiple review/fix rounds remain real cost; no unverified schedule-efficiency uplift. |
| D6 Boundaries, security, privacy and honest claims | 2.0 | 3.0 | 4.0 | 4.0 | 4.5 | 4.5 | **4.5** | ENOSYS fallback, strict null rejection and attributed cleanup were observed; tracker documentation now acknowledges group-signal atomicity and runtime fallback limits. Existing isolation, ownership and output-trust Non-Goals remain. |

### Final overall score and sign-off verdict

**Final Overall Score: 4.50 / 5.0**, calculated as `(4.5 + 4.5 + 4.5 + 4.5 + 4.5 + 4.5) / 6 = 4.50`. Progression: **3.17 → 3.67 → 4.17 → 4.17 → 4.42 → 4.42 → 4.50**. Only D2 rises this round (+0.5); closing these regressions preserves, rather than inflates, the other five scores.

**Sign-Off Verdict: PASS for commit `4df0354` within the established trusted single-user Linux/POSIX MCP terminal scope. All three Round-5 findings are closed; the R5-1 acceptance hold is lifted, and no regression was observed in the executed coverage.** This is scoped delivery acceptance, not a universal production-security or whole-tree atomicity guarantee.

Explicitly deferred Non-Goals remain: cgroup/PID-namespace isolation and cleanup of actively `setsid()`-detached daemons; non-atomic group signaling and starttime-to-kill fallback races; cross-chunk ANSI/OSC/CR state and untrusted output; HTTP multi-tenant/disconnect ownership; cwd TOCTOU without dirfd pinning; caller-authorized env overrides; lossless binary output and complete sensitive-output redaction. Buffers cannot yet be independently purged while cleanup is incomplete. SDK-private API compatibility across the declared dependency range, long-running stress, and aggregate data-plus-control write quota wording also remain outside this sign-off. These limits are not reclassified as fixed by the three focused closures.
