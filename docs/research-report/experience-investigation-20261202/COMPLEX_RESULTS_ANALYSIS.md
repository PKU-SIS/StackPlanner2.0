# 复杂报告改稿实测结果分析（2026-12-02）

本记录分析五类复杂任务的六次真实提交，其中“删除独立章节，再继续改另一处”分为两轮。记录依据为本 checkout 的 run/turn 记录、debug trace、原生报告版本、正文 diff 和刷新后的页面。**本文没有修改产品代码，也没有对失败轮手工补写报告。** 固定原题面和 run ID 见 [固定 Query 与 run 索引](FIXED_QUERIES.md)；本文中的“通过”只表示列明的范围检查通过，不代表所有事实和引用都已全面核实。

## 测试基线与结果

两个独立新会话均通过 `scripts/report_pilot_entry.py` 的 `import_prefix(..., through=2)`，导入原会话前两轮已验证的原生交付。导入后 t0001/r3 和 t0002/r4 分别对应原 r1/r2；没有把普通 Markdown 复制进目录充当可编辑报告，也没有重跑首轮。每轮由页面提交，成功轮比较相邻终稿、版本父链和 canonical 草稿 SHA；失败轮检查候选、head 和旧版 manifest。两个会话的已接受版本经 `ReportTurnStore.verify()`、原生交付校验及磁盘 manifest 比对有效。

| 场景 | 会话、轮次 | 实际角色路线 | 报告结果 | 本次判断 |
| --- | --- | --- | --- | --- |
| C1 复用已存材料补引用 | A，t0003 | Central → Writer | r5 交付 | 目标范围正确；有重复引用 `[1][1]` |
| C2 新检索官方资料补证 | A，t0004 | GitAgent → Outline → Researcher → Outline → Writer，含修复调用 | **失败，无新终稿** | 新来源已保存到失败候选；Writer 缺稿，正文使用未完成 |
| C3 增加独立一级章 | B，t0003 | Outline → Writer ×3 → Outline 验收 | r5 交付 | 结构和保留范围正确；新章明显超出要求篇幅 |
| C4 删除该独立章 | B，t0004 | Outline → Outline 验收 | r6 交付 | 真实删除节点，旧正文保持 |
| C4b 删除后继续局部编辑 | B，t0005 | Central → Writer | r7 交付 | 目标句新增，已删章未复活 |
| C5 新研究后重组 3.2 | B，t0006 | GitAgent → Outline → Researcher → Outline → Writer，含修复调用 | **失败，无新终稿** | 新来源已保存到失败候选；重组正文未完成 |

