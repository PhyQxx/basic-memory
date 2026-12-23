# 记忆使用优化：规划与实现方案

> 2026-12-23 更新 · [任务清单与进度](memory-usage-progress.md) · [下一步开发计划](memory-usage-next.md)
>
> 本文保留最初方案和各阶段的实测记录。阶段 3 已选 A，阶段 4 已推送、待新会话验收。阶段 2 的逐轮记录默认值已于 12-23 修正（`cc7e2598`，见下方 M01 修复记录）。

> 版本：v0.1（2026-12-20）
> 版本历史：v0.1 规划（12-20 凌晨）；v0.2 实施结果（12-20）；v0.3 阶段 1 补测与阶段 4 实施（12-21）。阶段 0–3、6a 已实施合入（`a2330080`、`098bce47`、`b43f515c`、`fda4e6f4`、`0edd7699`），阶段 4 已实施（12-21），6b 未做；各阶段实测结果标注在对应小节。
> 前置：`docs/ui/chatmemo-style-design.md`（控制台）、`src/basic_memory/hooks/brief.py`（会话简报）、`src/basic_memory/cli/commands/hook.py`（钩子）。

## 0. 先说最要紧的发现：会话简报现在经常送不到

调查方案时实测了 `bm hook session-start`（ZCode 的 `SessionStart` 钩子，超时 20 秒）在本机的耗时：

| 机器负载（10 核） | 钩子耗时 | 是否超过 20 秒超时 |
|---|---|---|
| 38–56 | 11.4、30.2、26.9、18.6、9.0、12.2 秒 | 6 次里 2 次超时，其余 9–19 秒 |
| 82–220 | 17.4–57.6 秒 | 全部超时 |

负载是实测时的真实状态，来源与 Basic Memory 无关（WindowServer、几个 Electron 应用、Google Drive、Chrome）。它不是本方案要解决的问题，但它决定了方案的顺序：

- **钩子是静默失败的**（fail-open，`hook.py::_run_fail_open`）。超时后新会话拿不到简报，用户和 AI 都不会收到任何提示。表现就是「AI 像失忆了一样」，而这和记忆内容写得好不好无关。
- 钩子的固定成本里，**导入约 1.7–5 秒**（`basic_memory.cli.main` 加本地查询要加载的 `basic_memory.api.app`），第一次数据库查询另有一次性开销。机器空闲时的数字没有测到，因为测量期间负载没有低于 38。
- ZCode 的日志（`~/.zcode/cli/log/zcode-<日期>.jsonl`）只记录 `hook.run.allowed`，**不记录钩子的完成状态和耗时**，所以无法从日志判断某次会话有没有拿到简报。

因此本方案把「让钩子可靠」放在第 1 位（5.0），先于内容优化。内容优化里的「简报读 Status 块」「按目录过滤」都建立在钩子能跑完的前提上。

## 1. 要解决的问题

存储已经够用：钩子在每个会话开头喂简报、每轮结尾写记录、压缩前写 checkpoint，控制台也能浏览。但「用」不方便，表现为三件事：

1. **简报送不到**：见第 0 节。本机负载高时，会话开头的简报超时丢失。
2. **人主动查**：想在任意时刻问一句「上次那个窗口模式做到哪了」，得先开控制台、点搜索、在 20 条里有 18 条是别的项目的结果里翻。
3. **AI 主动用**：AI 只在会话开头拿到一次简报，开始干活后不再查；干完活写的记录下一个会话又读不出重点。

## 2. 现状诊断（2026-12-20 实测）

### 2.1 库里装的是什么

项目 `main` 共 329 篇：

| 类型 | 篇数 | 说明 |
|---|---|---|
| `note` | 323 | 全部是 12-18 从 Obsidian 共享记忆库**复制**进来的交接条目，分布在 23 个项目下 |
| `zcode_session` | 4 | ZCode Stop 钩子写的会话流水 |
| `session` | 1 | Claude checkpoint |
| `decision` | 1 | 仅 1 篇 |
| `task` | 0 | 没有 |

本项目自己写的笔记只有 6 篇。观察 80 条，分类最多的是 `result` 28、`next_step` 16——都来自副本里别人的交接。

### 2.2 副本对搜索的干扰

8 组本项目相关的查询，各取前 20 条：

| 查询 | 本项目自己的 | 副本 |
|---|---|---|
| 控制台 窗口 | 1 | 19 |
| 滚动条 | 1 | 19（前 3 条全是副本） |
| 测试 超时 | 2 | 18 |
| 图谱 重叠 | 2 | 18 |
| uv tool 安装 | 3 | 17 |
| 搜索 分页 | 2 | 18 |
| 下一步 | 2 | 18 |
| 交接 | 0 | 20 |

平均每组只有 1.6 条是本项目的。这是「用起来不方便」最直接的来源。

### 2.3 会话简报是空的

`bm hook session-start --harness zcode` 在本项目的输出只有一栏「最近会话」，列 4 条标题。「进行中的任务」「未定的决策」两栏为空，因为 `task` 0 篇、`decision` 1 篇。简报末尾的提示是一段通用文字：

> Before answering recall questions ("what did we decide", "where did we leave off"), search the graph first…

这句话只覆盖「用户明确问回忆类问题」的情形。AI 开始做任务时不会主动去查。

### 2.4 会话记录是流水账

ZCode 的 Stop 钩子（`hook.py::_stop`）每轮把**回复预览**追加到同一个 `zcode_session` 笔记。最新一篇从 16:07 到 23 点多，开头是一大段方案说明，后面是十几个 `## HH:MM` 段落。下一个会话的简报只能列出它的标题，读不出「做到哪了、下一步是什么」。

仓库里其实有 `memory-capture` 技能，规则正是想要的——同一线索**重写**而不是追加、顶部一句话 `summary`、`[decision]` 观察结构化。只是没有任何事件触发 AI 去调用它。

### 2.5 Obsidian 库和 Basic Memory 的关系

