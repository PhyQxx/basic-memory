# Basic Memory 本地控制台（Chat Memo 风格）设计文档

> 版本：v0.1（2026-12-17）
> 状态：原型阶段。原型文件：`docs/ui/prototype.html`（内置演示数据）

## 1. 背景与目标

### 现状

- Basic Memory 本地版只有 MCP、CLI、SQLite 索引（`~/.basic-memory/memory.db`）和 Markdown 正文（`~/basic-memory`），**没有任何可视化界面**。
- 已为 6 个 AI 工具接入自动记忆：Qoder CN、CodeBuddy、ZCode、Grok Build、WorkBuddy AI、Trae。每个工具会写 `sessions/` checkpoint、`notes/` 决策等笔记，但用户想回看时只能用 `bm tree` / `bm grep` / 打开 Obsidian。
- 用户认可的参照物是 Chat Memo 桌面端：**首页驾驶舱（今日动态、存储分布、最近活动）+ 会话库 + 全局秒搜**，浅色卡片、信息密度低、一眼看懂「今天记忆了什么」。

### 目标

给 Basic Memory 做一个本地 Web 控制台（命令 `bm ui`），在浏览器里：

1. 一屏看到**今天各工具写了多少记忆、共享了多少次**（对应 Chat Memo 的「今日动态」「总存储」「最近活动」）。
2. 按工具筛选、浏览会话与笔记，查看正文、观察（observations）和双链关系。
3. 全文搜索（复用 FTS5 / `bm_search`），结果定位到具体笔记。
4. 看到 6 个工具的接入状态（MCP / hooks / 项目 pin 是否就绪）。

### 非目标（v1 不做）

- 不做账号、云端同步、付费墙。
- 不抓取浏览器里的网页 AI 对话（Chat Memo 浏览器插件能力）；数据只来自 Basic Memory 本身。
- 不替代 Obsidian：只做只读浏览 + 轻量操作（搜索、跳转），编辑仍走 Markdown / MCP。

## 2. 数据来源与映射

| 界面区块 | 数据来源 | 说明 |
|---|---|---|
| 今日写入 / 今日动态 | `memory.db` 的 `entity` 表 `created_at` / `updated_at` 按天聚合 | 统计「今天新增/更新了多少条笔记」 |
| 跨工具共享次数 | `~/.basic-memory/inbox/*.json` 中 `event=session_started` 且带 `project_hint` 的信封 | 近似「某工具来读共享记忆」的次数 |
| 存储分布条 | `entity` 按 `note_type` 或 frontmatter `source` 分组 | 对应各工具 `*_session`、`decision`、`note` 等 |
| 最近活动时间线 | `bm_recent` 等价查询（最近变更的 entity） + inbox 信封 | 展示「标题 + 工具 + 动作 + 时间」 |
| 会话列表 | 笔记 frontmatter `type` 为 `*_session` / `coding_session`，或位于 `sessions/` | 对应 Chat Memo 的会话条目 |
| 会话详情 | 笔记 Markdown 正文、`## Observations`、`## Relations` | 渲染 Markdown，`[[双链]]` 可点击跳转 |
| 知识库视图 | 项目目录文件夹树 + 笔记列表 | 对应 `bm tree` / `bm ls` |
| 图谱 | `relation` 表 / 正文中的 `[[...]]` | 简单力导向或环形布局即可 |
| 全局搜索 | `memory.db` 的 FTS5 索引（`bm_search`） | 支持关键词 + 类型/工具过滤 |
| 接入状态 | 各工具宿主配置（settings/hooks/mcp 路径）+ `bm hook status` 逻辑 | 6 个工具卡片：已接入 / 部分能力 / 未接入 |

**数据事实提醒**：当前 `~/basic-memory` 为空库，首次打开真实数据时首页会走「空状态」引导（示例：去任意工具聊一句让它写入）。原型用演示数据。

## 3. 信息架构

顶部吸顶导航：`首页` `会话` `知识库` `图谱` `接入`，右侧「刷新时间 + 刷新按钮」。

```
首页（驾驶舱）
├── 搜索框（全局搜索入口，回车进入搜索结果）
├── 今日动态：两张卡
│   ├── 今日写入  N 条笔记  + 迷你柱状图（近 14 天）
│   └── 跨工具共享  N 次（session_started 信封） + 迷你柱状图
├── 总存储：总条数 + 分段比例条 + 图例（各工具/类型占比）
└── 最近活动：时间线列表（标题 / 工具 / 动作 / 时间），→ 查看全部；页面本身不滚动，这一块在自己的区域里滚动（接入页、搜索结果页同理）

会话
├── 左侧：工具筛选 chips（全部、Qoder、CodeBuddy、ZCode、Grok、WorkBuddy、Trae）
├── 中间：按日期分组的会话列表（标题、工具、条数/摘要、时间）
└── 右侧：会话详情（标题、工具徽标、时间、正文 Markdown、Observations、关联笔记）；滚动条收在阅读区里，不贴窗口边缘

知识库
├── 左侧：文件夹树（sessions/、notes/、decisions/…）
└── 右侧：笔记列表 → 笔记详情（同会话详情渲染）

图谱
└── 节点=笔记，连线=[[双链]]；点击节点显示标题与路径

接入
└── 6 张工具卡片：接入能力（简报 / checkpoint / MCP / skills）、配置路径、最近写入时间
```

