# 报告系统问题清单：硬性失败、UI、报告质量

日期：2026-12-02。依据原会话前六轮和两个独立复杂任务会话的真实运行记录、刷新后的页面、原生版本与正文差异。各轮逐字 Query 及 run ID 见 [固定 Query 与 run 索引](FIXED_QUERIES.md)、[FOUR_TURN_REVIEW.md](FOUR_TURN_REVIEW.md)；复杂轮调用过程见 [COMPLEX_RESULTS_ANALYSIS.md](COMPLEX_RESULTS_ANALYSIS.md)。本清单区分**已复现的问题**、**恢复后仍有影响的问题**和**尚未证实的疑点**。当前仅定位问题，未修改产品代码。

本页是修复前的问题基线；2026-12-04 的 UI 修复和实际复测见 [UI_FIX_RESULT_20261204.md](UI_FIX_RESULT_20261204.md)。

## 一、硬性执行问题：区分最终阻断与恢复后的拒绝

### H-01：Writer 没有写出宿主指定的草稿，导致两次新研究任务都没有终稿

**具体怎么失败：** C2 要在 3.3 用新官方资料补证。Researcher 已保存四份资料，其他两个节点的 Writer 也写出了草稿，但目标节点 n16 的初次尝试与修复尝试都没有创建指定文件；最终缺 `r6/drafts/n16/d17.md`，t0004 failed，旧版 t0003 仍是 head。C5 要在研究后重组 3.2，Researcher 已保存三份资料，n11 的两次 Writer 尝试均未写文件；最终缺 `r8/drafts/n11/d18.md`，t0006 failed，旧版 t0005 仍是 head。两轮的 `writer_pipeline.last_outcomes` 均明确报 `Writer did not create the host-assigned draft`，失败候选没有新终稿。这是**直接阻断交付**的错误。

**查代码后的可能原因：** `hooks.py:462` 起为每个 Writer 节点生成 `report_write_key`、指定路径和 `report_packet`；`packets.py:153` 起把完整需求、输入、节点说明、证据定位及旧稿装进任务包；`prompts.py:295` 起明确要求 Writer 用 `write_file` 保存到指定路径。当前两处失败节点在最后接受的树中分别有 **26 条和 33 条证据定位**，明显多于 C2 中成功的 n12（4 条）和 n17（1 条）。复杂节点的输入及写作负担是值得检查的线索，但现有 ledger 没有记录 token cap：两处写作请求的 `last_stop_reason` 都是 `None`，不能据此断言“上下文超限”。更直接的待查点是两次失败委派实际收到的 `report_packet`、工具可用性、模型返回的 completion envelope，以及为什么没有执行写文件动作。`hooks.py:1701` 只负责发现缺稿并拒绝，**不是已定位的空输出根因**。`report-node-revision` 条件技能主要描述局部改稿，不能单靠它解释这两次原生节点写作失败。

### H-02：Central 在已绑定报告中提前派 Researcher，触发两次委派拒绝

**具体怎么失败：** C2、C5 都先直接派 Researcher，第一次被 `bound follow-up requires an executing GitAgent handoff` 拒绝；准备工作副本后，又以无 `report_gap_ids` 的 pre-research 方式派 Researcher，第二次被“pre-research is only available before the first outline”拒绝。Central 后来改派 Outline 登记 g5/g6，Researcher 才完成研究。这里失败的是**两次委派动作**，不是整轮最终失败的直接原因；但它们增加了调用和恢复成本。

**查代码后的可能原因：** `hooks.py:426` 起先尝试 `bind_outline_revision` 等已有准备路径，然后 `:431` 要求已绑定轮次具备 executing handoff；Researcher 分支在 `:503`–`:518` 将**没有** `report_gap_ids` 的请求视为 pre-research，只允许尚无章节树的首轮。条件多轮路由技能 `report-dialogue-routing/SKILL.md:98` 附近已写“需要新证据时由 Outline 登记缺口”，也写了复杂 follow-up 可用 GitAgent profile 先准备副本。实际 Central 的前两次动作没有满足这两个前置状态，说明选路/委派参数与宿主状态机不一致。是否因为条件技能未加载、措辞不够明确，或 Central 未正确使用已加载规则，仍需查看该 run 的提示与动作上下文；现有证据不支持修改宿主校验，也不能证明 H-02 导致 H-01。

### H-03：Outline 在研究返回后再次把已应用的用户输入提交为新决定

**具体怎么失败：** C2 的当前输入 u4 和 C5 的当前输入 u6，在研究前的树更新中已用 `apply_to_plan` 记录。Researcher 返回后，第一次 Outline 汇总又提交同一输入的该动作，触发 `user decision already applied ... apply_to_plan`。宿主拒绝了重复树，后续修复调用继续到 Writer；因此这里失败的是**研究后的首次汇总动作**，不是整轮最终缺稿的已证实原因。