- Obsidian 共享记忆库是**原件**（其 `维护规则.md`：「共享目录是原件位置」），由各 AI 写交接、Codex 每晚归并。
- `~/basic-memory/共享记忆/` 是 12-18 的一次性副本，**没有同步**。库现在 358 篇，副本 323 篇，之后 61 篇新文件没进来。
- 项目摘要里写着（用户 12-18 确认）：「Obsidian 原库与 Basic Memory 的 `main` 是独立存储」。
- 结果是两套并行：同一个会话的进展，AI 往 Obsidian 写一份交接，钩子往 Basic Memory 写一份流水，格式不同，互相读不到。本项目的「项目摘要」「最新进展」在 Basic Memory 里是 12-18 的旧快照。

### 2.6 各宿主的钩子现状

| 宿主 | 安装方式 | 已装事件 | 读 | 写 |
|---|---|---|---|---|
| ZCode | `bm install zcode`（`~/.zcode/cli/config.json` 的 `hooks.events`） | SessionStart、Stop | 会话开头一次 | 每轮追加回复预览 |
| Claude Code | `~/.claude/settings.json` 里有 basic-memory 配置 | SessionStart、PreCompact | 会话开头一次 | 压缩前抽取式 checkpoint |
| Codex | **插件** `codex@basic-memory`（`~/.codex/config.toml` 的 `[plugins]`，MCP 服务器已配；另有 `~/.codex/basic-memory.json`，`primaryProject = main`） | 插件自带 `hooks.json`：SessionStart、PreCompact，脚本是 `uv run --script` 起的 | **未核实是否真的在跑** | **未核实** |
| Qoder / CodeBuddy / WorkBuddy | `bm install <harness>` | SessionStart、PreCompact | 会话开头一次 | 压缩前 checkpoint |

关于 Codex：
- `~/.codex/hooks.json` 里登记的 12 组钩子都属于别的工具（tokentracker、orca），**没有一组是 basic-memory 的**。
- basic-memory 的钩子由插件自带（`plugins/cache/basic-memory/codex/1.1.0/hooks/`），是否被 Codex 的运行器加载，从命令行无法确认（需要开一个 Codex 会话看开头有没有简报）。
- 即便在跑，它的启动方式是 `uv run --script`，比 `bm hook` 多一层环境解析，在本机当前负载下更可能超时。
- 早先说「Codex 的配置里没有 `basicMemory` 字段」是错的：配置在单独的 `~/.codex/basic-memory.json` 里。

ZCode 支持 `UserPromptSubmit` 事件（输出 JSON 的 `additionalContext` 注入对话），目前没有挂任何记忆钩子。注意 ZCode 的 stdout 走**严格 JSON 校验**，和 Claude 的钩子约定不同，不能直接复用同一段输出代码。

### 2.7 钩子的耗时构成

在负载 45 左右时，对一个进程内逐步计时：

| 步骤 | 耗时 |
|---|---|
| 导入 `basic_memory.cli.commands.hook` | 1.35 秒 |
| 导入 `basic_memory.db` | 0.37 秒 |
| 进程里的**第一次**查询（`task` 类型） | **3.16 秒** |
| 第二次查询（`decision` 类型） | 0.09 秒 |
| 第三次（`zcode_session`，带 `since`） | 0.35 秒 |
| 同样的查询再跑一次 | 0.07 秒 |

第一次查询贵 30 多倍。从日志时间戳看，这 3 秒里大部分花在「打开项目客户端」到「建立数据库连接」之间（实测 4.85 秒），这一段是在**导入本地查询要用到的 API 应用**（`basic_memory.api.app`，含 FastAPI 路由、SQLAlchemy 模型、全部服务）。单独计时这个导入是 6.2 秒（负载更高时测的，仅供参考）。

也就是说，钩子的成本主要是两块**导入**：`bm` 命令行本身要的（约 1.7 秒），和第一次本地查询触发的 API 应用导入（约 3 秒）。和语义搜索无关——简报用的是结构化过滤，没有走向量。

已有的一个相关优化可以借鉴：`_search_notes` 的注释说明它绕开了 `basic_memory.mcp.tools`（导入全部 MCP 工具要 9 秒，#2101）。但本地 ASGI 客户端仍然会拉起 `basic_memory.api.app`。

## 3. 目标

0. **会话开头的简报能送到**，送不到时用户能知道（第 0 节）。
1. 下一个会话开头，AI 能在一屏内知道：这个项目现在做到哪、下一步是什么、有哪些没定的事。
2. AI 开始一个任务前，自动按当前目录和任务关键词查一次记忆，而不是等用户问（有条件，见 5.2 c）。
3. 人随时能问一句、马上看到本项目的答案，不用在控制台里翻。
4. 搜本项目的关键词，结果以本项目的笔记为主。
5. 不破坏现有的两套体系：Obsidian 仍是原件，Basic Memory 的 `main` 仍是独立存储。

## 4. 设计原则

- **让已有的技能生效，不另造一套。** `memory-capture`、`memory-continue`、`memory-tasks` 已经写好了，缺的是触发时机和把记录写成简报能读的结构。
- **机器写的和 AI 写的分开。** 钩子只能做抽取式的机械记录（便宜、可靠、不需要模型）；真正的综合必须由 AI 在有上下文时完成。简报优先读 AI 写的。
- **简报读结构，不读全文。** 固定几行字段，来自 frontmatter 或固定标题，每条限长。
- **改动最小。** 钩子的输出格式、技能的文字、简报的查询条件，都是配置和文案层面的改动，不引入新依赖。
- **副本的去留由用户决定。** 它涉及「是否同步原件」这个 12-18 已经定过一次的问题，方案只列选项。

## 5. 方案

### 5.0 让钩子可靠（最优先）

目标：把钩子的固定成本降下来，让它在正常负载下远低于超时；送不到时用户能知道。