会话 A：[打开补引用及新资料补证记录](http://123.59.6.243:2127/workspace/chats/report-complex-20261202-3535f945)。会话 B：[打开增删章及重组记录](http://123.59.6.243:2127/workspace/chats/report-structure-20261202-dc0ad7b2)。页面需要当前实例可访问并完成登录。

## 各轮 subagent 实际调用

这里的 GitAgent 是为已绑定报告准备可执行工作副本的 profile 调用；Outline 管章节树和研究缺口；Researcher 检索并保存资料；Writer 写目标正文。下面按 debug trace 的实际调用顺序列出，不把角色的理论职责当作实际执行证据。耗时和 token 是整次 run 的统计，**不是各 subagent 用量之和**。

### C1：使用已存资料补引用

**用户 Query（逐字）：**

> 只在当前报告“退出迁移与验收”3.1末尾“资产形态、依赖链、标识体系与数据归属四重耦合”这个综合判断后，补上报告已经保存的 Microsoft Learn 解决方案机制资料所能支持的引用，并用一句话说明该资料分别支持其中哪些机制。只复用已保存的材料，不检索，不新增来源；若资料不能支持某一项，不要强加引用。该目标句附近之外的文字、标题、引用和其他章节原样保留。

run `f16ccb42-606d-462f-aaf3-6b175d7bcd8a`，36.846 秒、64,259 tokens。Central 只派 **Writer 一次**；Writer 依次 `report_read_section`、`report_read_material`、`report_replace_text`、`report_read_section`。没有 Outline、Researcher 或新来源，符合“只复用已存材料”的选路要求。

t0003/r5 交付 `report-3.md`，SHA-256 为 `7aab1236dd5a6a30cc20d3b85e6fb77d81c192c0375bd9629fc44d11e518c90f`。r4→r5 的正文 diff 只替换 3.1 目标句，加入 S1 对四种机制支持范围的说明，目标外行相同。句尾形成 **`[1][1]` 重复引用**：虽然引用贴近目标判断，正文排版仍未达到可直接交付的质量。证据见 saved-source-citation.patch（附件已清理）。

### C2：新增至少两份官方资料后补证

**用户 Query（逐字）：**

> 请在当前报告“退出迁移与验收”3.3 的独立环境演练建议后，补一小段官方资料核对。请实际检索并保存至少两份当前报告来源目录尚未收录的 Microsoft 官方文档：一份核对 Power Platform 环境备份与恢复的能力及限制，另一份核对审计记录的留存、查询或导出能力及限制。正文必须在目标位置分别用到这两份新资料的具体结论，并给出适用条件；如果某项资料找不到或不支持判断，明确写出缺口，不用旧来源冒充。3.3 其余文字和其他章节原样保留，不新增一级章节。

run `609f436d-6448-4326-a01b-89562dbe8526`，864.679 秒、4,227,161 tokens。实际调用顺序：GitAgent profile `perception`（约 16.4 秒）→ Outline（215.5 秒）→ Researcher（81.0 秒）→ Outline（189.8 秒）→ Outline 修复（105.2 秒）→ Writer 三个初次节点（约 30.9、11.6、7.9 秒）→ Outline 固定修复（112.5 秒）→ Writer 再尝试（34.1 秒）。这些时长是各 trace 阶段，不应直接相加来替代整次 run 耗时。

在这条路线形成前，Central 曾直接派 Researcher，宿主以缺少执行中的 GitAgent handoff 拒绝；准备工作副本后再次试图走 pre-research，因现有大纲已存在、尚未由 Outline 登记 gap 被拒。之后 Outline 拆分原 n12 并登记 g5/g6，Researcher 才按原生研究路径保存 **S16–S19 四份此前未收录的 Microsoft 官方资料**：

- `https://learn.microsoft.com/en-us/power-platform/admin/backup-restore-environments`
- `https://learn.microsoft.com/en-us/power-platform/admin/manage-dataverse-auditing`
- `https://learn.microsoft.com/en-us/purview/audit-log-retention-policies`
- `https://learn.microsoft.com/en-us/purview/audit-search`

研究结果被原生接收。研究后首次 Outline 汇总又因对同一输入 u4 重复 `apply_to_plan` 被拒，随后修复调用使流程继续推进。**最终阻断交付的是 n16 的 Writer 没有创建宿主分配的 `r6/drafts/n16/d17.md`**：返回空文本，未执行写文件；受限修复后仍缺稿，`writer_pipeline.last_outcomes` 为 `Writer did not create the host-assigned draft`，`writer_recovery.status=blocked_user`。

数据库 `runs.status=success` 只表示这次运行生命周期结束；报告 turn **t0004.status=failed**，head/active 仍为 t0003，失败候选 r6 没有 `report-4.md`。因此“四份新资料被保存”成立，“新资料已在终稿用于目标正文”不成立，题目没有完成。刷新后页面显示 `Need your help`、`Current version 3 / Turn failed; previous version preserved`，见 失败截图（附件已清理）。

### C3：新增独立一级章

**用户 Query（逐字）：**

> 在当前报告“退出迁移与验收”之后、“结论与建议”之前，新增一个独立一级章节“试点与退出决策流程”。用现有报告保存的材料和已有判断写约 400–600 字，按“准备、验证、决策”三个小节组织，明确哪些是资料支持的机制事实、哪些是作者建议。不做新检索。原四章正文及已有引用原样保留；只允许为保持章节顺序调整结论章编号。请更新真实报告章节树并交付新版本。

run `6d1e8241-052d-4423-a474-94d9f269d462`，220.519 秒、732,739 tokens。Outline 更新章节树 → Writer 为新增内容调用三次 → Outline 固定验收；没有 Researcher，符合“仅用已有资料，不新检索”。t0003/r5 交付 `report-3.md`，SHA-256 为 `c41636f9b8648176e21719608899dc44e848c6f1cc5e12f1f4f2b0fb92e708b4`。

正文在第三章与结论间插入第四章“试点与退出决策流程”，含准备、验证、决策三个小节，结论成为第五章。原有 11 个 canonical 草稿 SHA 全部不变，新建 n17/n18/n19，来源数量仍为 15，说明这次没有误写旧章节。**质量不足**：题面要求约 400–600 字，新章实际约 1,218 个汉字、去空白 1,548 字符；章节位置和范围正确不能抵消篇幅失控。见 add-chapter.patch（附件已清理）。

### C4：删除独立章

**用户 Query（逐字）：**

> 从当前报告中删除独立一级章节“试点与退出决策流程”（含其准备、验证、决策三个小节），并让“结论与建议”重新成为第四章。保留前一轮已接受的其他正文、已有证据和有效修改，不用整体回滚到旧版本；不检索。请更新真实章节树和最终报告。

run `dacf6724-0eef-48ce-81b6-af4a8a91f69e`，133.428 秒、462,517 tokens。Outline 修改树 → Outline 固定验收，没有 Writer/Researcher。t0004/r6 以刚加章的 t0003 为父版交付，`changes.json` 记录 `removed_nodes=[n18,n17,n19]`，另 11 个旧节点 kept。终稿 `report-4.md` SHA-256 为 `509b14b467c9c720104ba29cb652c02d7a590acf445ead2ef6a22fed37aa60d8`。

报告与加章前的 t0002/report-2 逐字相同。**这不是“直接整体回滚”的证据**：C3 只增加该章，C4 的父版是 C3，结构变更也显示删除三个新节点；因此删除后正文相同是预期结果。见 delete-chapter.patch（附件已清理）。

### C4b：删章后继续改另一处

**用户 Query（逐字）：**

> 现在只在“维护与治理成本”2.2 的“作者判断（建议）”段落末尾补一句“建议按季度复核治理能力的替代路径。”，保持该段其它文字、标题、引用和其他章节原样不变。刚删除的独立一级章“试点与退出决策流程”不要恢复。不检索。

run `49e6b19d-12a8-41bb-8f0c-2692d7b98733`，12.186 秒、41,087 tokens。Central → Writer 一次；无 Outline/Researcher。t0005/r7 以 t0004 为父版交付 `report-5.md`，SHA-256 为 `312d4ec56652459b1206f17a635724a3a64084c3f1d8875bf69e5c197e83d8ce`。只在 2.2“作者判断（建议）”末尾补指定句，其余正文行不变，被删的章未复活。见 edit-after-delete.patch（附件已清理）。

之后 C5 失败，页面刷新仍显示 Current version 5；从该卡下载的文件为 47,939 字节，SHA 与上述 t0005/r7 相同，证明失败候选没有替换下载入口所指的这份成功稿。

### C5：新研究后重组已有 3.2

**用户 Query（逐字）：**

> 请先实际检索并保存至少两份当前报告来源目录尚未收录的 Microsoft 官方资料，分别核对 Power Platform 环境备份/恢复限制与 Dataverse 审计记录保留或查询边界。然后只重新组织“退出迁移与验收”3.2 现有正文：按“可导出的资产和数据”“独立环境恢复与审计验证”“合同和适用性边界”三个论证顺序重排原有要点，把新资料支持的机制事实放到对应位置，并紧邻引用；作者建议须明确标为建议。不要新增独立章节或凭空补事实。3.1、3.3、其它章节及其正文原样保留，已删除的“试点与退出决策流程”章不要恢复。

run `418119e1-0ab4-48e5-973e-522b70a41ee5`，995.636 秒、4,051,997 tokens。实际顺序：GitAgent profile `perception`（约 25.0 秒）→ Outline（169.1 秒）→ Researcher（77.2 秒）→ Outline（177.4 秒）→ Outline 修复（195.4 秒）→ Writer（39.5 秒）→ Outline 固定修复（200.4 秒）→ Writer（37.6 秒）。前段同样出现直接派 Researcher 被 handoff 规则拒绝、再次 pre-research 被 gap 规则拒绝；Outline 登记 g5/g6 后研究才得到接收。

Researcher 在候选 r8 中保存三份此前未收录的 Microsoft 官方资料：

- `https://learn.microsoft.com/en-us/power-platform/admin/backup-restore-environments`
- `https://learn.microsoft.com/en-us/power-platform/admin/copy-environment`
- `https://learn.microsoft.com/en-us/power-platform/admin/manage-dataverse-auditing`

研究后的首次 Outline 汇总也因重复对当前输入执行 `apply_to_plan` 被拒，后续修复推进至 Writer。目标节点 **n11 的两次 Writer 尝试均没有写出 `r8/drafts/n11/d18.md`**；原生校验报 `Writer did not create the host-assigned draft`，流程阻塞。run 数据库为 `success`，debug trace 结束原因为 `handler_error`，报告 t0006 为 **failed**；head/active 保持 t0005/r7，r8 没有 `report-6.md`。旧 n11 草稿和新资料存在于失败候选，不构成新终稿正文。因而不能检验“三段新顺序是否写好”“新资料是否紧邻引用”或“目标外是否完整保留”；这些目标目前是**未完成**，不是已证明合格。刷新后页面失败状态见 截图（附件已清理）。

## 硬性问题与代码位置

| 问题 | 复现范围与直接证据 | 影响 | 代码位置 |
| --- | --- | --- | --- |
| Central 对已绑定复杂改稿先越过准备及 gap 顺序 | C2、C5 都先直接派 Researcher，分别被“需 executing GitAgent handoff”与“已有大纲需登记 gap”拒绝 | 增加失败调用与时间、token；后续能恢复，所以不是最终缺稿的已证实原因 | `backend/packages/harness/deerflow/sp/report/hooks.py:431`、`:509`；条件路由提示 `skills/report-multiturn/report-dialogue-routing/SKILL.md:98` |
| 研究后 Outline 重放当前输入的计划决定 | C2 的 u4、C5 的当前输入均在首次研究后汇总时被 `user decision already applied ... apply_to_plan` 拒绝 | 产生修复调用；两轮随后继续推进，不能单独判定为最终失败根因 | `backend/packages/harness/deerflow/sp/report/ledger.py:752` |
| Writer 未创建宿主指定草稿 | C2 n16、C5 n11 的初次/修复尝试均缺目标文件；`writer_pipeline.last_outcomes` 记录原始错误 | **直接阻断新终稿交付**，新检索补证与研究后重组均未完成 | `backend/packages/harness/deerflow/sp/report/hooks.py:1701` 是检测/拒绝位置；导致空输出的上游原因尚未确认 |
| 运行状态与报告状态层级容易混淆 | 两条失败轮的数据库 `runs.status=success`，但 turn 为 failed、debug trace 为 `handler_error`、无终稿 | 只读 run 状态会误报交付成功；页面刷新后已显示失败且保留旧版 | 数据模型需同时读取 run、turn、版本 head 和终稿 |

宿主的拒绝和草稿校验在这两轮起了保护作用：失败候选没有进入 head，所有已接受版本的 manifest 保持有效。**现有记录只证明各错误按上述顺序发生，没有证明前两类拒绝导致 Writer 空输出。** 后续诊断要分别读 Central 的实际委派上下文、Outline 研究后动作的输入状态、Writer 两次空响应前的消息和工具轨迹；优先检查条件多轮提示与上下文传递，保留此处首次失败试次，不通过放宽原生校验把缺稿标成成功。

## 报告质量与页面体验问题

1. **C1 引用排版**：目标句附近出现 `[1][1]`。已存材料被读取，引用也在相关判断附近，但重复标记需要消除；“引用贴近”不等于“事实准确性已逐条通过”。
2. **C3 篇幅**：新增章远超 400–600 字要求。结构改动、旧章节 SHA 保持和无新检索均通过，写作长度控制没有通过。
3. **C4/C4b 范围**：删章后的节点和正文一致，后续只改 2.2 指定句，旧章没有复活；这是此批中结构变更后继续局部编辑的正向证据。其余未逐句事实核查。
4. **C2/C5 正文质量不可评分为通过**：研究产物只在失败候选中，均无新交付正文。不能以“Researcher 找到了资料”代替“补证或重组完成”。
5. **页面状态**：两个失败轮刷新后都显示 `Need your help`、失败提示和旧版保留；结构会话下载仍指向 r7 成功稿。独立导入后、尚无新聊天时，页面曾显示继承的 `Chapter writing · 11/11` 面板，可能让人误认当前仍在写整篇，需另行核对 UI 数据来源。截图环境缺中文字体，方框不代表页面本身中文损坏。

## 后续诊断边界与证据

优先以两条失败 run 为固定复现，比较 Writer 接收的宿主路径、目标节点上下文、读资料后的工具调用与空响应；再核对复杂轮路由提示和 Outline 研究后动作是否准确识别“当前输入已应用”。若修复后重测，应新建试次并保存首次失败，逐项验证新终稿确实引用新增材料、目标外 canonical/正文保留、旧版 SHA 不变。本文未修改提示、执行器或护栏，也未为失败轮伪造正文 diff。

原始题面：[固定 Query 与 run 索引](FIXED_QUERIES.md)；轮次摘要和版本 SHA：[ACTIVE_TRIALS.md](ACTIVE_TRIALS.md)；成功轮正文补丁：diffs/（附件已清理）；失败后页面：C2（附件已清理）、C5（附件已清理）。原始运行数据和失败候选位于本实例忽略 Git 的 `backend/.deer-flow/`，分析文档仅保留必要 ID 与结论，不保存凭据或整篇报告。
