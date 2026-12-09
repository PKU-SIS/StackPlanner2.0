# 报告体验调查工作目录（2026-12-02）

本目录记录本次独立 checkout 的页面体验和问题定位。2026-12-02 的基线阶段只调查，没有修改产品代码；2026-12-04 的页面修复与复测单独记录。运行中的实例属于本 checkout，页面为 `http://123.59.6.243:2127`，原调查会话为 `e3a4520f-ec82-4a92-9944-24ff8388fdda`。本目录不保存凭据或整篇报告。

四轮角色轨迹、页面显示与正文质量的集中检查见 [FOUR_TURN_REVIEW.md](FOUR_TURN_REVIEW.md)。
下一阶段多轮改稿和复杂任务的固定场景、判定方法及预期产物见 [MULTITURN_TEST_DESIGN.md](MULTITURN_TEST_DESIGN.md)；该文件是待执行设计。
2026-12-02 追加的第 5、6 轮与五类复杂任务真实试次见 [ACTIVE_TRIALS.md](ACTIVE_TRIALS.md)；其中新检索两轮均有未交付失败，需按原始记录阅读。
复杂任务每轮 subagent 轨迹、硬性错误和报告质量的分项分析见 [COMPLEX_RESULTS_ANALYSIS.md](COMPLEX_RESULTS_ANALYSIS.md)。
H-01/H-02/H-03 的修改顺序、取证要求与验收条件见 [HARD_EXECUTION_FIX_SPEC.md](HARD_EXECUTION_FIX_SPEC.md)；该 spec 已部分实施，尚未全部验收。
跨全部实测轮次的硬性失败、UI 与报告质量问题清单见 [ISSUE_INVENTORY.md](ISSUE_INVENTORY.md)。
2026-12-04 的页面修复、四轮真实多轮回归和剩余验证边界见 [UI_FIX_RESULT_20261204.md](UI_FIX_RESULT_20261204.md)。
2026-12-04 新会话从零生成报告的首轮页面复测见 [FRESH_FIRST_TURN_UI_20261204.md](FRESH_FIRST_TURN_UI_20261204.md)：实际保存 57 个文件，默认聊天只显示一张折叠文件卡。
2026-12-05 的 H-01 复测、复杂任务新拒绝及简单引用试次见 [H01_FOLLOWUP_20261205.md](H01_FOLLOWUP_20261205.md)；当前鲁棒性判断与代码定位见 [ROBUSTNESS_REVIEW_20261206.md](ROBUSTNESS_REVIEW_20261206.md)。逐字 Query 和原始 run 索引集中在 [FIXED_QUERIES.md](FIXED_QUERIES.md)。
2026-12-06 的本地测试盘点、同题修前修后对照及实际正文核查见 [LOCAL_TEST_BASELINE_AND_RETEST_20261206.md](LOCAL_TEST_BASELINE_AND_RETEST_20261206.md)。
五项固定场景的执行率、报告质量、失败轨迹及修后对照见 [FIVE_CASE_ITERATION_20261206.md](FIVE_CASE_ITERATION_20261206.md)。

2026-12-06 按用户要求清理了本目录的截图、独立输入文件、JSON、补丁和重复导入的快照目录，仅保留顶层 Markdown。文中的“附件已清理”表示原本链接的本地副本已删除；运行会话、报告版本和失败候选仍在本 checkout 的 `backend/.deer-flow/`，可通过文中会话 ID 在网页查看。历史阶段的“未修复”表述按当时日期阅读，后续修复状态以对应复测文档为准。

## 已核实的现象

### 1. “已编辑 47 个文件，+16014/-0”

- 这组数字对应**首轮从零生成**报告的 run `4f0e4f01-fc3d-4f4f-a004-7224b0411784`，不是后续的第一次改稿。该轮变更摘要为 `created=47, modified=0, deleted=0, additions=16014, deletions=0, truncated=true`。
- 47 个文件按路径分为 `outputs/report/current.json` 1 个、`outputs/report/r1/` 42 个、`outputs/sp/outline/` 2 个、`outputs/sp/research_observation/` 2 个。文件计数包含章节草稿、组装稿、终稿、材料和运行记录；`+16014` 是这些**保存文件**的行数总和，不能当作正文改了 16014 行。
- 后续 r2 的 run `a0d322ef-a400-4e19-8d65-170a598e0cea` 摘要为 `created=152, modified=1, additions=43088, deletions=1`。其中许多是新版本保存的副本，不能用创建文件数衡量改稿范围。
- 页面上的问题可以复现：首轮文件列表直接铺在聊天消息下，标签写“已编辑 47 个文件”，让人误以为模型改写了 47 处。见下方 BUG-01。