**能省多少（估算，需实测）**：钩子的耗时 = `bm` 启动导入（约 1.7 秒）+ 第一次查询触发的 API 应用导入（约 3 秒）+ 查询本身（约 0.5 秒）+ 进程启动和机器排队。a 和 b 针对前两项，理论上能省 3–4 秒的固定成本。负载造成的排队（第 0 节里 9 秒到 30 秒的波动）本方案管不了，只能靠 d 放宽超时兜底。**所以验收标准分两层：固定成本（代码能控制的）和端到端耗时（受负载影响的）。**

**a) 简报不走 API 应用，直接读数据库**

简报只需要四次结构化过滤查询（`task`、`decision`、会话、共享项目），却要拉起整个 API 应用（约 3 秒导入）。改为用仓库里已有的服务层直接查：

| 文件 | 改动 |
|---|---|
| `src/basic_memory/cli/commands/hook.py` | `_search_notes` 不再经过 `get_project_client` + `SearchClient`（本地模式），改为调用 `LinkService`/`SearchService` 下的结构化查询函数，直接用 `borrowed_database()` 给的会话 |
| 新增 `src/basic_memory/hooks/recall.py` | 四个查询的纯函数版本，输入是 session 和项目名，输出和现在一样的 dict |

- 云模式的项目仍走原来的客户端（`get_project_client` 已经按项目路由）。
- 预期省掉 `basic_memory.api.app` 的导入（约 3 秒）。**需要实测验证**，因为服务层本身可能也导入不少东西。
- 这是收益最大、风险也最大的一条：它改的是钩子读数据的路径。先在实验分支上量，有效再进主干。

**b) 瘦身 `bm` 命令行本身的导入**

`basic_memory.cli.main` 导入时要 1.7–5 秒，其中 `basic_memory.cli.auto_update` → `basic_memory.config` → `config_models` 占大头（`-X importtime` 显示 `pydantic_settings.sources.utils` 一项就 76 毫秒自耗时、累计 0.7 秒）。钩子路径用不到自动更新检查。改为把 `auto_update` 延后到命令真正执行时再导入。这一条改动小，收益要实测。

**c) 失败不再静默**

`_run_fail_open` 现在把异常写到 stderr 和日志就返回，宿主看不到。但**超时是宿主杀掉的**，钩子自己根本没机会报告。能做的是：

- 钩子启动时先写一个很小的「开始」标记文件（`~/.basic-memory/hooks/last-run.json`，含动词和时间），结束时写「完成」和耗时。下次运行时如果发现上一次只有「开始」没有「完成」，就在 stderr 里说一句「上一次 session-start 没有跑完（可能超时）」。`bm hook status` 读这个文件显示最近几次的耗时和结果。
- 这样 `bm hook status` 能回答「我这个会话到底有没有拿到简报」。

**d) 把超时放宽**

ZCode 的钩子配置里 `timeout` 是安装时写死的（SessionStart 20 秒）。即使做了 a 和 b，本机负载高时仍可能超。把 SessionStart 的超时放宽，具体秒数等阶段 1 实测后在真实负载下量过再定。代价是会话开头最多多等一会儿——但拿到了简报总比静默没有强。这一条改 `_owned_hook_groups` 里的数字，重新 `bm hook install` 生效。

**e) 不做的**

不做常驻进程（daemon）。它会引入端口、生命周期、多宿主并发写数据库等一整类新问题，和「本地优先、文件为准」的设计相悖。等 a 和 b 实测后再看是否还需要。

### 5.1 会话记录改成固定结构（AI 写）

**改哪里**

| 文件 | 改动 |
|---|---|
| `skills/memory-capture/SKILL.md` | 笔记模板顶部增加固定的「状态块」；说明何时调用 |
| `src/basic_memory/hooks/brief.py` | `_session_label` 读取状态块显示在简报里 |
| ZCode、Claude 的全局规则/技能触发词 | 任务收尾时调用 `memory-capture` |

**状态块**（放在正文最前面，四行，各限一行）：

```markdown
## Status

- **现状**：窗口模式已合入 main 并推送（408e938d）
- **下一步**：用户评审记忆使用优化方案后实施
- **未定**：323 篇副本的去留
- **涉及**：src/basic_memory/cli/commands/ui.py, hooks/brief.py
```

字段是固定的四行，标题用 `## Status`，每行 `- **字段名**：内容`。这样简报可以用一段十几行的正则解析，不需要模型。

**frontmatter**（沿用技能现有字段，不改）：

```yaml
type: note            # 不再是 zcode_session
thread_id: <session id>
summary: <一句话>
```

**为什么把类型改成 `note`**：`zcode_session` 是钩子流水专用的类型，简报对它的处理是「列标题」。`memory-capture` 写的是 `type: note` + `thread_id`，按线索重写。简报改为按「有没有 Status 块」识别，而不是按类型。

**触发时机**

- ZCode：Stop 钩子不再追加预览，改为输出一段 `additionalContext`，提示 AI「这一轮有实质进展时，调用 memory-capture 更新状态」。因为 ZCode 的 Stop 可以要求继续（最多 3 次），AI 会在同一轮里完成写入。见 5.1.1。
- Claude / 其他有 PreCompact 的宿主：在 `brief_guidance_lines` 的提示里加一句「任务收尾时用 memory-capture 更新状态」，依赖 AI 遵循提示。
- 用户显式说「记一下」「保存进度」时：`memory-capture` 的 description 已经覆盖。

#### 5.1.1 ZCode Stop 钩子的改法（需要先验证）

ZCode 文档：Stop 事件可以「request continuation（up to three times）」，输出是严格 JSON。思路：

```
Stop 触发 → bm hook stop 读 payload
  → 判断这一轮是否「有实质进展」（回复长度 ≥ 阈值，或含代码/文件改动关键词）
  → 是：输出一段 JSON，要求模型继续一轮，并注入提示「这一轮有实质进展。调用 memory-capture 技能，
        把当前线索的状态写成一篇 note（覆盖同 thread_id 的旧笔记）。只需更新 Status 块和 summary。」
  → 否：不输出
```

