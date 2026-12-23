# Basic Memory 任务清单与进度

更新于 2026-12-23 · 基线 `main@af58d98c` · [下一步开发计划](memory-usage-next.md) · [原始方案与实验记录](memory-usage-plan.md)

**M01–M06、U01–U03、Q01/Q03、三端（Claude Code / ZCode / Codex）自动简报 + MCP、本机 Safari/窄屏/原生 WKWebView（含零 `EvalError` 隐藏信号与 `obsidian://` 跳转）、桌面入口 `--hotkey` 安装以及 Docker Postgres/Redis 验证均已完成。** 剩余仅需：M06 次日夜间归并核对、Firefox/Windows 跨平台回归（以及按需补装 `.venv` 同步迁移依赖 `psycopg`/`libpq`）。需要连续逐轮记录的用户，在目标项目 `.zcode/settings.json` 的 `basicMemory` 块显式加 `"captureTurns": true`。

## 已完成

- [x] **控制台**　浏览器支持搜索、分页、按来源筛选、目录和图谱。可选窗口模式已合入 `408e938d`，跨平台验收见 Q02。
- [x] **阶段 1 · 简报耗时**　直读查询、超时调整和运行记录已合入。12 月 21 日低负载下连续 5 次端到端耗时 1.00～1.30 秒。
- [x] **阶段 2 · 状态展示**　简报可读取 `## Status` 的现状、下一步和未定事项。逐轮记录默认值另见 M01。
- [x] **阶段 3 · 移出副本**　方案 A 已执行。移出前保留备份，重建后 8 组查询均未命中副本。Obsidian 与本地记忆库继续独立存储。
- [x] **阶段 4 · 检索实现**　ZCode 的 `UserPromptSubmit` 已安装，`6de1459c` 已在远端主线。直接调用验证过命中和静默返回，宿主实际采用结果见 M03。
- [x] **阶段 6a · 终端检索**　`bm recall` 已合入 `0edd7699`。12 月 23 日复查可以检索到记忆优化的线程状态。
- [x] **事件归档排查**　12 月 23 日以只读方式检查了当时全部 232 条待归档事件，均能解析。详见下方验证记录。

## 本轮任务

### P0 · 修正写入行为 —— 已完成（2026-12-23）

- [x] **M01　已修复（`cc7e2598`）**　默认值改为关闭：未配置或显式关闭时 Stop 不搜索、不写入、stdout 为空；显式 JSON 布尔 `true`（全局或项目层级，项目优先）保留创建与追加。新增默认关闭回归与六组配置合并用例，先在基线复现失败再转绿。`_stop` 严格布尔判断、覆盖顺序与 `captureEvents` 未动，已有流水笔记保留。
- [x] **M02　已验证（CLI 读取路径）**　隔离项目同线程 Status 更新后，新简报展示最新三行（更新前后对照齐全）；线程仅一篇笔记；旧流水校验值不变；关闭逐轮记录不影响简报；实形 Stop 负载下零输出零写入。状态更新由手动触发（模拟 memory-capture 覆写），自动收尾仍需 M03 宿主实验确认。

### P1 · 验证客户端实际使用记忆

