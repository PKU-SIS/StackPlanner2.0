# 复杂报告硬性执行问题复测（2026-12-04）

本次在 UI 提交 `fcba0e6` 推送后，修改了条件多轮提示和 Writer 缺稿诊断，并用原 C2/C5 Query 各提交一次真实试次。旧失败轮保留不动。新试次均由本 checkout 的浏览器自动化提交，用户本人未手动点击；原始 Query 见 [固定 Query 与 run 索引](FIXED_QUERIES.md)，新增页面结果见 C2_RETEST_RESULT.json（附件已清理）、C5_RETEST_RESULT.json（附件已清理）。这两轮使用当前开发实例，不是历史 pilot 的冻结配置。

## 变更及验证范围

- `report-dialogue-routing/SKILL.md` 明确已有报告新检索须先由 Outline 在独立副本登记 gap，再用 `metadata.report_gap_ids` 委派 Researcher；GitAgent 继续可选。`report-revision-plan/SKILL.md` 明确研究后树的 `user_decisions` 只含 `unapplied_input_ids` 的新决定。
- `report-node-revision/SKILL.md` 说明新节点无旧稿仍须保存指定文件、优先核对当前改动所需新来源、保留旧引用。C5 第一轮 Writer 仍先读了 15 次材料、没有写稿；在这次结果之后又加了“证据足够时先写文件”的提示，**该最后一处尚无真实复测**。
- `hooks.py` 在宿主指定草稿缺失时记录脱敏诊断（结果状态、摘要长度、产物存在性、声明路径数、finish/stop reason），仍拒绝缺稿。相关后端离线测试 101 项通过；没有删除宿主校验、加审查 Agent 或新增自动重试。

## C2：新官方资料补 3.3

**原 Query：** 请在当前报告“退出迁移与验收”3.3 的独立环境演练建议后，补一小段官方资料核对。请实际检索并保存至少两份当前报告来源目录尚未收录的 Microsoft 官方文档：一份核对 Power Platform 环境备份与恢复的能力及限制，另一份核对审计记录的留存、查询或导出能力及限制。正文必须在目标位置分别用到这两份新资料的具体结论，并给出适用条件；如果某项资料找不到或不支持判断，明确写出缺口，不用旧来源冒充。3.3 其余文字和其他章节原样保留，不新增一级章节。

沿用原复杂会话 `report-complex-20261202-3535f945` 的活动成功版 t0003/r5，旧失败 t0004/r6 保留；新消息产生 t0005/r7。这是**同会话新试次**，没有重新独立导入，基线仍是原 t0003。run `b78eb1f1-42aa-48f7-84aa-d3723b3dc3ab`，约 318 秒，2,669,185 token（lead 61,252；subagent 2,607,933）。实际委派：Outline → Researcher → Outline → Writer → Outline 固定验收。无研究委派顺序拒绝、无重复 `apply_to_plan` 拒绝，Writer 一次保存成功。

原生 t0005 accepted，`report-4.md` SHA-256 `33f2fdf10be45463f69364e4d30c30dbbd75e5e1d8badcefba967d556460f2cc`；原 t0003/r5 SHA 仍是 `7aab1236dd5a6a30cc20d3b85e6fb77d81c192c0375bd9629fc44d11e518c90f`，两版 `ReportTurnStore.verify()` 通过。新目录保存四份此前未在活动基线收录的 Microsoft 官方来源，包含 `backup-restore-environments`、`manage-dataverse-auditing`；正文 3.3 用到对应编号 `[15]`、`[16]`，也引用另两份新增来源。仅 n12 canonical 草稿 SHA 改，其他节点保持。正文差异：C2 补丁（附件已清理），页面：C2 截图（附件已清理）。

**内容验收未全过：** 请求是目标位置“补一小段”、3.3 其余文字不动；实际插入多段较长说明，还改写了 3.3 末尾原有总结句。这是同一节点内部的范围越界，不能因其它节点 SHA 不变就判精确改稿通过。两份新来源是否支持每个数值和适用条件仍需逐条人工核实。