**这一条必须先做实验**：ZCode 的输出是严格校验的 JSON，「要求继续」和「注入提示」的确切键名文档没写（7.1 列了候选）；「要求继续」是否真的会让模型再跑一轮、会不会造成循环（文档说上限 3 次），都要实测。实验没通过就退回 5.1 的「靠提示」方案。

**流水记录怎么办**：Stop 钩子现有的「追加回复预览」改为可配置（`captureTurns: false` 已经支持，默认改为 `false`）。关掉后简报里不再出现 `zcode_session` 的标题列表。已有的 4 篇保留，不删。

### 5.2 AI 动手前先查（钩子注入）

**改哪里**

| 文件 | 改动 |
|---|---|
| `src/basic_memory/hooks/brief.py` | `default_recall_prompt` 改写；`brief_data_lines` 增加按目录过滤的「最近相关」 |
| `src/basic_memory/cli/commands/hook.py` | 新增 `user-prompt-submit` 动词（ZCode）；`_owned_hook_groups` 给 ZCode 加 `UserPromptSubmit` |
| `src/basic_memory/hooks/adapters/zcode.py` | 读取 payload 里的 prompt 字段 |

**a) 简报提示改写**（所有宿主生效）

现在：

> Before answering recall questions ("what did we decide", "where did we leave off"), search the graph first — prefer structured filters…

改为：

> **开始任何任务前**，先用任务里的关键词和当前目录搜一次记忆（`bm_search`，限定本项目）。搜到相关笔记就读，再动手。用户做出明确决定时，写成 `type: decision` 并标 `status: open/closed`；有待办事项时写成 `type: task` 并标 `status: active`。会话收尾时用 `memory-capture` 更新状态。

**b) 简报按目录过滤会话**

`gather_brief_context` 现在按 `since` 取最近会话，不区分目录。本项目和别的目录的会话混在一起。改为优先显示 `cwd` 等于当前目录的，再补其他。

**c) ZCode 的 `UserPromptSubmit` 钩子**（有条件，见下）

用户每发一句话时触发。实现：

```
bm hook user-prompt-submit --harness zcode
  → 读 payload 的 prompt
  → 提取关键词（中文按 2 字以上词、英文按单词，去掉停用词），最多 5 个
  → 结构化查询限定本项目，只取有 Status 块或 type=decision/task 的笔记，最多 3 条
  → 有命中：输出 {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": "<3 条标题+summary>"}}
  → 无命中或出错：不输出（fail-open）
```

**前提条件：5.0 做完并且实测单次钩子在 2 秒以内。** 这个钩子每句话都跑，按现在的 9–30 秒绝对不能上；即使 5.0 把它降到 3 秒，每句话多等 3 秒也受不了。如果 5.0 之后仍达不到 2 秒，**放弃这个钩子**，「动手前先查」只靠 5.2 a 的提示词。

其他约束：
- 每轮注入的内容限 600 字符，避免挤占上下文。
- 关键词提取不做分词库，用简单规则：「的、了、是、把、帮我、看一下」等停用词 + 中文双字滑窗取出现 ≥2 次的、英文取长度 ≥3 的词。命中率不高没关系——它的作用是「提醒」，不是「检索」。
- JSON 的确切键名（`hookSpecificOutput.hookEventName` 是否是 `UserPromptSubmit`）需要实验确认（见 7.1）。

**对其他宿主**：Claude Code 也有 `UserPromptSubmit`，输出约定不同（直接 stdout 文本或 JSON），可以后续加。Codex 的情况见 2.6 和 7.3：它的钩子由插件自带，是否在跑还没核实，本轮不动。

### 5.3 副本处理（需用户决策）

323 篇副本占了库的 98%。三个选项：

| 选项 | 做法 | 效果 | 代价 |
|---|---|---|---|
| **A. 移出 `main`**（推荐） | 把 `~/basic-memory/共享记忆/` 移到 `~/basic-memory-archive/共享记忆/`，从 `main` 删除；要查别的项目的交接就去 Obsidian 原件 | 本项目搜索立即干净（预期本项目占比从 8% 升到 90%+）；`main` 只装本项目的东西 | 别的项目在控制台和搜索里消失。控制台的「知识库」树会少一大块 |
| B. 独立项目 | `bm project add shared-memory ~/basic-memory/共享记忆`，各工具的 `secondaryProjects` 指向它（简报已有「共享项目」一栏） | 搜索默认只搜 `main`；需要时可以跨项目搜 | 多一个项目要维护；技能里每个调用都要带 `project` |
| C. 只留摘要 | 删除副本里的 `交接/`（约 261 篇），只留 30 个项目的 `项目摘要.md` 和 `最新进展.md`（约 60 篇） | 搜索结果里能看到其他项目的结论，看不到过程 | 60 篇仍然是别的项目，仍会干扰 |

**推荐 A**，理由：
- Obsidian 原件已经是完整的、每日归并的、有索引的。Basic Memory 再放一份只读副本没有增量价值。
- 控制台的「写入来源」「存储分布」会恢复成真实数据（现在 323 篇显示为「未标注」）。
- 和 12-18 用户确认的「独立存储」口径一致。

**B 的好处**是保留跨项目搜索能力。如果用户经常在 A 项目里需要 B 项目的结论，选 B。

无论选哪个：先备份（`cp -r`），操作前确认 `~/basic-memory/共享记忆/` 下没有被钩子写过的新文件（实测：没有，全部是 12-18 的）。

### 5.4 项目摘要和最新进展接进来

现状：这两篇在 Basic Memory 里是 12-18 的快照，之后每天的进展没进来。

**不推荐**「让 Basic Memory 直接索引 Obsidian 目录」：项目摘要里写着两边是独立存储；Obsidian 目录在 `~/Documents/` 下，索引会补写 frontmatter、生成索引和日志，会污染原件。

**推荐**：由「每晚归并」这一步顺带做一次定向导出。

| 文件 | 改动 |
|---|---|
| Codex 每晚同步任务（在 Obsidian 库的 `维护规则.md` 里定义，不在本仓库） | 归并完 `项目/<标识>/项目摘要.md` 和 `最新进展.md` 后，把这两篇复制到 `~/basic-memory/项目/<标识>/` |