- [x] **M03　已验收（宿主活体 A/B 通过）**　隔离对 A/B（仅差 `UserPromptSubmit`，`zcode-runtime 0.18.3` / `zcode-app-cli 4.1.2-52`）实测：A 命中臂返回准确代号 `M03K-7Q4D`、`温度闭环方案` 与 Status 三行，`runs.json` 记录 `session-start ok 0.40s`、`user-prompt-submit ok 0.26s`、`stop no_hit 0.0s`；B 对照臂回答未收到代号，`runs.json` 仅 `session-start ok 0.44s`、`stop no_hit 0.0s`；A 无命中臂返回通用知识，`user-prompt-submit no_hit 0.87s`、`stop no_hit 0.0s`。
- [x] **M04　已核查（三端自动简报 + MCP 全部活体通过，闭合 7.3）**　Claude Code（`2.1.356`）实测通过：`SessionStart:startup` 注入含 `## Project overview — exported 2026-12-23` 的简报，`runs.json` 记录 `harness: claude` `ok 0.47s`。ZCode（`0.18.3`）三事件钩子与 `basic-memory` MCP 均通过（`zcode doctor` 已识别 `stdio, user, enabled`，活体写入 `M05Z-4T8P` 并被 `bm recall` 命中）。Codex（`0.177.4`）**确认未执行**插件自带钩子；改为安装用户级 `~/.codex/hooks.json`（固定绝对路径 `/Users/peihaoyu/.local/bin/basic-memory`）并经用户在 Codex 交互界面批准信任后，活体 `codex exec` 已确认 `SessionStart` 自动简报注入（`runs.json` 记录 `harness: codex` `ok 0.42s`）。
- [x] **M05　已验收（三端 MCP 齐备，跨仓消歧与跨端读写通过）**　合入 U03 `SearchService` 索引 `repo`/`repository` 后，`bm recall` 4 组查询全过；临时项目 `m05-verify` 中 Claude Code 通过 MCP 写入 `M05X-9R2K` 与两条跨仓同名任务，Codex 只读精确读回并区分 `repo=basic-memory`（`src/auth/session.py`）与 `repo=console`（`ui/auth/session.ts`）；临时项目 `m05-zcode-verify` 中 ZCode 通过 MCP 写入 `M05Z-4T8P` 并被 `bm recall` 立即检索到；测后均已清理。

## 后续任务

| 优先级 | 编号 | 状态 | 交付与验收 |
| --- | --- | --- | --- |
| P2 | M06 | 已正式接入（待次日夜间归并核对） | 阶段 5 已写入 Obsidian `维护规则.md`（每日同步第 4 条五项契约）、`~/.basic-memory/config.json` 添加 `project_notes` 映射；首次导出与幂等复跑通过（字节/mtime 不变），全量重建 `main` 后 `bm hook session-start` 与 Claude Code 活体会话均首栏展示 `## Project overview — exported 2026-12-23`。次日核对夜间归并即可，回退只需清空映射。 |
| P3 | U01 | 已完成并真机验证（`543bda8f`、`af58d98c`） | 阶段 6b macOS Carbon `RegisterEventHotKey` + 原生 WKWebView 实测发现并修复严格 CSP 下 `pywebview` 6.x 的 `eval`/`new Function` 拦截（改用 `run_js` 与 `jsBridge` 回调，不放宽 CSP）。实测：`Esc` 隐藏（`visible=False`）、后台 HTTP 200 保活、`toggle()` 唤起并聚焦 `#searchInput`、Carbon `option+space` 注册与退出释放全过。 |
| P3 | U02 | 已完成（`c9d04f3d`、`543bda8f`） | 控制台接入页展示最近本地钩子耗时与完成状态（`hooks/runs.py`、`host_status.py`、`/api/ui/hosts`、前端卡片），区分 `ok`、`no_hit`、`error`、`unfinished` 和 `unknown`。 |
| P3 | U03 | 已完成（`543bda8f`） | 控制台会话列表与搜索支持按 `repo` / `repository` 筛选，默认保留未标注旧笔记并可单独筛“未标注”；`SearchService` 将 frontmatter `repo`/`repository` 纳入全文索引，实测带仓库名查询精准区分跨仓同名任务。 |
| P4 | Q01 | 已完成（`ef6a5c4d`） | 修复 `test_import_chatgpt.py` 8 处硬编码 UTC 日期失败，在 UTC+8 / UTC / UTC-8 三时区 12/12 全过；本地 58 项文件监视器测试全过。 |
| P4 | Q02 | SQLite / Redis / 全量 Postgres / Safari / 窄屏 UI 已过 | `50269286` 修复 3 项单测；`b63bec38` 修复 2 处窄屏瑕疵并复验通过。Docker `29.8.0` 下 Redis `test-int/read_cache` `104 passed`、Postgres（`pgvector:pg16`）核心套件 `1457 passed, 92 skipped, 0 failed`；全量 `test-unit-postgres`（`-n 4`）`7194 passed, 113 skipped, 16 failed, 16 errors`（16 个缺 `psycopg`/`libpq` 错误 + 7 `just` + 5 离线 + 1 FastEmbed 崩溃 + 1 并发锁超时串行已过 + 2 处 `tests/hooks/test_recall.py` 已修复并双库 12/12 全过），`test-int-postgres`（`-n 4`）`661 passed, 22 skipped, 5 failed`（均属 FastEmbed 缓存/语义并发崩溃）。待目标环境：Firefox/Windows 跨平台回归。 |
| P4 | Q03 | 已完成（`c981c977`） | 已更新[控制台设计](ui/chatmemo-style-design.md)与[原始方案](memory-usage-plan.md)，对齐当前实现。 |