### 2. 终稿是否完全一样

以下对比的是各轮**原生交付终稿**，相对路径均在本 checkout 的 `backend/.deer-flow/users/f5878b5e-988b-44da-868b-06aa4abafe14/threads/e3a4520f-ec82-4a92-9944-24ff8388fdda/user-data/outputs/report/` 下。SHA-256 是报告文件原始字节的校验值。该目录是本实例的本地运行数据，不属于 Git 源码。

| 版本 | 原生终稿 | 字节数 | SHA-256 | 相对上一版的按行差异 |
| --- | --- | ---: | --- | --- |
| r1 | `r1/final/report-1.md` | 45,947 | `056722eaa4136aa7c3e755203f94b0b72e396d4ea98593d076a11316ecb9a92a` | 首轮生成 |
| r2 | `r2/final/report-2.md` | 47,888 | `509b14b467c9c720104ba29cb652c02d7a590acf445ead2ef6a22fed37aa60d8` | 插入【迁移演练建议】一段 |
| r3 | `r3/final/report-3.md` | 48,427 | `4133be62e72582413d30f54311f8b3f492effe70177b9cff8c78d76d690ff99b` | 插入【交接复核建议】一段 |
| r4 | `r4/final/report-4.md` | 48,254 | `67c1f59adaaea755a00ad87eecb5b7067feb15e46d792cc9392cf52fe24c264b` | 替换【迁移演练建议】一段 |

按行逐一比较时，r1→r2 和 r2→r3 各只有一个插入块，r3→r4 只有一个替换块；其它行保持相同。这解释了为什么通读会觉得几份报告几乎一样，但它们的原生终稿并非完全一致。r4 的原始请求是把【迁移演练建议】整段精简替换为三条建议，并保留【交接复核建议】和此前正文；此处只记录实际 diff，完整质量验收另行进行。

**用户上传文件复核（2026-12-02）**：checkout 根目录中的 `report-1.md` 和 `report-2.md` 分别与上表 r1、r2 原生终稿逐字节一致。两份上传文件分别为 45,947 和 47,888 字节，SHA 与上表相同；`cmp` 判定不相同。按行比较，264 行变成 266 行，唯一差异是在第 175 行插入【迁移演练建议】自然段和一个空行，原有正文行未发生替换或删除。该结论只证明两份文件有局部改动；改动是否完全符合当轮 query 还要结合原始要求判断。

### 3. turns 3、4 的“工作区变更”是否完全相同

2026-12-02 在浏览器重新打开会话后核对了两个消息卡，并以各自 run ID 读取工作区变更接口：

| 轮次 | run ID | 展开后的文件数 | 保存文件行数增减 | 该轮专属路径 |
| --- | --- | ---: | --- | --- |
| turn 3 | `a7f13b50-c80b-4aa1-b734-5aa2f00eaf19` | 124（新建 122、修改 2） | `+33269/-3` | `report_dialogue/turns/t0003/`、`report/r3/` |
| turn 4 | `95ff8972-e698-4611-8a48-18c80bba08e9` | 140（新建 138、修改 2） | `+36722/-3` | `report_dialogue/turns/t0004/`、`report/r4/` |

两轮接口响应的摘要、完整文件数组和路径集合都不相同；页面展开“View changes”后，顶部数字及列表路径也不同。**折叠卡片的文案则逐字相同**，两轮均为 `Report files / View changes / Open to view the saved report files.`。这是 `workspace-change-badge.tsx` 第 49–69、96–101 行按报告路径统一渲染的结果。展开列表仍有大量相似的整版副本和材料，所以很难一眼看出局部正文实际改了哪里。后端 `workspace_changes/recorder.py` 第 64 行起记录的是运行前后工作区快照差异；它呈现的是保存文件变化，不等于相邻报告正文的编辑差异。历史消息通过 `frontend/src/core/threads/hooks.ts` 第 276–291 行保留各自 run ID，`message-list.tsx` 第 831 行附近传给卡片，查询 key 也含 run ID；本次未见 turn 4 错绑到 turn 3 的证据。