## C5：新研究后重组 3.2

**原 Query：** 请先实际检索并保存至少两份当前报告来源目录尚未收录的 Microsoft 官方资料，分别核对 Power Platform 环境备份/恢复限制与 Dataverse 审计记录保留或查询边界。然后只重新组织“退出迁移与验收”3.2 现有正文：按“可导出的资产和数据”“独立环境恢复与审计验证”“合同和适用性边界”三个论证顺序重排原有要点，把新资料支持的机制事实放到对应位置，并紧邻引用；作者建议须明确标为建议。不要新增独立章节或凭空补事实。3.1、3.3、其它章节及其正文原样保留，已删除的“试点与退出决策流程”章不要恢复。

新建独立会话 `report-hardfix-c5-20261204-022626eb`，用原生 `import_prefix(..., through=5)` 从旧结构会话只读导入 t0001–t0005；源文件 manifest 未变化、没有为基线调用模型。新会话 t0005/r12 是活动版，SHA `312d4ec56652459b1206f17a635724a3a64084c3f1d8875bf69e5c197e83d8ce`。原旧失败 t0006/r8 仍留在原会话，不作为新基线。

run `233c6732-f01c-4d63-9696-6f0cea93994e`，约 556 秒，2,866,103 token（lead 70,321；subagent 2,795,782）。实际委派：Outline → Researcher → Outline → Writer **技术失败** → Outline 原有修复 → Writer **成功** → Outline 固定验收。没有 H-02 的越序拒绝，也没有 H-03 的重复决定拒绝。

首次 Writer 的 n11 请求 `w-n11-r2` 未创建 `r13/drafts/n11/d17.md`。持久化 `subagent.step` 显示 15 次 `read_file` 工具结果、最后一条 AI 消息正文为空且 `finish_reason=length`，无 `write_file`；宿主诊断为 `result_status=completed, summary_chars=700, artifact_content_present=True, created_paths=0, finish_reason=length, stop_reason=none`。这里的 `artifact_content_present` 来自适配器保留的工具证据，不是草稿已写。现有 Outline 修复登记 `w-n11-r3`，第二次 Writer 创建 `d18.md`，宿主接受。**因此本轮最终交付成功，但 H-01 的首次空稿风险仍在。** 仅凭这些字段不能断言具体供应商上下文上限；可直接确认的是多次读资料后输出以 length 结束、没有写文件。

t0006/r13 accepted，`report-6.md` SHA-256 `c8b69841f23b8ca32215a87efdc53aef65462a17cd4fd7b2b5823fa8650816a5`；导入基线 t0005/r12 的 SHA 不变，两版 `ReportTurnStore.verify()` 通过。新保存五份官方材料，目标 3.2 引用了其中备份/恢复和 Dataverse 审计等来源，新增编号 `[15]` 至 `[19]` 在目标正文可见；第五份来源已保存但未被目标正文引用。仅 n11 canonical 草稿 SHA 改，3.1、3.3 及其它节点保持；已删的独立章未恢复。正文形成请求的三个论证标签。差异：C5 补丁（附件已清理），页面：C5 截图（附件已清理）。引用的事实与适用条件尚未逐条外部核验。

## 当前结论

H-02、H-03 在两条真实复测中没有再出现，且角色顺序符合宿主状态机；这支持条件提示的效果，但不保证所有未来轮次。H-01 的 C2 一次写成，C5 首次仍空稿、依靠原有受限修复交付；不能宣布缺稿根因已经解决。C2 同节点内的保留范围和长度仍不合用户请求，属于报告质量问题。下一步应以 C5 首次 Writer 的 15 次读取和 `finish_reason=length` 为固定诊断 case，验证新补的“证据足够先写”提示是否减少无谓读取；若仍失败，再查模型响应预算与实际工具绑定，而不放宽宿主缺稿校验。