## 4. 视觉规范（对齐 Chat Memo）

| 项目 | 取值 |
|---|---|
| 页面背景 | `#F7F7F8` |
| 卡片 | 白色 `#FFFFFF`，圆角 `18px`，1px `#EDEDEF` 边框，弱阴影 |
| 主文字 / 次文字 | `#1D1D1F` / `#86868B` |
| 主色 | 蓝色 `#3B82F6`；进度条使用多色分段 |
| 字号 | 标题 15–22px，卡片大数字 28–34px，正文 13–14px，辅助 11–12px |
| 工具色板 | Qoder `#8B5CF6`、CodeBuddy `#3B82F6`、ZCode `#06B6D4`、Grok `#1F2937`、WorkBuddy `#10B981`、Trae `#EF4444` |
| 布局 | 首页内容区最大宽度 `920px` 居中；会话页三栏（220 / 320 / 自适应） |
| 图标 | 纯 CSS/SVG 几何徽标 + 工具首字母，不依赖外部图片 |

## 5. 技术方案

### 架构

```
浏览器（单页 HTML + 原生 JS，无构建）
        │  fetch JSON / 30s 轮询
        ▼
FastAPI 本地只读服务（复用 src/basic_memory/api/app.py）
        │
        ├── SQLAlchemy async → ~/.basic-memory/memory.db（entity / observation / relation / FTS5）
        ├── 项目目录 ~/basic-memory（Markdown 正文、frontmatter）
        └── ~/.basic-memory/inbox（信封统计）
```

### 新增命令 `bm ui`

- 启动：`basic-memory ui [--port 8765] [--project main]`，仅绑定 `127.0.0.1`，无鉴权（本机环回），终端打印地址并可 `--no-browser`。
- 窗口模式：`bm ui --window` 用系统自带的网页控件开一个独立窗口（macOS 的 WKWebView、Windows 的 WebView2），关窗即停。需要可选依赖 `basic-memory[desktop]`（pywebview）；默认安装不带，`bm ui` 仍然是浏览器方式。窗口里页面不再画自己的红绿灯和窗框，内容铺满，标题栏由系统承担；首页工具栏里与它重复的应用名也不显示。
- 双击启动：`basic-memory-ui` 是无终端的启动入口（Windows 上 pip 和 uv 为它生成不带控制台窗口的 `basic-memory-ui.exe`），启动失败时把原因显示在自己的窗口里。`bm ui --install-app` 在 macOS 上把它包成 `~/Applications/Basic Memory.app`。应用和各 AI 工具用的 `bm` 是同一次安装，所以是同一个数据库版本。
- 静态资源：前端单文件挂载到 `/`（`StaticFiles`），`/api/*` 返回 JSON。
- 只读优先：所有 GET；后续「新建笔记 / 触发 reindex」再开 POST。

### API 草案

| 方法 | 路径 | 返回 |
|---|---|---|
| GET | `/api/ui/summary?project=main` | 今日写入、今日共享、近 14 天柱状数据、存储分布、最近活动 |
| GET | `/api/ui/sessions?project=main&host=qoder&cursor=` | 会话列表（id、标题、工具、时间、摘要） |
| GET | `/api/ui/notes/{permalink}` | 笔记详情（markdown、frontmatter、observations、relations） |
| GET | `/api/ui/search?q=&project=main&type=` | 搜索结果（标题、路径、高亮片段） |
| GET | `/api/ui/graph?project=main` | 节点 + 边 |
| GET | `/api/ui/hosts` | 6 个工具接入状态（复用 `load_harness_settings` / `_hook_config_path`） |

### 前端实现

- 页面切换用 hash 路由（`#/home`、`#/sessions`、`#/notes`、`#/graph`、`#/hosts`），原生 JS 状态对象 + 重渲染函数。
- Markdown 渲染：轻量自写（标题、列表、粗体、代码、`[[双链]]`、`[category]` 行）；不引入重型依赖。
- 无外部图片/字体依赖（可选自托管字体），离线可用。

## 6. 里程碑

| 阶段 | 内容 | 产出 |
|---|---|---|
| P0（本次） | 静态原型，演示数据，完整页面结构 + 交互 | `docs/ui/prototype.html` |
| P1 | `bm ui` 命令 + 只读 API + 首页/会话/搜索接入真实数据 | 可用版本，`~/basic-memory` 有内容即可看 |
| P2 | 知识库树、图谱、接入状态页、空状态引导 | 完整控制台 |
| P3 | 可选：导入 `~/.chatmemo` 旧会话原文作为「会话详情」的原始对话层；Obsidian URI 跳转 | 与 Chat Memo 体验对齐 |

## 7. 风险与约束

- 会话正文来自 checkpoint 摘要，不是完整逐字对话；想展示 Chat Memo 那种完整对话，需要 P3 导入 transcript 或旧 Chat Memo 数据。
- 本地 HTTP 仅监听 ringback，不加鉴权；如暴露局域网需自行加 token（v1 不提供）。
- 数据量增大后首页统计走 SQL 聚合即可；图谱节点超过 300 时限制展示度最高的子图。