- 只复制 30 个项目 × 2 篇 = 约 60 篇，不含交接。
- 本项目的两篇会进入 `main`，简报可以优先读。
- 其他项目的两篇如果选了 5.3 的方案 A，就不复制；选 B 或 C 则复制到 `shared-memory` 项目。

**简报里的位置**：`brief_data_lines` 最上面加一栏「项目概览」，显示当前目录对应项目的 `项目摘要.md` 的前 300 字和 `最新进展.md` 的前 500 字。这需要「目录 → 项目标识」的映射：用 `项目索引.md` 里的路径表（已是现成的）。

**本仓库要改的**：
- `src/basic_memory/hooks/brief.py`：`brief_data_lines` 增加「项目概览」栏；`_search_notes` 增加按 `file_path` 精确读取。
- 映射表放在 `~/.basic-memory/config.json` 的一个新键 `projectNotes`（`{"/Users/peihaoyu/PHY/basic-memory": "basic-memory"}`），或者直接用项目目录下的 `CLAUDE.md`/`AGENTS.md` 里的一行标记。前者更通用。

### 5.5 人主动查的入口

三个层次，按成本递增：

**a) 命令行一问（最便宜）**

```
bm recall "窗口模式做到哪了"
```

- 新增 `src/basic_memory/cli/commands/recall.py`：`bm_search` 限定 `main`，`page_size=5`，优先返回有 Status 块的笔记和 `decision/task`，输出「标题 + summary/Status 块」而不是全文。
- 不需要模型调用，纯检索。**耗时未实测**：它和钩子一样要经过 `bm` 的启动和第一次查询的导入（2.7），所以阶段 1 的 5.0 a、b 做完后它才会快。在那之前不做。
- 这是后面两个入口的底座。

**b) 控制台全局快捷键**

- macOS：`bm ui --window` 启动时注册全局热键（例如 ⌥Space），按下显示窗口并聚焦搜索框。需要 `pyobjc-framework-Quartz`（已在 `desktop` 依赖组里）。
- 再按一次或 Esc 隐藏窗口。窗口隐藏时服务继续跑，查询秒回。
- Windows：pywebview 没有全局热键 API，需要 `pynput` 或 Win32 `RegisterHotKey`（通过 pythonnet，已在依赖里）。**这一条放到 Windows 验证之后再做。**

**c) 自然语言问答（最贵，最后做）**

- 控制台搜索框支持 `?` 前缀进入问答模式，调用本机模型（Ollama）或用户配好的 API。
- 这是「其他 AI 主动查询」的另一种形式：AI 调 `bm_search` + `bm_read` 已经能做，不一定需要再做一层。
- **本方案不做**，列为后续。

## 6. 分阶段计划

每个阶段独立可交付、可回退。顺序按「先让简报送得到，再让简报有用，再让人和 AI 用得顺手」。阶段 1 是其余一切的前提。

### 阶段 0：实验（约 0.5 天）

目的：把方案里「需要先验证」的事做成实验，不进主干。**在机器负载低于 10 时做**，否则数字没有意义。

| 实验 | 方法 | 通过标准 | 不通过时 |
|---|---|---|---|
| 7.1 ZCode 钩子输出的键名 | 手工往 ZCode 配置里加一个 Stop 钩子和一个 UserPromptSubmit 钩子，脚本固定输出几种候选 JSON，看哪种被接受、模型是否再跑一轮 | 确定 `continue` 和 `additionalContext` 的键名；Stop 能触发 1 次继续且不循环 | Stop 不要求继续，`UserPromptSubmit` 不注入；两者都退回「只靠简报提示」 |
| 7.2 直接读数据库能省多少 | 在实验分支上让 `_search_notes` 绕开 `get_project_client`，直接用服务层查询，计时 | 单次钩子（含进程启动）在负载 <10 时 **2 秒以内** | 省不下来；5.0 a 放弃，只做 b、c、d |
| 7.3 Codex 是否在跑插件钩子 | 在 Codex 里开一个新会话，看开头有没有简报 | 明确「在跑/没在跑」 | 没在跑：Codex 暂时只有 MCP 工具和技能，另开一项处理 |

**结果（2026-12-20，负载 31–45 下以进程 CPU 时间测，墙钟受负载影响）**：7.2 通过——`hooks/recall` 复用路由同款管线直读，简报逐字相同，一次简报的进程 CPU 1.56 → 0.74 秒、模块 2229 → 1770；额外发现打开 ASGI 传输会加载 Redis 客户端（57 个模块，本机未配置 Redis）。7.1 于 12-21 静态确认（见 7.1 小节），活体实验不再需要。7.3 仍未核实（需在 Codex 里开新会话）。

### 阶段 1：让钩子可靠（约 1.5 天）—— 已实施（`a2330080`、`098bce47`），验收两层均已通过

结果：直读 + auto_update 延后落地；runs 记录和 `bm hook status` 落地；SessionStart 超时 20/30 → 60 秒。真机（负载 35–45）：钩子主体 0.4–0.9 秒，整进程预热 3.9–4.7 秒（旧路径同等负载 9–30 秒），冷启动一次 20.6 秒。两模块覆盖率 100%，`tests/cli/test_hook_command.py`、`tests/hooks` 全过。

**验收第一层补测（2026-12-21 16:14，负载 7.7——首次降到 10 以下）**：`bm hook session-start` 端到端 5 次 = 1.30 / 1.02 / 1.02 / 1.00 / 1.00 秒，全部低于 2 秒标准；`bm hook status` 正确记录这 5 次（主体 0.4–0.5 秒）。两层验收至此闭合。

对应 5.0。**不依赖用户决策，可以直接做；依赖 7.2 的结果决定 a 做不做。**

