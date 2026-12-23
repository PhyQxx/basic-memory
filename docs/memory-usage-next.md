# Basic Memory 下一步开发计划

2026-12-23 · [任务清单与进度](memory-usage-progress.md) · [原始方案](memory-usage-plan.md)

**本轮目标**　用户未主动开启逐轮记录时，ZCode 不再保存回复预览。一次有实质进展的任务结束后，下一次会话仍能读到更新后的状态，并能按问题找到相关决定。

## 交付顺序

| 批次 | 任务 | 预计投入 | 交付物 |
| --- | --- | --- | --- |
| 1 | M01、M02 | 0.5 天 | 默认值修复、回归测试、状态更新前后对照 |
| 2 | M03、M04、M05 | 0.5～1 天 | 三端验收记录、未通过项的复现步骤 |
| 3 | M06 | 确认后约 1 天 | 本项目两篇概览的单向导出、简报展示和回退验证 |

估算以本地客户端可用为前提，不含等待确认和修复新发现问题的时间。第一批可独立合入。第二批可提前准备隔离环境和样例，最终验收要记录实际运行的提交。热键、控制台改动和全量兼容性回归单独排期。

## 第一批 · 修正 ZCode 记录行为

### M01　先补测试，再改默认值

1. 在 [test_hook_command.py](../tests/cli/test_hook_command.py) 中保留一个仅指定主项目的配置。用有效会话 ID 和超过最小长度的回复触发 Stop，断言无搜索、无写入、标准输出为空。先在基线复现失败，避免短回复或缺少会话 ID 让测试误通过。
2. 为已有的创建、追加、截断和异常测试显式开启 `captureTurns`，确保仍能走到各自要验证的分支。用下表覆盖配置合并。
3. 在 [hook.py](../src/basic_memory/cli/commands/hook.py) 的 `load_zcode_settings` 将默认值改为 `False`。保留 `_stop` 对布尔值的严格判断、项目覆盖顺序和独立的 `captureEvents` 设置。既有笔记原样保留。
4. 更新[阶段 2 记录](memory-usage-plan.md)，注明修复提交及验证日期。向需要连续记录的用户说明如何显式开启。

| 全局 `captureTurns` | 项目 `captureTurns` | 有效长回复的预期结果 |
| --- | --- | --- |
| 省略 | 省略 | 不读写会话流水 |
| `false` | 省略 | 不读写会话流水 |
| `true` | 省略 | 首轮创建，同一会话后续追加 |
| `true` | `false` | 当前项目不写入 |
| `false` | `true` | 仅当前项目开启 |
| 字符串 `"true"` | 省略 | 不开启 |

2026-12-23 在临时目录中用 `load_zcode_settings` 逐项读取以上六组配置，并按 Stop 的布尔条件判断。仅第一组偏离预期，两个层级都省略时仍然开启。此检查只验证配置和开关判断，实际读写由回归测试覆盖。

### M02　验证进展能跨会话保留

使用临时 HOME、独立配置和测试项目。预置一条旧会话流水，记录内容校验值。按 [memory-capture 模板](../skills/memory-capture/SKILL.md) 创建带 `thread_id` 的笔记，再以相同线程更新“现状、下一步、未定”。

新会话简报应展示更新后的三行，原线程只有一篇状态笔记，旧流水校验值不变。分别记录谁触发了状态更新、是否需要手动调用技能。手动更新通过只能证明读取路径有效，自动收尾仍需单独验证。

### 检查与回退

先运行最小复现，再扩大到本轮基线测试。本机已有虚拟环境，可直接执行以下命令。

```bash
.venv/bin/python -m pytest tests/cli/test_hook_command.py -k zcode_stop -q --no-cov
.venv/bin/python -m pytest tests/cli/test_hook_command.py tests/hooks tests/cli/test_recall_command.py -q --no-cov --disable-warnings
```

提交前按仓库流程执行 `just fast-check`、`just fast-test tests/cli/test_hook_command.py tests/hooks tests/cli/test_recall_command.py` 和 `just doctor`。若本机缺少 `just`，可按 [justfile](../justfile) 运行对应命令，保留 doctor 的临时目录隔离。记录新增用例结果和跳过项，265 是改动前的通过数。

需要恢复逐轮预览时，在目标项目的 `.zcode/settings.json` 中为 `basicMemory.captureTurns` 显式设置布尔值 `true`。无需清理旧笔记或重建索引。

## 第二批 · 验证客户端实际使用记忆

### M03　区分启动简报和逐条消息检索 —— 已验收通过（2026-12-23）

