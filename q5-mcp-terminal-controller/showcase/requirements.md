# Product Requirements — MCP Terminal Controller Permanent Website

## Core Goal
将已通过独立终验并冻结交付（`4.42 / 5.0`、24/24 全绿、0 P0 / 0 P1）的 **MCP Terminal Controller (`mcp-terminal-controller`)** 构建为一座结构清晰、交互扎实、可永久发布访问的工程展示与面试复盘网站。

## Confirmed Functional Requirements
1. **项目总览与核心指标首屏 (`/`)**：
   - 首屏 5 秒清晰传达定位（持久 POSIX PTY MCP Server，非单次 `subprocess` 封装）与实测指标：`4.42 / 5.0` 终验得分、`24/24` 回归全绿、`0 P0 / 0 P1`、`8 Tools + 1 Resource`、双传输（`stdio` + 鉴权 `Streamable HTTP`）。
2. **分层架构与会话生命周期图解 (`/`)**：
   - 交互式呈现三层架构（MCP 协议与鉴权层 → SessionManager 与看门狗 → POSIX PTY 与有界 Ring Buffer）及会话状态机（`starting → running → exited/terminated/timed_out → retained → purged`），点击各层或状态节点可查看关键模块文件、核心不变量与清理机制。
3. **交互式 PTY 与单调游标模拟器 (`/`)**：
   - 在浏览器内可交互演示：① 持久化 `cd` / `export` 状态保持；② `wait_ms + settle_ms` 静默收敛；③ 400 KiB 爆量输出触发 Ring Buffer 溢出（直观呈现 `truncated=true`、`dropped_bytes` 与 `next_cursor` 自动跃迁）；④ 控制键发送（`CTRL_C` / `CTRL_D` / `ENTER`）与 `ANSI/CR` 进度条清洗切换。
4. **8 工具 JSON Schema 与统一错误契约浏览器 (`/tools`)**：
   - 完整呈现全部 8 个 MCP Tool 的真实 JSON Schema、参数上下界表、`18` 项 `special_key` 枚举、典型成功响应，以及交互式错误契约测试台——可切换测试非法参数类型、越界数值、空白 `command`、NUL `cwd`、越权路径、未知工具，直观验证全部统一输出 `is_error=true` + `{ok: false, error_code, message, hint}` 四字段信封。
5. **四轮独立审计提分可视化 (`/audit`)**：
   - 使用 Recharts 展示 `3.17 → 3.67 → 4.17 → 4.17 → 4.42` 的总分演进趋势图与六维雷达/柱状对比图，完整呈现 10/10 项 P0+P1 缺陷从发现到关闭的实测证据表。
6. **24 项可复现测试矩阵与排错实录 (`/audit`)**：
   - 支持按分类（All / Unit / E2E / Security / Adversarial / Lifecycle）及关键字筛选 `T1–T22` 测试矩阵，展示 `PR_SET_CHILD_SUBREAPER` + PGID/SID/`starttime` 零关键字泄漏核验原理与 7 条真实排错日志。
7. **诚实安全边界与 Non-Goals 对照区 (`/`)**：
   - 清晰对照已实现的应用层边界与刻意延期的 P2 / Non-Goals（为什么放弃正则黑名单、可信单用户定位、生产容器/cgroup/`pidfd` 演进路线）。
8. **客户端一键接入配置与面试复盘口述稿 (`/interview`)**：
   - 提供 Manus Custom MCP、Claude Desktop、Cursor 的一键复制 JSON 配置与启动命令，以及按 2–3 分钟口述节奏分段组织的面试复盘口述稿（支持一键复制整篇或按段阅读）。

## Non-Functional & Platform Constraints
- 纯静态前端（不启用服务端与数据库），所有路由注册在 `client/public/manus-routes.json` 且保留 `/404` 真实未找到处理。
- 桌面端与移动端（375px）均保持清晰排版，无水平溢出、无未捕获控制台错误。
- 所有数据严格忠实于 `/home/ubuntu/mcp-terminal-controller` 仓库真实实测结果，禁用绝对化夸大措辞。