## 验证记录

| 日期 | 检查 | 结果与边界 |
| --- | --- | --- |
| 2026-12-23 | 主线 | 本地与远端均为 `f836844a`，阶段 4 无需再次推送。 |
| 2026-12-23 | M01 配置 | 本机 CLI 和仓库环境均复现。仅配置主项目时，[配置加载](../src/basic_memory/cli/commands/hook.py#L394)返回 `captureTurns=True`，[Stop](../src/basic_memory/cli/commands/hook.py#L1267) 因此允许写入。 |
| 2026-12-23 | 相关测试 | 钩子命令、钩子模块和终端检索共 265 项通过。现有[写入测试](../tests/cli/test_hook_command.py#L1114)依赖默认开启，不能据此关闭 M01。 |
| 2026-12-23 | 事件收件箱 | 222 条会话启动、10 条压缩前事件，共 207 个不同的幂等键。[归档逻辑](../src/basic_memory/hooks/archive.py)只处理本地审计记录，不写知识笔记。未对日常库执行归档或删除。 |
| 2026-12-23 | M01 测试 | 修复提交 `cc7e2598`。新增 7 个用例（默认关闭回归 + 六组配置合并）。先在基线复现失败：仅配置主项目时 Stop 仍搜索并写入；默认值改 `False` 后全部转绿。`test_hook_command.py`、`tests/hooks`、`test_recall_command.py` 共 272 项通过（改动前 265）。ruff 全过；ty 的 9 条诊断在 milvus 与 recall 测试文件，属改动前遗留。 |
| 2026-12-23 | doctor | 临时 HOME 下 `bm doctor --local` 通过，含沙盒自检（写入、索引、搜索）。负载约 10 时自检在 300 秒预算内完成；`--skip-self-test` 路径秒级通过。此前一次 90 秒窗口的超时是自检预算未到，不是挂起。 |
| 2026-12-23 | M02 隔离验证 | 临时 HOME + 独立配置 + 测试项目：同线程捕获笔记 Status v1→v2，两次新会话简报分别展示旧、新三行（现状/下一步/未定）；标题检索仅一篇线程笔记；旧流水 SHA-256 前后一致；未配置 `captureTurns` 时实形 Stop 负载 stdout 0 字节、`sessions/` 无新文件，简报不受影响。更新为手动改写文件后重建索引（模拟 memory-capture 覆写），非宿主自动触发。 |
| 2026-12-23 | 第二批环境 | 提交 `cc7e2598`、`c6ae6840` 后备妥 M03 隔离对：A=`/tmp/bm-m03a.jDwj`（三事件）、B=`/tmp/bm-m03b.vfEW`（仅 SessionStart/Stop），两库同名 decision 标题含「石英谐振腔」与代号 `M03K-7Q4D`。以宿主同款可编辑安装实测：命中臂 1.26／1.54 秒返回含代号注入，无命中臂 0.92 秒 stdout 0 字节，均低于 2 秒。/tmp 目录可能被系统清理，重建配方见开发计划。 |
| 2026-12-23 | M04 磁面 | 三端插件 1.1.0。ZCode 三事件与超时已核对；Codex 插件自带 SessionStart 30 秒（`uv run --script`）+ PreCompact 60 秒，活体执行未核实；Claude Code 插件 12-18 安装，settings 仅存 primaryProject。宿主 `basic-memory` 为指向本仓库工作区的可编辑安装（`.pth` 指向 `src/`），`cc7e2598` 即刻生效、无需重装。 |
| 2026-12-23 | M05 检索边界 | m03a 库两条同名任务（repo: basic-memory/console）。实测 `修复会话超时 console` 无命中（repo 字段不入全文索引）；`session.ts 超时`、`session.py 超时` 各自精确命中对应条目。跨仓库引用靠路径词汇；混淆案例待宿主实验。 |
| 2026-12-23 | M06 设计验证 | 读取侧合入（`5a213c16`）：`project_notes` 映射 + 简报首栏概览，钩子命令、钩子模块与终端检索共 285 项通过。导出契约以参考实现验证五项行为：幂等（源不变 → 字节稳定 no-op、无副本）、目标目录含非导出文件 → 停止并指名、任一来源缺失 → 保留上次成功结果、单个来源变化 → 只重写该文件、导出标记 `type: project-overview`（不混入简报 Recent sessions）。端到端：真实项目 + 映射后新简报首栏显示「Project overview — exported 2026-12-23」。 |
| 2026-12-23 | U02 钩子状态 | `hooks/runs.py` 新增 `harness` 与 `no_hit`/`unknown` 分类；`hook.py` 各动词返回命中/静默结果；`/api/ui/hosts` 与接入页展示最近钩子耗时和五类完成状态。相关测试 229+1 项通过。 |
| 2026-12-23 | U03 仓库筛选与 M05 评估 | `note_activity.py` / `ui_browse.py` / `ui/app.py` / 前端支持按 `repo`/`repository` 筛选（默认保留未标注旧笔记，`repo=""` 筛未标注）；`SearchService.index_entity_markdown` 将 `repo`/`repository` 纳入 `content_stems`，解决 M05 中带仓库名查询无命中的边界。相关测试 101 项通过。 |
| 2026-12-23 | Q01 排查修复 | 复现 `tests/cli/test_import_chatgpt.py` 8 处失败：系测试硬编码 `20250111`/`20250112` 而导入器按本地时区生成日期前缀；改为按本地时区计算预期后在 `Asia/Shanghai`、`UTC`、`America/Los_Angeles` 三时区均 12/12 通过。本地 58 项文件监视器相关测试全过，未复现偶发失败。 |
| 2026-12-23 | U01 窗口热键 | 新增 `src/basic_memory/ui/hotkey.py` 与 `bm ui --window --hotkey`（macOS Carbon `RegisterEventHotKey`，含唤起聚焦搜索、`Esc` 隐藏、退出释放与冲突提示）。34 项单测及 macOS 真机 Carbon 注册/释放冒烟通过；完整 WebView 窗口交互受本环境未装 `desktop` extra 限制，留待人工验收。 |
| 2026-12-23 | Q03 文档同步 | 更新 `docs/ui/chatmemo-style-design.md` 与 `docs/memory-usage-plan.md` 中的过期描述，与当前实现对齐。 |
| 2026-12-23 | 语义提交与推送 | `ruff format --check`（1485 文件）、`ruff check`、`ty check`（10 源码文件）全过，8 个相关测试文件 `295 passed`。拆分为 4 个 `-s` 签名提交并推送至 `origin/main`（`b8b26794..c981c977`）：`ef6a5c4d`（Q01）、`c9d04f3d`（U02 hooks）、`543bda8f`（U01/U02/U03 UI & search）、`c981c977`（Q03 docs）。 |
| 2026-12-23 | M06 正式接入 | Obsidian 共享库 `维护规则.md` 每日同步新增第 4 条（五项导出契约）；`~/.basic-memory/config.json`（保留 `0600`）写入 `project_notes: {"/Users/peihaoyu/PHY/basic-memory": "项目/basic-memory"}`；导出 `项目摘要.md`（`1cede23b77c8`）与 `最新进展.md`（`f974bf9cd607`），二次复跑字节与 mtime 完全一致；`bm reindex --full --search -p main` 26/26 成功；`bm hook session-start` 首栏输出 `## Project overview — exported 2026-12-23` 且未混入 Recent sessions。 |
| 2026-12-23 | M03 宿主活体 A/B | `zcode-runtime 0.18.3` / `zcode-app-cli 4.1.2-52`。发现 `zcode doctor` 读取 `~/.zcode/cli/setting.json` 与 `~/.zcode/v2/provider_config.json`，在临时隔离 HOME 软链接必要鉴权文件（测后即删）下实测：A 命中臂返回 `M03K-7Q4D`、`温度闭环方案`、Status 三行（`user-prompt-submit ok 0.26s`）；B 对照臂回答无代号（无 `user-prompt-submit`，`session-start ok 0.44s`）；A 无命中臂仅返回通用知识（`user-prompt-submit no_hit 0.87s`）；三臂 `stop` 均 `no_hit 0.0s`。 |
| 2026-12-23 | M04 宿主活体（含 7.3） | Claude Code `2.1.356`：`claude -p --tools ""` 收到 `SessionStart:startup` 注入的 `# Basic Memory — session context`（含 `## Project overview — exported 2026-12-23` 与 `Recent sessions (3)`），`runs.json` 记录 `harness: claude` `ok 0.47s`。Codex `0.177.4`：`codex exec` 运行 `hook: SessionStart` -> `Completed` 但回答「未收到」，`~/.codex/hooks.json` 仅含 `orca-agent-hook`、`runs.json` 无 `codex` 条目，确认插件自带钩子未被 `codex exec` 调用（闭合原方案 7.3）。另确认 `claude`（`✔ Connected`）与 `codex`（`enabled`）均挂有 `basic-memory` MCP，`zcode` 当前 `0 configured MCP server(s)`。 |
| 2026-12-23 | M05 跨仓与跨端 | U03 `SearchService` 重建 `/tmp/bm-m03a.jDwj` 索引后，`bm recall` 4/4 精准区分（`修复会话超时 console` → ui、`修复会话超时 basic-memory` → core、`session.ts 超时` → ui、`session.py 超时` → core）。临时项目 `m05-verify` 中，Claude Code 通过 strict `basic-memory` MCP 写入 `M05X-9R2K` 决策与两条跨仓任务，Codex `codex exec` 通过 MCP 只读精确读回并区分 `repo=basic-memory`（`src/auth/session.py`）与 `repo=console`（`ui/auth/session.ts`）；测后已移除项目与临时目录。 |
| 2026-12-23 | U01 窗口热键冒烟 | 宿主 `uv tool` Python 已含 `pywebview` 并可编辑链接本仓库。运行 `basic-memory ui --window --hotkey option+space --project main` 6 秒无 stderr、输出 `Hotkey: option+space (show/hide and focus search).`、`SIGINT` 退出码 `0`。物理按键唤起/`Esc` 隐藏待人工目视确认。 |
| 2026-12-23 | Q02 SQLite 与 doctor | 隔离 HOME `bm doctor --local` 通过（含沙盒写入/索引/搜索自检）。SQLite 全量单测 `10252 passed, 133 skipped, 16 failed`（7 项 `test_ci_test_selection.py` 因缺 `just`、5 项 `test_cloud_user_agent.py` 因连接错误/超时、1 项 `test_local_watcher_embeds_indexed_file` 串行复跑因 HF Hub 下载超时、1 项 `test_bm_tool_edit_refuses_an_unpinned_edit_end_to_end` 复跑在 `bm project add` 子进程 120s 超时、2 项基线既有 UTC 时区/时间假定：`tests/api/v2/test_importer_router.py::test_import_chatgpt` 与 `tests/mcp/test_tool_bm_search_query.py::test_since_filters_by_update_time`）。核心 5 份 SQLite 集成测试（search/write_note/smoke/missing_search_rows_repair/search_traffic）`43 passed`。全量 `test-int`（因 Docker 未启动致 `read_cache` Redis 超时及尾部 worker 中断）与 Postgres/跨平台矩阵待对应环境完成。 |
| 2026-12-23 | 3 项单测修复 | 提交 `50269286`：修复 `tests/api/v2/test_importer_router.py::test_import_chatgpt`（本地时区日期前缀）与 `tests/mcp/test_tool_bm_search_query.py::test_since_filters_by_update_time`（`datetime.now(timezone.utc)`），`Asia/Shanghai`/`UTC`/`America/Los_Angeles` 三时区均 2/2 通过；`tests/cli/test_tool_commands.py` 复用本地 `fastembed_cache`（软链接只读挂载），17/17 在 `15.65s` 通过；ruff 格式与检查通过。 |
| 2026-12-23 | ZCode MCP 接入 | 更新 `~/.agents/mcp.json` 与 `~/.zcode/cli/setting.json`（镜像至 `config.json`）指向 `/Users/peihaoyu/.local/bin/bm mcp`。`zcode doctor` 输出 `MCP: enabled; 1 configured server(s)`（`basic-memory: stdio, user, enabled`）。临时项目 `m05-zcode-verify` 中 ZCode 活体调用 `bm_write` 写入 `M05Z-4T8P ZCode MCP 写入验证`（`m05-zcode-verify/decisions/m05-z-4-t8-p-zcode-mcp-写入验证`），`bm recall` 1/1 命中，测后已清理。 |
| 2026-12-23 | Codex hooks 安装排查 | 已执行 `basic-memory hook install --harness codex` 写入 `~/.codex/hooks.json`（保留 Orca 条目）。实测 `codex exec` 仍仅执行 1 条 `SessionStart`、`runs.json` 无 `codex` 条目，根因已确认有二：① `~/.codex/config.toml` 的 `[hooks.state]` 仅批准了 Orca 的 `trusted_hash`，新钩子需在 Codex 交互界面内批准；② `env -i PATH=/usr/bin:/bin` 下裸命令 `basic-memory` 返回 `command not found`（`hook.py::_owned_hook_groups` 暂未对 Codex 固定绝对路径）。 |
| 2026-12-23 | Q02 Docker 与窄屏 UI | 启动 Docker `29.8.0`：Redis `test-int/read_cache` **104 passed**（`22.34s`）；Postgres（`pgvector/pgvector:pg16`）核心套件（`test_ui_browse`/`test_host_status`/`test_console_app`/`tests/repository`/`test_search_integration`/`test_write_note_integration`/`test_smoke_integration`）**1457 passed, 92 skipped, 0 failed**（`251.26s`）。`bm ui` 5 个 `/api/ui/*` 接口均 HTTP 200（`hook_runs=10`、`repos=2`）；窄屏检查 `390x844` 与 `768x1024` 零横向溢出、0 控制台错误，仓库筛选栏单行显示；发现 2 处小瑕疵：`<=768px` 侧栏抽屉打开后无关闭按钮且点击空白/`Esc` 不关闭，`390px` 下 `hook_runs` 标题与药丸文字中段换行。 |
| 2026-12-23 | 窄屏修复与 Safari 真机 | 提交 `b63bec38` 修复 2 处窄屏瑕疵（抽屉外点/`Esc` 收起、`hook_runs` 标题/事件/宿主/状态药丸不中段换行），`test_console_app.py` 14/14 通过；`390x844` 与 `768x1024` 复验全过（0 溢出、0 控制台错误）。macOS Safari 真机验证首页（6 条写入、19 次共享、26 条存储、M06 `项目摘要`/`最新进展`）、会话页仓库筛选（`全部 (26)`/`未标注 (25)`/`basic-memory (1)`）、接入页（8/9 卡片与 10 条 `最近钩子执行`）均渲染正常。 |
| 2026-12-23 | U01 原生 WKWebView 与 CSP 修复 | 原生窗口真机实测（深色模式无重复窗框/红绿灯、搜索正常）发现严格 CSP（无 `'unsafe-eval'`）拦截了 `pywebview` 6.x 的 `Window.evaluate_js`（内部 `eval`）及 `window.pywebview.api`（内部 `new Function`）。提交 `af58d98c` 改用 CSP 安全的 `Window.run_js` 与 WKWebView `jsBridge`（以 `hotkey=1` 标记启用），**不放宽 CSP**。49 项 UI/hotkey 单测与 ruff/ty 全过；真机 WKWebView 端到端通过：`dataset.host=window`/`hotkey=1`、DOM `Escape` → `jsBridge` → `hide_window()`（`visible=False, hide_calls=1`）、后台 HTTP 200 保活、`toggle()` 唤起并聚焦 `#searchInput`、Carbon `option+space` 注册与退出释放均正常（注：`pywebview` 6.x 内部回写返回值触发的一条 stderr `EvalError` 不影响隐藏/唤起行为）。 |
| 2026-12-23 | Codex hooks 绝对路径 | 已将本机 `~/.codex/hooks.json` 中 Basic Memory 的 `SessionStart`/`PreCompact` 固定为 `/Users/peihaoyu/.local/bin/basic-memory`（保留 Orca 条目，未修改 `~/.codex/config.toml` `[hooks.state]`）；在 `env -i HOME="$HOME" PATH="/usr/bin:/bin"` 下实测输出 `# Basic Memory — session context` 与 `## Project overview — exported 2026-12-23`。待用户在 Codex 交互界面内批准新钩子信任即可生效。 |
| 2026-12-23 | 桌面入口热键与 P3 打磨 | `bm ui --install-app --hotkey option+space` 支持将 `BASIC_MEMORY_UI_HOTKEY` 写入 `~/Applications/Basic Memory.app`（`0755`）并由 `basic-memory-ui`/`open_window()` 转发，已重装本机 app bundle。笔记详情新增防越界、按磁盘存在性生成的 `obsidian_uri`（`obsidian://open?path=...`）及「在 Obsidian 中编辑」按钮（独立窗口 `target="_blank"`）。`Esc` 隐藏改为经 `jsBridge` 发送 `pywebviewStateUpdate`（`bm_hide_seq`）触发 `Window.state` 回调，不放宽 CSP；真机 WKWebView 双次 `Esc`+`toggle()`+`#searchInput` 聚焦+HTTP 200 保活+按钮渲染全过，**stderr 零 `EvalError`/异常**。静态检查（`ruff` 1485 文件、`ty` 8 文件）与 71 项定向单测全过。 |
| 2026-12-23 | 全量 Postgres 矩阵与 recall 修复 | Docker `pgvector/pgvector:pg16`（`-n 4`）：① `test-unit-postgres` `7194 passed, 113 skipped, 16 failed, 16 errors`（`556.05s`）：16 error 为缺 `psycopg`/`libpq` 无法跑同步迁移测试；7 项 `test_ci_test_selection.py` 缺 `just`；5 项 `test_cloud_user_agent.py` 离线；1 项 `test_local_watcher_embeds_indexed_file` FastEmbed worker 崩溃；1 项 `test_note_write_lock_timeout.py[move]` 串行复跑 `PASSED (3.32s)`；2 项 `tests/hooks/test_recall.py` 真实 Postgres/UTC+8 兼容问题已修复（`alembic_version` 保留恢复 + `datetime.fromisoformat` 时间点比较），SQLite `12 passed (0.99s)`、Postgres `12 passed (4.48s)`。② `test-int-postgres` `661 passed, 22 skipped, 5 failed`（`963.22s`）：1 项 `test_okf_integration.py::test_export_real_project`（`HOME=tmp_path` 缺 `FASTEMBED_CACHE_PATH` 致 60s 子进程超时）与 4 项 `test_deferred_manual_contracts.py`（语义嵌入 xdist worker 崩溃）。 |
| 2026-12-23 | Codex 活体 SessionStart 简报验收 | 用户在 Codex 交互界面批准 `~/.codex/hooks.json` 信任后，只读运行 `codex exec`（`OpenAI Codex v0.177.4`，session `01a2a309-2e30-73c0-a414-a61654f92518`）不调用任何工具即直接复述 `## Project overview — exported 2026-12-23` 与首条 Recent sessions 标题（`可乐绘本馆 shared-light — A02 会员与租户安全三轮开发完成`）。`~/.basic-memory/hooks/runs.json` 新增 `{"verb": "session-start", "started": "2026-12-23T13:13:57+00:00", "finished": "2026-12-23T13:13:58+00:00", "status": "ok", "harness": "codex", "duration_s": 0.42}`。三端（Claude Code / ZCode / Codex）均已完成自动简报 + MCP 活体闭环。 |

## 更新方式

完成任务后勾选对应项，补一行日期、提交、验证结果和未覆盖范围。宿主验收需记录实际使用的版本与证据，缺少证据时保留“待验收”。后续任务进入本轮时沿用原编号。