1. 5.0 a：`hooks/recall.py` 四个查询的直接版本；`_search_notes` 本地模式改走它（若 7.2 通过）。
2. 5.0 b：`auto_update` 延后导入。
3. 5.0 c：`last-run.json` 标记；`bm hook status` 显示最近几次的耗时和结果。
4. 5.0 d：SessionStart 超时放宽（具体值按本节验收第 2 层实测后定）。
5. 测试：`tests/cli/test_hook_command.py` 加直接查询路径的用例（结果和原来的客户端路径一致）；`last-run` 标记的读写用例。
6. 验收，分两层：
   - **固定成本**（在负载 <10 时测，这是代码能控制的）：钩子端到端 2 秒以内。达不到就说明 a 和 b 没省下来预期的量，要重新看 2.7 的分解。
   - **本机真实负载下**：记下 5 次的耗时分布，作为「在这台机器上实际能等多久」的依据，用来定 d 的超时值。不设「负载 50 时必须多少秒」这种标准——负载不是本方案能控制的。
   - `bm hook status` 能看到最近 5 次的耗时和是否完成。

**回退**：a 是开关式的（云模式仍走客户端），出问题把本地模式切回去；b、c、d 各自独立可撤。

### 阶段 2：记录和简报（约 1.5 天）—— 简报已实施（`b43f515c`），逐轮记录默认值已修正（2026-12-23）

Status 块已加入技能模板。简报查询包含捕获笔记（`note`），直读路径携带正文和更新时间。简报展示现状、下一步和未定事项，超过三天标「可能过期」。共享提示引导 AI 在动手前搜索，记录决定与任务，收尾时用 memory-capture 更新状态。真机写入一篇带 Status 块的捕获笔记后，简报首条显示该笔记及三行状态，钩子主体耗时 0.84 秒。

**2026-12-23 更正**　`f836844a` 的 `load_zcode_settings` 仍将 `captureTurns` 默认为 `True`。此前关于 ZCode Stop 已默认关闭的记录有误。预期行为和配置覆盖测试见[开发计划 M01](memory-usage-next.md)。

**2026-12-23 修复（M01）**　默认值改为 `False`：未配置或显式关闭时 Stop 不搜索、不写入、stdout 为空；仅显式 JSON 布尔 `true`（全局 `~/.zcode/cli/config.json` 或项目 `.zcode/settings.json`，项目层级优先）开启创建与追加。`_stop` 的严格布尔判断、项目覆盖顺序和独立的 `captureEvents` 设置未动，已有 `zcode_session` 笔记原样保留。新增回归与六组配置合并用例，先在基线复现失败再转绿；钩子命令、钩子模块与终端检索共 272 项通过（改动前 265）。需要连续逐轮记录的用户，在目标项目 `.zcode/settings.json` 的 `basicMemory` 块中加 `"captureTurns": true`。修复提交 `cc7e2598`。

对应 5.1 和 5.2 a、b。**不依赖用户决策，可以直接做。**

1. `memory-capture` 技能加 Status 块模板（约 30 行文案）。
2. `brief.py`：
   - `_session_label` 解析 Status 块，简报里每条会话显示「现状 / 下一步」两行（各限 120 字）。
   - `gather_brief_context` 的会话查询加 `cwd` 优先。
   - `default_recall_prompt` 改写（9 个 profile 共用同一段文字，改一处）。
3. `hook.py`：
   - ZCode Stop 钩子默认不再追加流水（`captureTurns` 默认改 `false`），已有笔记保留。
   - 若 7.1 通过：Stop 钩子按 5.1.1 输出提示。
4. 各宿主的技能安装：`bm install <harness>` 把更新后的 `memory-capture` 复制过去（现有机制，只需重新跑一次）。
5. 测试：`tests/cli/test_hook_command.py` 加 Status 块解析、`cwd` 优先的用例；`tests/hooks/test_brief.py` 加提示文案断言。
6. 验收：开一个新的 ZCode 会话，在本项目目录下，简报里能看到上一轮写的 Status 块。

**回退**：Stop 钩子的 `captureTurns` 改回 `true`；技能文件是复制安装的，重新复制旧版即可。

### 阶段 3：副本处理（约 0.5 天，含备份）—— 已实施（方案 A）

结果：备份 `~/basic-memory-archive-2026-12-20/`（`backup-before-move/` 323 篇为移动前快照，`source-after-handoff-move/` 321 篇为移出源；两者相差的 2 篇是 Cove 在 12-19 写入副本目录的真交接，已先搬回 Obsidian 原库待合并再移出）。`共享记忆/` 移出 `~/basic-memory`，`bm project index main` 重建后实体从 329 → 8，全部为本项目真实笔记。重跑 2.2 的 8 组查询：副本命中数为 0，本项目占比 100%。

对应 5.3。**需用户先选 A/B/C。**

1. 备份：`cp -r ~/basic-memory/共享记忆 ~/basic-memory-archive-$(date +%F)/`。
2. 按选项执行移动或建项目。
3. `bm project reindex main`，确认控制台和搜索结果。
4. 验收：重跑 2.2 的 8 组查询，本项目占比 ≥ 80%。

### 阶段 4：动手前先查（约 1 天，有条件）—— 已实施（2026-12-21）

前提两项都已满足：钩子端到端在负载 <10 时实测 1.0–1.3 秒（见阶段 1 补测）；7.1 的 JSON 键名从 ZCode 本体源码静态确认（见 7.1），无需活体实验。

实施内容（对应 5.2 c，一处偏离方案：prompt 从 payload 直读（`_zcode_prompt_text`），不改 `NormalizedHookEvent`——`stop` 动词的 `_zcode_turn_text` 已是同款模式，改共享事件结构会波及全部 8 个宿主适配器）：

