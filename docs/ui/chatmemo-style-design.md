# Basic Memory 本地控制台（Chat Memo 风格）设计文档

> 版本：v1.1（2026-12-23 更新，与当前实现对齐）
> 状态：已实现上线。后端：`src/basic_memory/ui/app.py`、`src/basic_memory/services/ui_browse.py`、`src/basic_memory/services/host_status.py`、`src/basic_memory/ui/hotkey.py`；前端单页：`src/basic_memory/ui/static/index.html`（早期静态原型：`docs/ui/prototype.html`）。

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
| 知识库视图 | `/api/ui/folders` + `/api/ui/sessions?folder=` | 目录树同时返回**直接笔记数** `notes` 与**含子目录总计** `total_notes`；列表按目录精确筛选（不递归子目录），根目录为 `folder=""` |
| 图谱 | `relation` 表 / 正文中的 `[[...]]` | 按度数优先、更新时间次之截断（默认 120、上限 300 节点），支持按来源筛选 |
| 全局搜索 | `memory.db` 的 FTS5 索引（`bm_search` 同款管线） | 支持关键词 + 仓库 `repo` 过滤，frontmatter `repo`/`repository` 字段纳入全文索引；单次最多排 1000 条并标记 `truncated` |
| 接入状态与钩子运行 | 各工具宿主配置（9 个可接入工具）+ `~/.basic-memory/hooks/runs.json` | 展示接入能力、配置路径、项目 pin，以及最近本地钩子耗时和完成状态（区分 `ok` 执行成功、`no_hit` 无命中、`error` 失败、`unfinished` 未完成/可能超时、`unknown` 无法判断） |

**数据口径**：所有统计、目录树、列表、搜索与图谱均通过 `note_activity.user_note_clause()` 过滤 wiki projector 自动生成的 `index.md`/`log.md`，只统计用户笔记。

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

### 命令 `bm ui` 与安全边界

- **启动与鉴权**：`basic-memory ui [--port 0] [--project <name>] [--no-browser]`。默认 `--port 0`（分配空闲端口），仅绑定 `127.0.0.1`。每次启动生成 32 字节随机令牌（`secrets.token_urlsafe(32)`）附在启动地址上，前端读取后写入 `sessionStorage` 并通过 `history.replaceState` 从地址栏抹除；所有 `/api/ui/*` 接口均强制校验 `X-Basic-Memory-UI-Token`（缺失或错误返回 `401`）。响应头固定附带 `Cache-Control: no-store`、CSP、`Referrer-Policy: no-referrer` 与 `X-Content-Type-Options: nosniff`，不暴露 `/docs` 或 `/openapi.json`。
- **窗口模式与可选热键**：`bm ui --window` 使用系统自带 WebView（macOS WKWebView、Windows WebView2，需可选依赖 `basic-memory[desktop]`）开独立窗口，关窗即停。macOS 下可通过 `--hotkey option+space`（支持 `cmd`/`ctrl`/`option`/`shift` + 主键）注册全局快捷键（基于 Carbon `RegisterEventHotKey`，无需辅助功能权限），按下显示/隐藏窗口并自动聚焦搜索框，窗口内按 `Esc` 隐藏但保持后台服务常驻秒回，退出时释放热键；快捷键冲突时明确报错退出。WKWebView 下的 `Esc` 隐藏经 `jsBridge` 发送 `pywebviewStateUpdate`（`bm_hide_seq`）触发 Python 侧 `Window.state` 回调，不调用 `evaluate_js`，在严格 CSP（无 `'unsafe-eval'`）下零 stderr `EvalError`。
- **双击启动**：`basic-memory-ui` 是无终端启动入口，启动失败时把原因显示在独立窗口里，并转发环境变量 `BASIC_MEMORY_UI_HOTKEY` 为 `--hotkey`；`bm ui --install-app [--hotkey option+space]` 在 macOS 上生成 `~/Applications/Basic Memory.app`（传入 `--hotkey` 时会在启动脚本内写入 `export BASIC_MEMORY_UI_HOTKEY=<canonical>`）。
- **静态资源与只读约束**：单页前端由 `GET /` 返回，`/api/ui/*` 全部为只读 `GET` 接口，不启动文件监视器或后台索引器。

### API 契约（当前实现）

| 方法 | 路径 | 筛选与返回语义 |
|---|---|---|
| GET | `/api/ui/summary?project=` | 今日写入、今日共享、近 14 天柱状数据、存储分布、最近活动、不可读信封数 |
| GET | `/api/ui/sessions?project=&source=&folder=&repo=&page=&page_size=` | 分页用户笔记列表；支持按来源 `source`、目录 `folder`（`""` 为项目根目录，省略不限）与仓库 `repo`（`""` 为未标注旧笔记，省略含全部笔记）筛选；返回同时附带当前范围的 `repos` 仓库计数 |
| GET | `/api/ui/folders?project=` | 文件夹树，每个目录携带直接笔记数 `notes` 与含子目录总计 `total_notes` |
| GET | `/api/ui/notes/{external_id:path}?project=` | 笔记详情（按 `external_id` 或 `permalink` 查询；返回去 frontmatter 正文、`repo`、仅在本地文件真实存在且未越界时提供的 `obsidian_uri`（`obsidian://open?path=...`，用于详情页一键「在 Obsidian 中编辑」）、observations、relations） |
| GET | `/api/ui/search?query=&project=&repo=&page=&page_size=` | 分页全文检索（1–200 字符，空白/超长返 422）；支持按 `repo` 筛选，上限 1000 条带 `truncated` 标记 |
| GET | `/api/ui/graph?project=&source=&limit=` | 知识图谱（`limit` 默认 120、范围 10–300），高关联度优先 |
| GET | `/api/ui/hosts?project=` | 9 个可接入工具配置状态 + `hook_runs` 最近本地钩子耗时和完成状态（`ok`/`no_hit`/`error`/`unfinished`/`unknown`） |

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
| P3 | 体验打磨 | 一键 `obsidian://` 跳转编辑（已完成）；可选导入 `~/.chatmemo` 旧会话原文作为「会话详情」的原始对话层 | 与 Chat Memo 体验对齐 |

## 7. 风险与约束

- 会话正文来自 checkpoint 或 `memory-capture` 摘要，不是完整逐字对话；想展示 Chat Memo 那种完整对话，需要导入 transcript 或旧 Chat Memo 数据。
- 本地 HTTP 仅监听 `127.0.0.1` 并通过每次启动的随机 token（`X-Basic-Memory-UI-Token`）做本机隔离；不面向局域网暴露。
- 数据量增大后首页统计走 SQL 聚合；搜索排名在 1000 条处截断并提示；图谱节点超过 300 时限制展示度数最高的子图。