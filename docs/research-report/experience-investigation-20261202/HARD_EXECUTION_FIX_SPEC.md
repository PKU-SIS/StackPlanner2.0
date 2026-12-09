# 复杂报告改稿硬性执行问题修改 Spec

状态：实施中，C2/C5 各完成一次真实复测；H-01 首次空稿风险仍在。依据 2026-12-02 的 C2、C5 首次失败试次及当前源码；不把未证实的原因写成结论。原始 Query、run ID 和角色轨迹见 [固定 Query 与 run 索引](FIXED_QUERIES.md) 与 [COMPLEX_RESULTS_ANALYSIS.md](COMPLEX_RESULTS_ANALYSIS.md)，修订后的实际结果见 [HARD_EXECUTION_RETEST_20261204.md](HARD_EXECUTION_RETEST_20261204.md)。

2026-12-05 补充：C5 新独立试次首次 Writer 成功并交付；更严格的条件提示后续复测被 Outline 的 H-03 复发、历史删除节点错误，以及另一轮的 gap 决定和退休草稿处置错误挡在 Writer 前，故 H-01 仍不能宣布稳定修复。当前模型配置还暴露思考模式续传 400，详见 [H01_FOLLOWUP_20261205.md](H01_FOLLOWUP_20261205.md)。

## 目标与优先级

1. **P0：消除 Writer 缺稿造成的未交付（H-01）。** C2 的目标 n16 未写 `r6/drafts/n16/d17.md`，C5 的 n11 两次尝试未写 `r8/drafts/n11/d18.md`。两轮 Researcher 已保存新材料，但 turn 均 failed、无新终稿。成功标准是 Writer 写出宿主指定草稿，经原生校验形成新交付，且新材料进入目标正文；不得仅以 run 的 `success` 状态判通过。
2. **P1：消除两次越序委派（H-02）。** C2/C5 中 Central 先直接派 Researcher，被缺少 executing handoff 拒绝；准备副本后又以无 `report_gap_ids` 的 pre-research 请求被拒。两轮后来恢复并完成研究，所以这是无效调用与成本问题，尚无证据证明它导致 H-01。
3. **P1：消除研究后重复计划决定（H-03）。** C2/C5 首次研究后 Outline 再交 `apply_to_plan`，因当前 input 已应用而被拒；后续恢复。这也不是 H-01 的已证实根因。

## 固定复现与取证

| Case | 保留的首次失败 | 新复测试次的基线 | 要核对的目标 |
| --- | --- | --- | --- |
| C2：新增官方资料补 3.3 | 会话 `report-complex-20261202-3535f945`，run `609f436d-6448-4326-a01b-89562dbe8526`，t0004/r6 failed | 独立导入 C1 后已接受的 t0003/r5；使用原 Query，不从失败候选继续 | n16 草稿、至少两份新官方来源、3.3 正文与目标外保持 |
| C5：研究后重组 3.2 | 会话 `report-structure-20261202-dc0ad7b2`，run `418119e1-0ab4-48e5-973e-522b70a41ee5`，t0006/r8 failed | 独立导入 C4b 后已接受的 t0005/r7；使用原 Query，不从失败候选继续 | n11 草稿、新来源用于 3.2、3.1/3.3 与其它章节保持 |

首次失败的候选、ledger、debug trace 和终稿 SHA 保留只读。当前本地实例此前用过内存 `run_events`，旧 run 的事件若已丢失，不能声称从新事件库还原了当时的完整执行轨迹；以现存失败候选、试次文档和可读调试记录为界。复测另建会话与试次目录，不覆盖首次失败，也不手工补写候选草稿。

对每个 Writer 尝试先建立一条**脱敏的诊断记录**，仅记输入长度/条数、报告 ID、write key、node ID、指定路径、模型/工具名称、请求与响应 token、finish/stop reason、是否有 assistant 文本、是否有 `write_file` 调用、工具错误和草稿是否存在；不保存密钥、完整私人材料或隐藏推理。比较 C2 的失败 n16 与成功 n12/n17，以及 C5 的失败 n11 与同轮可用节点。特别核对失败节点分别含 26/33 条证据定位这一线索，但不能据此直接断定上下文溢出：既有 `last_stop_reason=None` 不是 token cap 证据。