**查代码后的可能原因：** `packets.py:358` 起构建 Outline 任务包时，既传入当前树的 JSON 文本，又传入带 `applied` 标志的 inputs 和 `unapplied_input_ids`。完整树格式始终包含 `user_decisions` 字段（`prompts.py:274`），但在每次提交时，`hooks.py:1972` 把该字段当作**本次要执行的决定**交给 `ledger.apply_user_decisions()`；`ledger.py:750`–`:752` 对同一 `(input_id, apply_to_plan)` 拒绝重复记录。C2 的被拒候选文件里确有再次提交 u4 的 `apply_to_plan`。因此最可能的机制是 Outline 在改写完整树时沿用了研究前的决定，而没有把“历史已应用决定”和“本次新增决定”分开。C5 是否完全同一复制路径还需核对该次动作轨迹；两轮的拒绝文本相同。后续应检查研究后 Outline 的任务说明与树模板如何表达这一增量语义，不能删除 ledger 的防重校验。

**交付状态判断**：两条失败轮的数据库 `runs.status=success` 表示运行流程已结束，**不等于报告成功**。报告 turn 为 failed，版本 head 保持旧成功轮，候选目录没有新 `report-N.md`。后续自动检查应同时核对 turn 状态、版本 head、原生交付和终稿 SHA，不能单读 run 状态。两轮失败未覆盖旧版；这属于现有保护有效，不能通过放松校验把缺稿当成成功。

首轮 Outline 曾提交一次无效章节树，校验拒绝后在同一个任务中修正并成功交付；它是已恢复的内部错误，当前证据不足以列为持续硬性故障。[前四轮记录](FOUR_TURN_REVIEW.md)保留了这次调用。

## 二、UI 和结果可见性问题

| 编号 | 复现情况 | 用户看到的偏差 | 定位及边界 |
| --- | --- | --- | --- |
| U-01：首轮文件明细铺满聊天 | 从零生成 r1 后，交付消息下默认展开 47 条文件，显示“已编辑 47 个文件”“+16014/-0”。路径包括报告版本、材料和 `outputs/sp/` 记录。 | 这些数字是**保存文件的变化**，不是模型改写 47 处、正文增加 16014 行；列表淹没交付结果。`compactReport` 只识别 `outputs/report/` 和 `outputs/report_dialogue/`，遇到本轮 `outputs/sp/` 路径就进入普通逐文件展示。 | `frontend/src/components/workspace/changes/workspace-change-badge.tsx:49`、`:65`、`:81`、`:103`；复现数字见 [README.md](README.md)。 |
| U-02：后续改稿看不到实际改了哪里 | r3、r4 折叠卡文案相同，都是 `Report files / View changes`；展开分别有 124 和 140 个文件，但大多是版本副本和材料。 | 用户会感觉两轮“工作区变更完全一样”，也难从文件数量判断目标段的差别。接口按 run ID 返回的数据**确实不同**，未发现错绑；缺的是相邻报告正文差异摘要。 | `workspace-change-badge.tsx:49`–`:101`、`workspace-change-panel.tsx:47`–`:90`；相邻正文补丁见 diffs/（附件已清理）。 |
| U-03：最新终稿入口不够明确 | 原六轮页面保留 `report-1.md` 到最新 `report-6.md` 的历史卡；上方只写 `Current version N`，状态栏只说交付，未直接指出最新应下载哪份文件。 | 容易重复下载旧版并误以为没有改稿。已逐卡核对下载 SHA：点击不同版本卡得到对应文件，**未发现下载接口把新稿返回成旧稿**。失败后结构会话下载 r7 成功稿也与 SHA 一致。 | `frontend/src/components/workspace/report-dialogue.tsx:41`–`:45`、`report-status.tsx:51`–`:85`；版本比对见 [README.md](README.md)。 |
| U-04：token 展示口径不清 | 原会话 r1–r4 聊天尾部 token 接近 Central 的可见消息用量，远低于含子智能体的 run 总量，例如 r1 约 77K 对 2,137,398。 | 用户可能把尾部 `Total` 当成整轮用量，从而低估研究和写作的实际消耗。此处是**展示口径问题**，不是已证明的计费错误。 | `frontend/src/components/workspace/messages/message-list.tsx:724`–`:744`、`message-token-usage.tsx:47`–`:78`；数据见 [FOUR_TURN_REVIEW.md](FOUR_TURN_REVIEW.md)。 |
| U-05：导入基线后出现继承进度 | 两个独立会话刚导入前两版、尚无新聊天时，页面曾显示 `Chapter writing · 11/11`。 | 容易被理解为当前任务正在写整篇。已记录页面现象；还需核对它的来源和何时清除，才能确定是历史摘要误投影还是预期的进度回顾。 | 现象见 [ACTIVE_TRIALS.md](ACTIVE_TRIALS.md)；具体组件数据流待单独定位。 |
| U-06：默认页的角色过程不够直观 | r1–r4 页面有子任务卡和可展开 `Execution steps`，但主聊天默认只见 `Executing subtask` / `Subtask completed`，没有按轮汇总 Central、Outline、Researcher、Writer 的实际顺序。 | 用户较难判断“是否新检索”“改的是哪一段”，需展开子任务或查 trace 才能确认。这是可见性问题，**不是子智能体未运行**。 | 页面与 trace 对照见 [FOUR_TURN_REVIEW.md](FOUR_TURN_REVIEW.md)、[COMPLEX_RESULTS_ANALYSIS.md](COMPLEX_RESULTS_ANALYSIS.md)。 |