1. `src/basic_memory/hooks/query_terms.py`（新）：关键词提取纯函数。英文取 ≥3 字母词去停用词；中文按功能字（的了是在把帮我怎么…）切段，≤4 字整段取用，≥5 字取重复 bigram、否则首尾 bigram——产出「空格分隔的短中文词」正是检索层（script-ngram 相邻短语匹配 + relaxed OR 回退）消费的形态。
2. `hook.py` 新增 `user-prompt-submit` 动词：ZCode 专属；无 prompt、无项目、无词、无命中、任何异常都静默（stdout 只有一种安全形态——单个 JSON 对象或不输出）。命中时输出 `{"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": …}}`，内容限 600 字符：decision/task 命中优先，带 Status 块的捕获笔记补位（无 Status 的普通笔记不算现状），最多 3 条。`_search_notes` 补了 `text` 透传（此前缺失会让关键词查询静默变成空查询——被 fail-open 掩盖，测试里以 kwargs 断言钉住）。
3. `_owned_hook_groups` 给 ZCode 加 `UserPromptSubmit`（超时 10 秒）；`OWNED_HOOK_COMMAND_RE` 覆盖新动词；install/remove 幂等。
4. 测试：`tests/hooks/test_query_terms.py` 8 个（中英文、切分、重复 bigram、上限、无语法符号）；`tests/cli/test_hook_command.py` 增 8 个（注入内容与排序、无命中静默、无 Status 过滤、缺 prompt/项目静默、其他宿主忽略、查询失败 fail-open、安装/移除三事件组）。

真机验证（负载 ~7.7，已装进 `~/.zcode/cli/config.json` 并镜像到 `setting.json`）：

- `记忆使用优化做到哪了，阶段4能不能做` → 1.48 秒返回 381 字符：命中线程状态笔记，三行 Status 齐全；同时带出一条仅弱相关的捕获笔记（relaxed OR 的精度边界，可接受——它的定位是提醒）。
- `窗口模式的滚动条改动…` → 1.3–1.6 秒静默：记忆里关于滚动条的只有旧 `zcode_session` 流水（设计上排除），没有对应的 Status/decision 笔记——是「没捕获过」而不是「查不到」。
- 端到端耗时全部低于 2 秒门槛。

**遗留的活体验收**：在 ZCode 里真实发一条相关消息，看回复是否引用了注入的记忆。钩子已装好，下一次新会话自然生效（ZCode 是否热加载钩子配置未确认，重启后必然生效）。

**回退**：`bm hook remove --harness zcode` 再 `bm hook install --harness zcode`（去掉新条目）。

### 阶段 5：项目概览（约 1 天）—— 已正式接入（2026-12-23）

对应 5.4。**依赖阶段 3（决定其他项目的两篇放哪）。** `project_notes` 映射与简报「Project overview」首栏已落地（`5a213c16`）；已写入 Obsidian `维护规则.md` 每日同步第 4 条五项契约、`~/.basic-memory/config.json` 映射并完成首次单向导出与幂等验证，`bm hook session-start` 与 Claude Code 活体会话均首栏展示 `## Project overview — exported 2026-12-23`。剩余：次日核对夜间归并结果。

### 阶段 6：查询入口（约 1 天）—— a、b 均已实施（2026-12-23）

- **6a（`bm recall`，`0edd7699`）**：`bm recall "<关键词>"` 走钩子同款直读管线，决策/任务命中优先、带 Status 块的笔记次之；无命中给出路。真机：`bm recall "记忆使用优化"` 首条即捕获笔记与三行状态。
- **6b（macOS 窗口可选热键，2026-12-23）**：新增 `bm ui --window --hotkey <shortcut>`（如 `option+space`），使用 macOS Carbon `RegisterEventHotKey` 实现全局唤起、自动聚焦搜索框、`Esc` 隐藏保活、退出释放及快捷键冲突报错（无需辅助功能权限，不增加额外依赖）。

### 阶段 7（后续，不在本轮）

- Claude Code 的 `UserPromptSubmit`。
- Windows 的全局热键。
- 问答模式。
- 常驻进程（只有阶段 1 之后钩子仍不够快时才考虑）。
- ~~`test_import_chatgpt.py` 的时区问题~~（已于 2026-12-23 修复并在 UTC+8 / UTC / UTC-8 三时区验证通过）；3 个依赖模型下载的用例仍视环境跳过。

## 7. 需要先验证的事项

### 7.1 ZCode 钩子输出的键名 —— 已静态确认（2026-12-21）

从 ZCode 本体源码（`/Applications/ZCode.app/Contents/Resources/glm/zcode.cjs`）读出钩子输出的 zod schema 和消费逻辑，无需改正在运行的配置做活体实验：

- 顶层输出 schema 接受：`additionalContext`（含 `additional_context` 别名）、`continue`、`decision`（`"approve"|"block"`）、`hookSpecificOutput`、`reason`、`stopReason`、`suppressOutput`、`systemMessage`。
- `hookSpecificOutput` 按 `hookEventName` 判别；`UserPromptSubmit` 和 `Stop` 的成员都是 `{additionalContext?, hookEventName}`。消费逻辑：事件名不匹配直接报「wrong event name」；匹配则 `additionalContext` 进 `additionalContexts` 注入对话。方案的候选 JSON 第 4 条正确。
- stdout 解析：不以 `{` 开头或 JSON 解析失败 → 静默忽略（天然 fail-open）；schema 校验失败 → 该次钩子失败（可恢复）。未知键会被剥除而非报错。
- 附带确认了 Stop 的继续机制：`{"decision": "block", …}` 触发 `stopShouldContinue`（即 5.1.1 想要的行为），`stopReason`/`reason` 充当说明。

原实验方案（往 ZCode 配置里加探针钩子、观察候选 JSON 的接受情况）不再需要：

```
{"decision": "continue"}
{"continue": true}
{"hookSpecificOutput": {"hookEventName": "Stop", "additionalContext": "..."}}
{"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": "..."}}
```

### 7.2 直接读数据库能省多少

5.0 a 的前提是「绕开 `basic_memory.api.app` 的导入能省约 3 秒」。但服务层（`LinkService`、`SearchService`）自己也可能导入很多。必须在实验分支上实测，且在负载低于 10 时测。

### 7.3 Codex 的真实状态 —— 已活体验证闭合（2026-12-23）