**2026-12-23 宿主活体 A/B 完成**　在 `zcode-runtime 0.18.3` / `zcode-app-cli 4.1.2-52` 下使用隔离对 A（`/tmp/bm-m03a.jDwj`，三事件）与 B（`/tmp/bm-m03b.vfEW`，仅 SessionStart/Stop）完成因果对照（临时软链接 `~/.zcode/v2` 必要鉴权文件，测后即删）。A 命中臂返回 `M03K-7Q4D`、`温度闭环方案` 与 Status 三行（`user-prompt-submit ok 0.26s`）；B 对照臂回答未收到代号（仅 `session-start ok 0.44s`，无 `user-prompt-submit`）；A 无命中臂返回通用知识（`user-prompt-submit no_hit 0.87s`）；三臂 `stop` 均 `no_hit 0.0s`。详见[进度文档](memory-usage-progress.md)验证记录。

1. 带 `HOME=<A> ZCODE_HOME=<A>/zcode-home` 启动 ZCode（`open` 不透传环境时直接启动其可执行文件），开新会话，等启动简报结束。B 同法。
2. 只带判定词提问：`石英谐振腔怎么处理老化补偿？`。A 的回答应给出代号，B 的回答不应出现代号。
3. 用两库都没有的词（如「托卡马克偏滤器」）在 A 再问一次，确认无追加上下文。
4. 分别记录回答原文、`bm hook status` 与 ZCode 日志、回答是否引用了注入标题。若发生额外工具查询或简报提前包含答案，重新取样。

环境配方（重建时）：`mktemp -d` 两个 HOME；各建 `zcode-home/cli/config.json`（`basicMemory.primaryProject` 指向各自项目）与 `.basic-memory/config.json`（default_project 指向同一路径）；`bm project add <名> <路径> --no-wait` + `bm reindex --full --search -p <名>`；A 执行 `bm hook install --harness zcode`，B 安装后删除 `hooks.events.UserPromptSubmit`。

1. ~~在两个隔离的 ZCode 配置中分别启用和停用 Basic Memory 的 `UserPromptSubmit`，其余配置保持一致。先开启全新会话，等启动简报结束。~~（配置已备，会话待开）
2. 再从外部向两个测试库写入相同的 `decision`，把独特检索词和随机验收代号放在**标题**里。钩子会注入标题，普通正文不会完整送入对话。确认已可检索。（已写入并经 CLI 确认可检索）
3. 开启组应在回答中给出正确代号，关闭组不应知道代号。另用库中不存在的词验证无命中时没有追加上下文。若发生额外工具查询或简报提前包含答案，重新取样。
4. 分开记录命令输出、宿主收到的上下文和最终回答。命中时最多 3 条、600 字符，低负载下记录端到端耗时并与 2 秒目标比较。仅有 `bm hook status` 的 `ok` 时保留“待验收”。（钩子侧耗时已记录：1.26／1.54／0.92 秒）

### M04、M05　验证三端共享

**2026-12-23 磁面核查**　三端插件版本一致（1.1.0）：

| 客户端 | 安装形态 | 钩子入口（实际登记） |
| --- | --- | --- |
| ZCode | `~/.zcode/cli/config.json` 三事件 | SessionStart/Stop 60 秒、UserPromptSubmit 10 秒，命令指向可编辑安装的 `basic-memory` |
| Codex | git marketplace 插件 1.1.0，`~/.codex/basic-memory.json` primaryProject=main | 插件自带 SessionStart 30 秒（`uv run --script`）+ PreCompact 60 秒；是否真的执行仍待活体验证（原方案 7.3） |
| Claude Code | marketplace 插件 `basic-memory@basicmachines-co` 1.1.0（12-18 装） | 插件自带 SessionStart + PreCompact；`~/.claude/settings.json` 仅存 `basicMemory.primaryProject=main` |

**宿主实际执行的 `basic-memory` 是指向本仓库工作区的可编辑安装**（`uv tool` editable → `/Users/peihaoyu/PHY/basic-memory/src`），因此 `cc7e2598` 的 Stop 默认关闭对宿主即刻生效，无需重装。各端新会话首条简报与捕获模板仍待活体验收。

| 检查 | 方法 | 通过条件 |
| --- | --- | --- |
| Codex、Claude Code | 分别核对插件版本、实际钩子入口、模板和新会话首条简报 | 两端各自看到最新状态，能区分插件执行与手动 MCP 查询 |
| 跨端读写 | 在同一隔离项目中由 ZCode 写入一条测试决定，另两端按唯一检索词读取 | 标题、决定内容和对应笔记标识一致 |
| 跨仓库区分 | 准备两条同名任务，分别填写不同的 `repo` 和仓库相对路径 | 给定目标仓库时引用对应任务，记录混淆案例。旧笔记无需批量补标 |

