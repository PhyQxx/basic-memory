# Basic Memory 任务清单与进度

更新于 2026-12-23 · 基线 `main@cc7e2598` · [下一步开发计划](memory-usage-next.md) · [原始方案与实验记录](memory-usage-plan.md)

**M01 已修复、M02 已通过 CLI 验证（详见验证记录）。** 剩余的宿主验收是 M03：在 ZCode 新会话里区分启动简报与逐条消息检索，M04、M05 随后。需要连续逐轮记录的用户，在目标项目 `.zcode/settings.json` 的 `basicMemory` 块显式加 `"captureTurns": true`。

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

- [ ] **M03　待验收（钩子侧预检已过，环境已备）**　隔离对 A/B 仅差 `UserPromptSubmit`，两库同名 decision 含判定词与代号 `M03K-7Q4D`。命中/无命中/停用的钩子侧证据已记录，剩余宿主活体实验：区分启动简报与逐条消息检索，按[开发计划](memory-usage-next.md)的步骤与配方执行。
- [ ] **M04　待验收（磁面核查完成）**　三端插件均 1.1.0，钩子入口已核对（Codex 是否真的执行插件钩子仍待活体验证，原方案 7.3）。宿主实际执行的 `basic-memory` 是指向本仓库的可编辑安装，`cc7e2598` 对宿主即刻生效。各端新会话首条简报与捕获模板待记录。
- [ ] **M05　待验收（检索边界已预检）**　同名任务两条已入库：`repo` 字段不参与全文检索，用仓库相对路径词汇可精确区分，repo 名作查询词会整体无命中。跨端写入/读取与混淆案例待宿主实验。

## 后续任务

| 优先级 | 编号 | 状态 | 交付与验收 |
| --- | --- | --- | --- |
| P2 | M06 | 设计已验证，待确认接入 | 阶段 5 仅导出本项目的《项目摘要》和《最新进展》。读取侧已合入（见验证记录）；导出契约已在临时样例验证。待确认后：Obsidian 维护规则加导出步骤 → 本项目 config 加 `project_notes` 映射 → 次日核对简报。回退只需停用映射。 |
| P3 | U01 | 已实现（待装 desktop extra 真机窗口验收） | 阶段 6b 为 macOS 窗口增加可选 `--hotkey`（基于 Carbon `RegisterEventHotKey`，支持唤起、聚焦搜索、`Esc` 隐藏、退出释放与冲突提示）。34 项单测及真机 Carbon 注册/释放冒烟通过；完整 WebView 窗口交互待安装 `basic-memory[desktop]` 后人工验收。 |
| P3 | U02 | 已完成 | 控制台接入页展示最近本地钩子耗时与完成状态（`hooks/runs.py`、`host_status.py`、`/api/ui/hosts`、前端卡片），区分执行成功（`ok`）、无命中（`no_hit`）、失败（`error`）、未完成/可能超时（`unfinished`）和无法判断（`unknown`）。 |
| P3 | U03 | 已完成 | 控制台会话列表与搜索支持按仓库（`repo` / `repository`）筛选，默认保留未标注旧笔记并可单独筛“未标注”；同时针对 M05 预检发现，将 frontmatter `repo`/`repository` 纳入 `SearchService` 全文索引，带仓库名查询可直接区分同名跨仓笔记。 |
| P4 | Q01 | 时区已修复；监视器当前未复现 | 复现并修复 `test_import_chatgpt.py` 8 处时区失败（测试硬编码 UTC 日期 `20250111`/`20250112`，与 `ChatGPTImporter` 本地时区口径冲突），在 UTC+8 / UTC / UTC-8 三时区 12/12 全过；本地 58 项文件监视器测试全部通过（未复现偶发失败）。 |
| P4 | Q02 | 待排期 | 补跑 SQLite、PostgreSQL 全量测试，补测 Windows 窗口、窄屏、Safari 和 Firefox。 |
| P4 | Q03 | 已完成 | 已更新[控制台设计](ui/chatmemo-style-design.md)中的启动令牌鉴权、目录直接/嵌套双计数、来源/目录/仓库筛选、钩子状态与窗口热键语义，并核对[原始方案](memory-usage-plan.md)中过期条目。 |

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

## 更新方式

完成任务后勾选对应项，补一行日期、提交、验证结果和未覆盖范围。宿主验收需记录实际使用的版本与证据，缺少证据时保留“待验收”。后续任务进入本轮时沿用原编号。