每个后续版本目录还保留历史终稿副本。例如 `r4/final/report-1.md` 与 r1 终稿 SHA 完全相同；如果三次下载的文件名都为 `report-1.md`，看到完全相同的正文就符合该存储结构。此前通过页面分别点击 `report-1.md` 至 `report-4.md` 的四张终稿卡并核对下载 SHA，下载结果分别对应上表。**用户自己电脑上的三份文件尚未取得，因此不能断言实际下载了哪张卡。**

用户可在浏览器下载列表中查看三次下载的文件名；若电脑可运行终端，在下载目录执行 `sha256sum report-*.md`，将结果与上表对照。Windows PowerShell 可对单个文件执行 `Get-FileHash .\report-1.md -Algorithm SHA256`。刷新会话后，页面上方当前版本为 4；需要最新稿时选择 `report-4.md` 的下载卡。

## 问题定位

| 编号 | 状态 | 复现与影响 | 代码位置 | 当前判断 |
| --- | --- | --- | --- | --- |
| BUG-01 | 已复现，未修复 | 首轮报告交付后，消息下铺开 47 条文件明细并显示 `+16014/-0`，把保存文件的规模表现成“已编辑” | `frontend/src/components/workspace/changes/workspace-change-badge.tsx` 第 49–53、65–69、81–85、103–109 行；挂载于 `messages/message-list-item.tsx` 第 455–460 行 | `compactReport` 仅接受 `outputs/report/` 与 `outputs/report_dialogue/` 路径。该轮还有 `outputs/sp/outline/` 和 `outputs/sp/research_observation/`，所以整轮不折叠。需要在修复时保留真正混合代码修改的普通预览。 |
| UX-02 | 已观察，未修复 | 页面同时保留历史终稿卡，上方只写“当前版本 4”，用户容易选到旧稿；顶部交付状态没有指出终稿文件 | `frontend/src/components/workspace/report-dialogue.tsx` 第 41–45 行；`report-status.tsx` 第 51–85 行 | 页面状态投影知道版本及交付状态，但终稿入口和历史卡之间的关系不够清楚；下载按钮本身在本次四卡检查中均指向各自对应的文件。 |
| UX-03 | 待进一步核实 | 子任务卡和最终交付卡是否在同一轮重复显示相同终稿 | `frontend/src/components/workspace/messages/message-list.tsx` 第 346 行附近；`subtask-card.tsx` 第 69–70 行 | 代码已有 `presentedReportPaths` 去重和折叠子任务卡的过滤，不能仅凭页面有多张历史卡就判定同轮重复。 |
| UX-04 | 待进一步核实 | 局部改稿时是否仍显示整篇 Writer 写作进度、失败或取消状态是否清楚 | `frontend/src/components/workspace/` 的报告进度及状态组件 | 需结合明确的运行中、失败和取消场景保留页面证据；本记录不把未核实项写成已确认 bug。 |
| UX-05 | 已复现，未修复 | turns 3、4 的折叠工作区卡逐字相同；展开后虽有不同数字和路径，仍以整版文件副本为主，用户难以看到真实改稿范围 | `frontend/src/components/workspace/changes/workspace-change-badge.tsx` 第 49–69、96–101 行；`workspace-change-panel.tsx` 第 47–90 行 | 属于展示信息不足，未发现两轮工作区数据相同或 run ID 错绑。修复时应区分保存文件摘要与正文修改摘要。 |

## 复现入口与后续核查

1. 打开本实例的上述会话，查看首轮报告交付消息底部的“已编辑 47 个文件 / 查看更改”，可见完整文件列表。
2. 查看会话上方 `Current version 4`，再向上查看历史 `report-1.md`、`report-2.md`、`report-3.md`、`report-4.md` 卡。文件名里的数字是终稿版本，不是同一个最新文件的四次别名。
3. 在本 checkout 的上述报告路径比较各轮 `final/report-N.md`。判断局部改稿正确性时，以相邻版本的正文 diff 和用户要求为准；文件数及原生交付状态不足以证明改准。

上文保留 2026-12-02 的问题基线与当时判断；修复及刷新结果见 [UI_FIX_RESULT_20261204.md](UI_FIX_RESULT_20261204.md)。
