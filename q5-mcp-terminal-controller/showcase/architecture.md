# Architecture & Visual Design — MCP Terminal Controller Web Showcase (`mcpterm`)

## 1. Visual Design Exploration & Selected Style

候选视觉方向（低概率长尾探索）：
1. **精密示波器工程档案风（Precision Oscilloscope Technical Dossier）**（`p = 0.06`）——深石墨底色配单色琥珀磷光主色与 1px 瑞士制图网格线，突出系统底层 PTY 与终端游标的精密机械感。
2. **纸质工业蓝图手册风（Archival Engineering Spec Sheet）**（`p = 0.05`）——浅暖米纸底色配普鲁士蓝细线与打字机标注，致敬 RFC 与 UNIX 手册页。
3. **冷峻硬件面板风（Brutalist Telemetry Console）**（`p = 0.04`）——高对比黑白分栏与机械拨动开关式交互，强调状态机与故障边界。

选定方案：**精密示波器工程档案风（Precision Oscilloscope Technical Dossier）**

- **Design Movement**：瑞士国际主义技术排版（Swiss Technical Typography）× 经典 UNIX 终端硬件示波器美学。
- **Core Principles**：
  1. **克制与精确**：杜绝花哨霓虹渐变与营销废话，所有数字使用等宽对齐（`tabular-nums`），所有数据来自真实仓库实测结果。
  2. **非对称编辑室结构**：桌面端采用左侧固定窄导航栏（章节/视图索引 + 状态灯）与右侧宽主画布的非对称布局，避免千篇一律的居中三列营销卡片。
  3. **交互即验证**：用户不仅“读文档”，而是能亲手拨动游标、触发 Ring Buffer 截断、点击校验合法/非法 MCP 入参以看到统一的四字段错误信封。
  4. **诚实边界可视化**：将“已做到”与“刻意不做的 Non-Goals”并排对照，让架构取舍一目了然。
- **Color Philosophy**：深暖石墨黑画布 `#0B0E11` 与分层表面 `#11161C` / `#161D24` 降低长文阅读与代码块眩光；高对比纸白文字 `#EDF1F5` 与柔和冷灰辅助字 `#8B98A5` 保证极佳可读性；以**琥珀磷光 `#F59E0B`**作为唯一主品牌色，象征经典终端光标与工程警示；语义色严格限定于验证通过（翡翠绿 `#34D399`）与结构化拒绝（珊瑚红 `#F87171`）。
- **Layout Paradigm**：左侧固定 220px 技术目录轨（移动端自动收拢为顶部轻量导航栏）+ 右侧 1120px 上限非对称分栏画布；首屏采用左文右实时协议遥测卡（60/40 分割），各模块间用 1px 低透明制图分割线与编号标签（`01 //`, `02 //`）建立韵律。
- **Signature Elements**：
  1. **终端光标编号标头**：每个核心模块左上角带等宽编号与微弱琥珀竖标（如 `01 // ARCHITECTURE`）。
  2. **单调字节游标可视化条**：用分段内存槽实时展示 Ring Buffer 容量、被挤出的 `dropped_bytes` 区间与当前 `cursor` 读写指针。
  3. **1px 精密制图边框与微光状态点**：所有卡片使用克制的 `border-white/10` 细线而非厚重阴影。
- **Interaction Philosophy**：每一次点击都有即时的状态反馈与可复制的真实协议载荷——选工具立刻渲染真实 JSON Schema、点测试入参立刻返回统一四字段信封、点状态阶段高亮整个会话生命周期路径。
- **Animation**：克制且功能化，过渡时长控制在 `150–240ms`（`cubic-bezier(0.2, 0.8, 0.2, 1)`），仅用于面板切换、游标推进与图表入场，避免任何循环闪烁或分散注意力的装饰动效。
- **Typography System**：英文标题与关键指标使用 `Space Grotesk`，中文与正文使用 `IBM Plex Sans` + `Noto Sans SC`，代码、JSON Schema、PID、字节游标与终端输出统一使用 `JetBrains Mono` 并开启 `tabular-nums`。
- **Brand Essence**：面向工程师与技术面试官的持久 POSIX PTY MCP Server 技术档案与交互验证台——**克制、透明、可实证**。
- **Brand Voice**：直接、诚实、带工程实测数据，不用空洞营销词。例句 1：`不把单次 shell 包装成工具，而是给 AI Agent 一套可控的持久 POSIX PTY 终端引擎。` 例句 2：`4.42 / 5.0 终验通过，24/24 全绿，0 P0 / 0 P1——同时把容器隔离与跨块状态机明确留在 Non-Goals。`
- **Wordmark & Logo**：等宽终端提示符徽标 `>_` 嵌入圆角深石墨方框，下划线光标采用品牌琥珀色 `#F59E0B`，搭配 `MCP//TERM` 紧凑字标。
- **Signature Brand Color**：示波器琥珀磷光 **`#F59E0B`**（高亮悬停 `#FBBF24`）。

## 2. System & Frontend Architecture

- **Serving Mode**：纯静态前端网站（`features.server: false`, `features.database: false`），开发态 `pnpm dev:static`（Vite 监听 3000 端口），发布态 `pnpm build:static` 输出至 `dist/public`。
- **Routing Structure**（同步声明于 `client/public/manus-routes.json`）：
  - `/` — **总览与交互演示台（Overview & PTY Playground）**：核心指标首屏、交互式分层架构与状态生命周期图、可交互 PTY + 单调字节游标 Ring Buffer 模拟器、诚实安全边界与 Non-Goals 对照、四轮审计提分概览。
  - `/tools` — **8 工具 JSON Schema 与统一错误契约浏览器**：完整真实的 8 个 MCP Tool 原始 JSON Schema、参数上下界表、18 项 `special_key` 枚举与可点击试跑的统一四字段错误信封沙盒（正常 / Pydantic 校验失败 / 业务拒绝 / 未知工具）。
  - `/audit` — **四轮独立审计提分与 24 项测试矩阵**：Recharts 趋势折线图与六维对比图（`3.17 → 3.67 → 4.17 → 4.17 → 4.42`）、10/10 P0+P1 缺陷核销证据表、可按分类筛选的 `T1–T22` 24 项回归测试矩阵与 `PR_SET_CHILD_SUBREAPER` 零关键字防泄漏说明、7 条真实排错实录。
  - `/interview` — **客户端接入配置与面试复盘口述稿**：Manus Custom MCP / Claude Desktop / Cursor 一键复制配置与启动命令、高并发瓶颈分析要点，以及按 2–3 分钟口述节奏分段的完整面试复盘稿。
- **Data Architecture**：所有数据（真实 `round3_stdio_schemas.json` 导出、四轮评分、10 项缺陷闭合证据、22 行测试矩阵、7 条排错日志、3 端配置、面试口述稿）集中组织在 `client/src/data/` 模块化 TypeScript 文件中，保证单一事实源与类型安全。
- **Domain Logic Testing**：对交互式 PTY Ring Buffer 游标模拟引擎（`client/src/lib/ptySimulator.ts`）与统一四字段错误信封校验器编写 `vitest` 单元测试，确保模拟器展示的单调游标、`truncated`、`dropped_bytes` 和参数校验逻辑真实可靠。