**M05 检索边界（2026-12-23 预检）**　同名任务两条已入 m03a 库（`repo: basic-memory` 对 `src/auth/session.py`，`repo: console` 对 `ui/auth/session.ts`）。`bm recall` 实测：`repo` 字段不参与全文检索，`修复会话超时 console` 整体无命中；正文携带仓库相对路径词汇时可精确区分——`session.ts 超时` 只命中 ui 条、`session.py 超时` 只命中 core 条。跨仓库引用应使用路径词汇而非 repo 名；混淆案例待宿主实验补充。

将结果追加到[进度文档](memory-usage-progress.md)的验证记录，包含日期、提交、客户端版本、测试条件、预期、实测、结论和脱敏证据。失败时按写入、检索、注入、回答四个环节定位，单独登记复现步骤。

## 第三批 · 项目概览（已正式接入，2026-12-23）

**接入状态**　已获用户确认并完成正式接入：Obsidian 共享库 `维护规则.md` 每日同步新增第 4 条（五项导出契约）；`~/.basic-memory/config.json` 已写入 `project_notes` 映射；首次导出与幂等复跑通过；`bm reindex --full --search -p main` 后 `bm hook session-start` 与 Claude Code 活体会话均首栏展示 `## Project overview — exported 2026-12-23`。次日核对夜间归并即可，回退只需删掉映射。

**2026-12-23 设计验证完成**　读取侧已实现合入（提交见进度文档验证记录），导出契约已用参考实现在临时目录逐项验证：

- **读取侧**（本仓库，已合入）：应用配置新增 `project_notes`（`{"<工作目录>": "<项目根下的笔记目录>"}`）；简报首栏新增「Project overview — exported <日期>」，摘要 300 字、进展 500 字（`brief.py` 的 `OVERVIEW_SUMMARY_CHARS`/`OVERVIEW_PROGRESS_CHARS`），导出文件的 frontmatter 来源不入简报。未映射、映射未命中或导出缺失时，简报与现状逐字节一致；命中路径用按 `file_path` 精确读取（`hooks/recall.read_notes_by_paths`），排序不会漏掉导出笔记；云路由项目无导出可读，返回空。
- **导出契约**（夜间任务侧，参考实现验证通过，接入时照此写进维护规则）：
  1. 只写两个文件：`项目/<标识>/项目摘要.md`、`最新进展.md`，frontmatter 带 `type: project-overview`、`source`（来源路径）、`source_checksum`（源正文去 frontmatter 后的 SHA-256）、`exported_at`。
  2. 幂等：源 checksum 与上次导出一致 → 什么都不写（字节稳定，无副本，`exported_at` 不漂移）。
  3. 目标目录里出现非导出文件 → 整体停止并指名文件（手工内容永不被覆盖）。
  4. 任一来源缺失 → 保留上次成功结果，输出提示（不部分导出）。
  5. 单个来源变化 → 只重写该文件。
- **端到端**（临时项目 + 真实二进制）：新会话简报首栏显示「Project overview — exported 2026-12-23」及两段摘录；导出笔记因 `type: project-overview` 不混入 Recent sessions。
- **待确认后接入**：① Obsidian 维护规则按上述契约加导出步骤；② 本项目 `~/.basic-memory/config.json` 加 `"project_notes": {"/Users/peihaoyu/PHY/basic-memory": "项目/basic-memory"}`；③ 次日新会话核对简报内容与最近一次成功归并一致。回退：删掉映射即可（导出文件与原库都保留）。

1. 只导出 `项目/basic-memory/` 下指定的两篇文档，标明来源与更新时间。排除交接、归档及其他项目，避免直接索引 Obsidian 原库。
2. 按工作目录匹配项目，在 [brief.py](../src/basic_memory/hooks/brief.py) 的简报首栏展示摘要和最近进展。沿用原方案的 300 字、500 字上限。没有匹配时沿用现有简报。（已实现）
3. 在临时目录验证重复导出、来源缺失、目标有手工内容和目录不匹配。重复运行不产生副本，来源缺失时保留上次成功结果并提示日期，遇到非导出文件时停止覆盖。（已验证）
4. 获确认并接入后，次日核对简报内容与最近一次成功归并的版本。回退时停用导出和简报映射，保留原库及已生成文件。
