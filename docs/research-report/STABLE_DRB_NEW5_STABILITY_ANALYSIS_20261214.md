# 新五题 DRB 稳定性复盘与修改顺序

日期：2026-12-14。稳定版 checkout `feature/report-multiturn-on-stable`，基线 `9296ed3` 加本地未提交改动。原始数据：`local-storage/runs/stable-prompt-switch-drb5-new-trial2-20261214/`；详见 `STABLE_PROMPT_SWITCH_DRB5_RESULTS_20261214.md`。本文件只分析、规划，尚未实现下列修改。

## 本批实际结果

首轮从零生成：DRB 6、15、24、47 原生交付，DRB33 未交付，4/5。成功四题的第二轮都使用改稿提示，单次委派 Reporter 局部修改，原章节和其他章节 canonical 保留，旧报告 SHA 未变，4/4。DRB24 把方括号标题写成 Markdown 加粗，但两句话提示及局部保持都完成；按用户要求，这视为正确，不列稳定性故障。因此可完成的两轮为 4/4，五题全流程完成为 4/5。DRB33 没有已接受首轮版本，不能运行第二轮。

## 主要不稳定因素

1. **真正阻断交付的是首轮长度返修未达标。** DRB33 的首次审查估算 8,377，合同下限 9,000；宿主选 n4 要求补到约 9,300，返修后仅 8,600。第二次审查依旧低于 9,000，按当前最多两次 review、一次内容返修的规则进入 `blocked_user`，未产生正式终稿。这里是 Writer 实际扩充不足加上有界返修没有第二次机会的组合；不是 Central 任意拒绝一个达标报告。DRB47 同样先短（8,367），返修后达到 9,023 并交付，说明现有路径有时能奏效但不稳定。代码位置：`report/acceptance.py` 的 `_revise_arguments`、`advance`，`report/hooks.py` 的主机长度 finding。

2. **Outline 预算校验频繁拒绝草案，增加耗时和失败机会。** 五题的事件都能看到 `invalid_outline_tree`；常见原因是可写节点目标字数总和超出 3,000–4,000 的内部正文预算，或目标总和不足下限，个别还有节点字段不完整。大多在同一次 Outline 委派内部修复；并非每条校验错误都等于 Central 再委派一次。代码位置：`report/length.py` 的 `_OUTLINE_BODY_RANGES`/`validate_budgets`，`report/submit_outline.py` 的树校验，`report/prompts.py` 的 `REPORT_OUTLINE_BUDGET_SELECTION_PROMPT`。内部 3,000–4,000 是实验性节点目标总和，最终报告仍按 9,000–11,000 的估算区间验收；两个数字用途不同，但模型在计划时常混淆。

3. **Outline 调用多次有结构性原因，不能一概删掉。** 首轮已有预研 Researcher → 初始 Outline；只有登记了缺口的题才做第二次 Researcher → Outline 修订。交付前 Outline 还做原生验收；技术失败会再试，长度不达标会触发一次 Outline 内容修订及再次验收。DRB15 无补充研究，Researcher 1 次、Outline 2 次（规划与验收）；DRB33 Researcher 2 次、Outline 8 次，其中后半部分和长度返修、验收技术失败有关。若简单限制总次数为一次，就会跳过必要的缺口处理和交付验收。需要削减的是无效树提交、技术失败重试和无收敛的返修成本。

4. **阻塞反馈混入 advisory。** DRB33 最后 ASK_HUMAN 的问题文本合并 findings 前三条，先呈现重复结语、证据边界等 advisory，真正的长度 blocker 不够显眼。`report/acceptance.py::_ask_user_arguments` 对 findings 没按 severity 筛选。它不造成 DRB33 的落盘失败，但会让用户误解失败原因。

这批第二轮只测了同一种简单追加段落。它证明该路径稳定，尚未证明删改、结构变化、新研究后改稿或复杂只读问答稳定。报告事实准确性未全面抽查；Central tokens 不是所有子 Agent 的完整用量。

## 修改顺序与验证

1. **先降低 Outline 的无效预算提交。** 核对传给 Outline 的 `body_budget_recommendation` 与 prompt 是否一致，复核 3,000–4,000 内部目标总和和节点 max 合同。优先把现有提示写成明确的“先选预算总额，再分配到节点，提交前检查 target/max 总和”；必要时对 `report_submit_outline` 的预算错误返回简短可操作差额。保留宿主预算校验和首轮原生流程。用 DRB6/15/24/33/47 的事件计数和离线树提交测试验证：无效提交数下降，章节及显式需求不丢失。

2. **针对长度返修收敛做小范围修复。** 用 DRB33 首次失败作为固定 case，检查 n4 返修任务、修改前后估算和 Writer 实际草稿；评估为何要求约 +923，最终只增加 +223。优先改定向返修任务和所选章节的字数目标表达，让 Writer 得到当前节点正文、明确需新增的实质分析与预计幅度。若单个章节无法合理承载差额，应在既有一次返修内选两个相关章节。保持 9,000–11,000 交付合同和一次有界返修，不靠放宽验收、填充空话或无限重试。新增覆盖“返修实际增量不足”的离线测试，再在独立试次重跑 DRB33 及一个已成功返修的对照题；原失败记录保留。

3. **修正 ASK_HUMAN 文案。** 在 `_ask_user_arguments` 中优先只展示 blocking findings，单列可选 advisory；长度失败明确显示当前估算、下限和已尝试返修。用 DRB33 的 review fixture 验证输出；不改变放行规则。

4. **最后做新的两轮回归。** 固定五题新试次分别记录首轮原生交付、每类 Outline 调用（规划/补研究/验收/返修）、无效树提交、验收技术失败、估算长度、第二轮提示/原生版本/正文范围。以首轮交付和语义改稿为主指标；方括号与 Markdown 加粗的等价展示不计故障。首次失败与修复复测分目录，不能覆盖或挑选成功试次代替首试。

以上修改在本文件中仅为方案，尚未声称提高真实成功率。