诊断顺序：

1. 从 `hooks.py` 的 Writer 分支检查实际 `report_packet`、`report_write_key` 和 `draft_path`；从 `packets.py` 核对原请求、当前输入、节点 spec、证据 locator 与旧稿进入任务的内容及大小。
2. 对照委派调用和模型返回 envelope：若工具不可用或调用失败，定位工具绑定；若模型返回空内容且无工具调用，确认是否发生截断、上下文过载、格式约束冲突或 SDK 解析问题；若文件写到别处，定位路径绑定。用现有 trace 或离线重放证实具体分支后才修改。
3. 核对当前原生 Writer 提示和条件 `report-node-revision` 技能的实际拼接/适用范围。该技能主要描述局部改稿，不能预设为两个原生节点失败的根因。

## 拟修改范围

### H-01：Writer 缺稿

- **先定位再选最小修复。** 若证实是复杂节点负担与指令冲突，优先收紧**条件多轮**的任务说明或节点提示，让 Writer 先完成目标节点的可支持正文、按已分配路径 `write_file`，再返回简短 envelope。不得删掉必要证据 locator 或降低引用/材料校验；任务包必须仍能让 Writer定位新资料与适用条件。若证实是工具绑定、序列化或路径问题，仅修该故障点并写针对性回归，不改公共执行器的默认首轮行为。
- 保留 `hooks.py` 的缺稿、空稿及宿主路径校验。不能把空响应视为成功、自动造草稿、凭旧稿冒充新研究结果，或新增无上限重试。现有一次修复/失败收束仍按当前机制处理。
- 增加离线回归：给定空响应且无 `write_file`，turn failed、旧 head 和旧终稿 SHA 不变；给定正确路径草稿，原生接受且可核对新材料引用；给定写错路径仍拒绝。用真实失败节点的**脱敏/最小化**任务包复现，而非用只含一条证据的简单 Writer 任务冒充覆盖。

### H-02：复杂轮委派顺序

- 只调整已绑定报告的条件路由说明 `skills/report-multiturn/report-dialogue-routing/SKILL.md`：存在已接受大纲且需要新证据时，先使独立工作副本进入 executing，再由 Outline `report_task=revise` 登记 gap；Researcher 只能接收已登记 gap ID 的 `metadata.report_gap_ids`。明确“无 gap ID 的 pre-research 仅属于首轮无树场景”。普通现有章节局部改稿仍走 Writer；独立章节树变更仍走 Outline；GitAgent 只有在复杂要求确需其准备/调解时才使用，不能恢复每轮必调。
- 对照 `turns/adapter.py` 注入的当前状态与 `hooks.py` 前置校验，确认条件技能确实进入 C2/C5 的 Central 上下文。若技能未加载，修加载/绑定问题；若已加载，修指令的前置条件与调用示例。保留 executing handoff 和 gap 校验。
- 离线场景分别断言：简单编辑无 Researcher/Outline；已有大纲的新检索在 Outline 登记 gap 前无 Researcher 委派；Researcher 委派带正确 gap ID；结构编辑可直接 Outline 准备。复测 trace 不应再出现这两类拒绝。

### H-03：Outline 重复决定

- 研究后 Outline 必须把旧树里的历史 `user_decisions` 当作已应用记录；本次提交的 `user_decisions` 只包含 `unapplied_input_ids` 对应的新决定。`packets.py` 已同时传当前树文本、带 `applied` 标志的输入和 `unapplied_input_ids`；先检查条件任务说明/树模板如何要求模型用这三者，再做最小提示修订。必要时仅在**已绑定的研究后 Outline 任务**中给出清楚的增量说明，不改变首轮树 schema。
- 保留 `ledger.apply_user_decisions()` 的重复拒绝。不要通过删除旧决定、静默去重或放宽校验来掩盖重放。
- 离线回归：同一 input 首次 `apply_to_plan` 后，Researcher 返回、Outline 再交新树时 `user_decisions=[]`，旧决定在 ledger 中仍仅一条；真正新的未应用 input 仍能提交一次；重复决定候选仍被拒。真实 C2/C5 复测 trace 无重复拒绝。