已确认：`codex-cli 0.177.4` 的 `codex exec` 会执行 `~/.codex/hooks.json` 中**已获信任批准**的 `SessionStart`（本机 `~/.codex/config.toml` 的 `[hooks.state]` 仅批准了 `orca-agent-hook`），**不会执行** `codex@basic-memory` 插件缓存目录下自带的 `hooks/session_start.py`（`~/.basic-memory/hooks/runs.json` 无 `codex` 条目）。已通过 `basic-memory hook install --harness codex` 写入用户级 `~/.codex/hooks.json`，但需注意两项实测约束：① 必须在 Codex 交互界面内批准新钩子的 `trusted_hash` 才会被执行；② 最小 `PATH=/usr/bin:/bin` 下裸命令 `basic-memory` 不可见（`hook.py::_owned_hook_groups` 暂未对 Codex 固定绝对路径）。Codex 当前通过已启用的 `basic-memory` MCP 与技能正常读写记忆。

### 7.4 机器负载

本方案的多数实测数字是在负载 38–220 时测的，不能代表钩子的真实性能。阶段 0 的所有实验都要在负载低于 10 时重做。如果用户的机器平时负载就很高（例如常有多个 Electron 应用同时运行），那么 5.0 d 的超时放宽是必需的，5.0 a 的收益也会更明显。

## 8. 风险

| 风险 | 影响 | 对策 |
|---|---|---|
| **钩子在本机持续超时** | 简报永远送不到，后面所有内容优化都是空谈 | 5.0 全部四条都做；`bm hook status` 让超时可见；实测后仍不够快就考虑常驻进程 |
| 5.0 a 改动读数据路径引入 bug | 简报内容错（查不到该查到的） | 新旧两条路径的测试结果逐一比对；云模式不动；保留开关 |
| ZCode Stop 的 `continue` 不可用 | 5.1.1 失效，AI 只靠提示来写 Status | 实验先行；退回「靠简报提示」 |
| `UserPromptSubmit` 钩子太慢 | 每轮对话多等 1–2 秒 | 阶段 4 整体有条件；不满足 2 秒就不做 |
| AI 不按提示写 Status | 简报还是空的 | Status 块是技能的一部分，技能的 description 会在收尾时被匹配到；仍不写就是提示不够强，加示例 |
| Status 块过期（AI 忘了更新） | 下个会话读到旧状态 | 简报里显示 Status 块的写入时间，超过 3 天标「可能过期」 |
| 副本移出后用户想查别的项目 | 要去 Obsidian 查 | 原件本来就在那里；需要时 `bm project add` 临时加回来 |
| 导出项目摘要会覆盖 | `~/basic-memory/项目/` 下的文件被每晚覆盖 | 这些文件本来就是导出的，不该手改；在文件头加一行注释说明 |
| 两套体系继续并行 | AI 仍要往两边写 | 本方案不合并两套，只让 Basic Memory 这边的简报能读到 Obsidian 那边的结论。合并是另一个决策 |
| 放宽超时让会话开头变慢 | 负载高时会话开头多等几秒到几十秒 | 只对 SessionStart 放宽；`Stop` 和 `PreCompact` 不变；超时值按实测定，不预设 |

## 9. 不做什么

- 不做 Obsidian 和 Basic Memory 的双向同步（12-18 已确认独立存储）。
- 不引入向量库或新的检索引擎；搜索质量靠「把噪音移出去」而不是「换更好的检索」。
- 不在本轮做自然语言问答。
- 不在本轮做常驻进程（只有阶段 1 之后钩子仍不够快时才考虑）。
- 不动 Codex 的钩子配置（除非 7.3 发现它没在读写，且用户同意）。
- 不解决机器负载本身（它和 Basic Memory 无关，但用户应该知道它影响了什么）。

## 10. 验收总表

| 目标 | 验收方法 | 通过标准 |
|---|---|---|
| 简报送得到 | 负载 <10 时跑 5 次 `bm hook session-start`，量端到端耗时 | 2 秒内（固定成本）。负载高时的耗时只记录、不设标准，用它定超时值 |
| 超时看得见 | `bm hook status` | 显示最近 5 次的耗时和是否完成 |
| 下个会话知道做到哪 | 开新会话看简报 | 简报里有上一轮的 Status 块（现状/下一步/未定） |
| AI 动手前先查 | 在 ZCode 里发一个和记忆相关的任务 | 钩子日志显示命中；回复引用了记忆（阶段 4 做了才有） |
| 人随时能问 | `bm recall "..."` | 返回的 3–5 条里，本项目的占多数；耗时在阶段 1 之后实测再定标准 |
| 搜索干净 | 重跑 2.2 的 8 组查询 | 本项目占比 ≥ 80% |
| 项目概览最新 | 新会话简报第一栏 | 显示昨天的最新进展 |

## 11. 需要用户决定的事项

1. **副本选 A、B 还是 C**（5.3）。推荐 A。
2. ~~是否同意做阶段 0 的实验~~（7.1 已改为源码静态确认，活体实验不再需要；7.3 仍待做）。
3. **是否同意把 SessionStart 超时放宽**（5.0 d，具体放到多少秒等阶段 1 实测后定）。代价是负载高时会话开头变慢。
4. **Codex 每晚同步任务里加一步导出**（5.4）是否可以，这要改 Obsidian 库的维护规则，不在本仓库。
5. **阶段 1 和 2 是否可以直接开始**。它们不依赖上面的决策，但会改钩子和技能，需要你点头。

## 12. 需要用户知道、但不用决定的事

- **机器负载**：实测期间负载是 38–220（10 核）。这个量级下钩子 9–58 秒，超过 ZCode 给 SessionStart 的 20 秒超时，简报会静默丢失。负载的来源是几个同时运行的图形应用，和 Basic Memory 无关。**阶段 0 的实验要等负载降到 10 以下才能做**，否则测出来的数字不能用来做判断。
- **现在就能做的一件事**：下次开新的 AI 会话前，留意开头有没有「Basic Memory — session context」这段。没有的话就是钩子超时了，不是记忆里没内容。
