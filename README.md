# Manus Project — Engineering Sprint Monorepo

本仓库汇总了基于统一三阶段工程交付规范（`interview-delivery-sop v1.2.1`）并行研发、并通过独立新鲜上下文六维审查（Gate 3 Adversarial Audit）的多个端到端工程项目，以及配套的方法论与演进记录。

> 本仓库已完整收录 **Q1–Q7 全部七款端到端工程项目、Q8 全景产品宣传视频（1080p 60fps）及 SOP 方法论演进体系**。

---

## 仓库目录总览

| 目录 | 项目名称 | 类型与核心技术栈 | 独立审查得分 | 自动化验证与探针 | 一键验证入口 |
| :--- | :--- | :--- | :---: | :--- | :--- |
| [`q1-voxtype/`](./q1-voxtype/) | **VoxType** | 桌面端语音输入工具（Python `v0.3.0-frozen` / `/dev/shm` `0600` 音频与 ASR 隔离 / AT-SPI2 密码框防护 / 多 MIME 剪贴板无损恢复 / Mac 麦克风适配） | **4.00 / 5.0** | 87/87 全量校验通过（含单元测试、桌面 E2E、59 项边界与安全探针） | `cd q1-voxtype && ./verify.sh` |
| [`q2-neon-puck/`](./q2-neon-puck/) | **NEON PUCK** | 实时双人 Web 联机桌面冰球（TypeScript / Vite / Canvas / WebSocket 服务端权威物理与房间状态机） | **4.00 / 5.0** | 2× 连续 7 阶段 `verify.sh`、9 E2E、S1–S6 压力测试（16 房间 `P95=17.67ms`）、14 项边界探针 | `cd q2-neon-puck && ./verify.sh` |
| [`q3-loom-harness/`](./q3-loom-harness/) | **LoomHarness** | 插件化本地 Agent Harness（Python / SQLite 原子审批检查点 / `sys.addaudithook` 路径沙箱 / 实时 Web 控制台） | **4.00 / 5.0** | 12+ pytest、39 项对抗与边界探针、UI E2E 验证、零文件描述符与僵尸进程泄漏 | `cd q3-loom-harness && ./verify.sh` |
| [`q4-chrome-sidepanel-agent/`](./q4-chrome-sidepanel-agent/) | **Chrome Side Panel Agent** | Manifest V3 浏览器侧边栏 Agent 插件（TypeScript / Vite / MV3 Service Worker 状态检查点 / 0ms DOM TOCTOU 复核 / 递归脱敏） | **4.00 / 5.0** | 12 单元测试、6 项 MV3 端到端测试、26 项安全与边界探针 | `cd q4-chrome-sidepanel-agent && ./verify.sh` |
| [`q5-mcp-terminal-controller/`](./q5-mcp-terminal-controller/) | **MCP Terminal Controller** | 持久化 POSIX PTY 终端控制 MCP Server（Python / Streamable HTTP & Stdio 双传输 / `pidfd` 与进程组清理 / 认证与 Host 校验） | **4.50 / 5.0** | 27 项安全与会话管理测试、Stdio/HTTP 双线协议探针、进程树零残留验证 | `cd q5-mcp-terminal-controller && ./verify.sh` |
| [`q6-cipherpeer/`](./q6-cipherpeer/) | **CipherPeer** | 端到端加密 P2P 聊天室（WebRTC DataChannel / ECDH P-256 + AES-GCM / 盲中继零明文 / 纯 `'self'` 生产 CSP） | **4.17 / 5.0** | 15 单元测试、7 项端到端测试、18 项密码学与反重放探针、实时中继抓包零明文验证 | `cd q6-cipherpeer && ./verify.sh` |
| [`q7-shipgate-mcp/`](./q7-shipgate-mcp/) | **ShipGate MCP** | MCP 与 Agent 工具红蓝对抗发布门禁（Python / FastAPI / 双版本真实 MCP 靶场 / 原子并发租约 / 覆盖率门禁 `PARTIAL_PASS` / `gpt-6-luna` 双透镜评审） | **4.00 / 5.0**（+ Tier A 升级） | T1–T8 全量 `verify.sh`、19 项独立对抗探针、5 项 Tier A 真线回归、1440px/390px Playwright 视觉 E2E（零泄漏） | `cd q7-shipgate-mcp && ./verify.sh` |
| [`q8-promo-video/`](./q8-promo-video/) | **7 作品全景宣传视频** | 1080p 60fps 产品发布总片（Chromium 确定性逐帧合成 + 中文工作室口播 + 116 BPM BGM + `ffprobe`/10 帧接触表质检） | — | `113.98s` / `6,839` 帧 / `48.56 MB` 成片已挂载至 [Release `v1.0.0`](https://github.com/Kr-Yan/manus_project/releases/download/v1.0.0/Q8_7Products_Promo_1080p60.mp4) | 查阅 [`q8-promo-video/README.md`](./q8-promo-video/README.md) |
| [`sop/`](./sop/) | **Delivery SOP & Meta-Log** | 三阶段门禁交付规范（`interview-delivery-sop v1.2.1`）、6 条左移工程不变量（I1–I6）、演进日志与跨项目排障手册 | — | `SOP_EVOLUTION.md`、`SKILL.md`、`rubric.md`、`doc-templates.md`、`Q8_PROMO_SCRIPT.md` | 查阅 [`sop/SOP_EVOLUTION.md`](./sop/SOP_EVOLUTION.md) |

---

## 核心工程方法论亮点

所有子项目均严格遵循 [`sop/interview-delivery-sop/SKILL.md`](./sop/interview-delivery-sop/SKILL.md) 定义的三阶段交付闭环：

1. **Gate 1（设计门禁 + 双专家视角预审）**：在编写代码前由独立 Critic 从**系统与安全基元（D2/D3/D6）**与**产品交互体验（D1）**两个视角完成架构与边界审查，落实 6 条左移工程不变量（I1–I6）。
2. **Gate 2（真实运行与 30 秒 UX 四项核查）**：禁止纯 Mock 交付；所有界面、协议与端到端链路均在真实浏览器 / 真实进程环境下完成多视口（含 320px–390px 窄屏与键盘可达性）核查并留存截图证据。
3. **Gate 3（新鲜上下文独立审查 + 可执行对抗探针红转绿）**：由隔离上下文的独立审查子代理编写可执行对抗探针，按六维评分量表（[`sop/interview-delivery-sop/rubric.md`](./sop/interview-delivery-sop/rubric.md)）打分；所有红灯探针合并进项目 `verify.sh` 完成红转绿回归并做 Delta 复核。

每个子项目的 `docs/` 目录下均完整保留了设计决策文档（`DESIGN_AND_DECISIONS.md`）、测试排障记录（`TEST_AND_DEBUG.md`）、独立审查报告（`ASSESSMENT_REPORT.md`）以及实测截图/探针证据。

---

## 快速开始

仓库仅包含纯净源码、锁文件、文档与验证证据，不包含 `node_modules/`、`.venv/`、数据库文件或任何密钥配置。进入任意子目录安装依赖并运行对应验证脚本即可复现：

```bash
# 示例：验证 Q5 MCP Terminal Controller (Python)
cd q5-mcp-terminal-controller
./verify.sh

# 示例：验证 Q2 NEON PUCK (Node / pnpm)
cd q2-neon-puck
pnpm install && ./verify.sh
```

详细启动步骤与依赖要求请参阅各子项目内的 `README.md` 与 `docs/TEST_AND_DEBUG.md`。