## 验收与交付物

每次复测固定原 Query，保留新的 run/turn/版本 ID、完整角色和工具轨迹、耗时、token、材料来源列表、目标正文 diff、目标外 canonical SHA 与旧版终稿 SHA。评估仅在执行后进行，预期结果不进入 Agent 上下文。必须同时满足：

1. 新 turn 为 accepted，head 指向新版本，原生终稿可下载；失败候选不覆盖旧版。不能只看数据库 `runs.status`。
2. C2 3.3 和 C5 3.2 确实使用至少两份此前未收录的官方资料，引用贴近被支持的具体判断；抽查资料能否支持所写结论。C2 的 3.3 其余文字和其它章节保持；C5 的 3.1、3.3、其它章节及已删除章状态保持。
3. Writer 在宿主指定路径落稿；研究前无越序 Researcher 请求，研究后无重复 `apply_to_plan` 拒绝。若 H-02/H-03 已修而 H-01 仍失败，单独报告，不把路由恢复误写为交付成功。
4. 相关离线测试、格式检查通过；输出实际代码 diff、每个失败根因的证据与未解决边界。原始失败试次与修复复测试次并列保存。

优先做离线诊断和最小修订，再串行运行 C2、C5 两条真实复测。不要增加审查 Agent、字数硬门槛、额外护栏或循环重试；不改变首轮默认提示、公共执行器和历史版本。真实模型调用使用当前会话授权与实例配置，不从交接文档推断额外授权；本 spec 本身不启动模型请求。

## 2026-12-04 实施记录与待证实点

- UI 修复先作为独立提交 `fcba0e6` 推送到 `origin/feature/report-experience`；本节修改在该提交之后、仅留本地工作区。
- 只读重建失败节点任务包：C2 n16 约 25,246 字符、26 条 evidence，C5 n11 约 35,937 字符、33 条 evidence；C2 同轮成功的 n12/n17 分别约 10,771/6,393 字符。这说明失败节点更复杂，**不能单凭包长度判定模型上下文超限**。候选 ledger 显示 C2 n16 两次缺稿、C5 n11 两次缺稿，四次 `last_stop_reason` 均为 `None`；旧 run 的原始模型响应与工具轨迹不可从后来启用的数据库事件存储恢复。
- 已修改三个**条件多轮**技能：Central 的新研究委派顺序、Outline 研究后仅提交 `unapplied_input_ids` 的决定，以及新 Writer 节点无旧稿时仍须写指定文件。未修改首轮默认提示、宿主顺序校验或 ledger 防重规则。
- `hooks.py` 的缺稿错误新增结果状态、摘要字符数、产物是否存在、声明路径数与 finish/stop reason 的脱敏诊断；它只增强下次失败的可观察性，仍拒绝未落稿任务。相关测试共 101 项通过，`ruff check` 和改动文件格式检查通过。
- C2 复测一次写成；C5 首次 Writer 读取 15 次材料后以 `finish_reason=length`、空 AI 正文、无 `write_file` 结束，宿主拒绝，原有 Outline 修复后的第二次 Writer 写出草稿并交付。C2/C5 均未复现 H-02/H-03 的拒绝；具体 run、资料、正文差异与用量见上述复测文档。
- **H-01 尚未宣称修复。** C5 再次出现首次缺稿，新增诊断证明了文件未写前存在多次资料读取及 length 结束，但不能仅凭它判断供应商上下文上限。C5 后追加的“证据足够先写”条件提示尚未真实复测。C2 同一节点的 3.3 原文被额外改写，内容范围也未全过。