**当前没有证据支持的 UI 断言**：r1–r4 刷新后未复现“同一轮子任务卡和最终交付区各有一张相同终稿下载卡”；代码已有 `presentedReportPaths` 过滤，历史版本多卡属于不同版本。局部改稿**运行中**是否显示整篇写作进度、取消状态是否明确也未完成实测。两次研究失败刷新后，页面能显示 `Need your help` 和 `Turn failed; previous version preserved`，不能说失败状态完全不可见。

## 三、报告本身完成质量不足

| 编号 | 具体轮次和正文证据 | 与用户要求的差距 |
| --- | --- | --- |
| Q-01：已存材料补引用排版错误 | C1 只改 3.1 目标句，读了已存 S1，未新检索；终稿句尾出现 `[1][1]`。见 正文补丁（附件已清理）。 | 引用位置与目标判断相关，但重复标记降低可读性；资料是否逐项支持全部判断尚未做完整外部事实核验。 |
| Q-02：新增章节篇幅失控 | C3 按要求新增第四章、准备/验证/决策三小节，旧 11 个 canonical 草稿 SHA 不变；新章约 1,218 个汉字、去空白 1,548 字符。见 正文补丁（附件已清理）。 | 用户明确要求约 400–600 字，实际明显超长；结构与保留范围通过，长度和精炼度不通过。 |
| Q-03：三条精简建议不够清楚 | 原会话 r4 把目标段从约 669 字符缩至 602 字符，仍将“其一/其二/其三”放在一个自然段；r6 按“准备/执行/交接”重组后，三项仍挤在一个自然段。见 r6 补丁（附件已清理）。 | 实际确有局部替换且其它原文保持；但“三条”“精简”和便于逐项核对的呈现效果不足。r4 仅小幅缩短，不能仅以交付成功视为充分精简。 |
| Q-04：新资料未进入交付正文 | C2 保存四份官方资料，C5 保存三份，但两轮均无新终稿。 | “找到了资料”只完成了研究阶段；补证和研究后重组的最终报告要求**未完成**。这项由 H-01 阻断，不应另称为“生成了质量差的报告”。 |

**本批正向边界**：原会话 r2、r3、r5 的指定段增删在相邻正文 diff 中可见，目标外原文按行保持；结构会话 C4 确实从刚交付的父版删除新章，C4b 仅补 2.2 指定句且未复活已删章。这些检查说明局部保留在这些轮次有效，不能推及尚未完成的新研究轮。报告事实准确率和全部引用适用性未逐条外部核验。

## 修复顺序与复核点

1. **先处理 H-01**：固定保存 C2/C5 首次失败 run，检查 Writer 两次空输出的输入和工具轨迹；修复复测另建试次。成功标志是产生宿主指定草稿、原生终稿，并且新资料确实进入指定正文，目标外 SHA 与正文保持。
2. **再检查 H-02/H-03 的条件多轮路由**：让复杂轮按准备副本 → Outline 登记 gap → Researcher → Outline/Writer 的原生顺序运行；保留现有宿主校验。用 trace 确认拒绝调用减少，再检验是否影响 H-01。
3. **UI 优先 U-01/U-02/U-03**：默认显示当前任务、真实正文修改范围和最新终稿入口；文件明细保留可展开。核对首轮、局部改稿、失败刷新及普通任务，避免把版本副本数量写成正文改动处数。
4. **质量优先 Q-01/Q-02/Q-03**：用原 Query 和相邻正文 diff 复测，分别核对引用去重、指定篇幅及三项分列；不以有报告文件或 `run.status=success` 代替内容验收。
