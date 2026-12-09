# 这轮实验后的鲁棒性判断（2026-12-06）

## 判断

**不能说 SP2 整体更鲁棒，也不能据这几轮断言代码使它整体退化。** 复杂研究改稿的**实测完成率仍不稳定**：2026-12-05 的一条有效 C5 试次首次 Writer 写稿并交付；之后两条开启详细轨迹的 C5 试次都在 Outline 阶段被拒，未到 Writer，主动取消。对照试次的模型别名、思考模式配置、提示和事件采集并不完全相同，样本量也小，不能把结果差异归因于某一条提示。与此同时，旧成功版本没有被失败候选覆盖；宿主校验正确拒绝无效结果，这一层保护仍有效。

**这轮确实发现了更多具体失败方式。** 其中一部分是此前 H-03 的复发，一部分是过去没有记录到的 Outline 输入决定、历史草稿处置、取消状态与本地模型配置问题。发现更多问题不等于证明“新增代码引入了更多问题”：更复杂的任务、独立重跑和更详细的取证提高了暴露率。简单局部编辑仍可快速交付，但本轮出现重复引用，说明交付状态与正文质量需要分开看。

## 问题定位

| 优先级 | 实测现象 | 代码位置与目前判断 |
| --- | --- | --- |
| P0：复杂任务无法稳定交付 | 原 C2/C5 曾因 Writer 没写指定草稿而失败。12 月 5 日一条 C5 复测首次 Writer 成功，另两条在 Outline 阶段失败，尚无法测出新提示是否稳定降低 Writer 缺稿。 | `sp/report/hooks.py` 的 `_accept_writer_locked` 只发现并拒绝缺稿；`report-node-revision/SKILL.md` 已收紧读取与落稿顺序。原 C5 的 15 次读取、`finish_reason=length` 是已记录的失败轨迹；12 月 5 日成功试次缺少逐次工具事件，不能声称读取次数下降。 |
| P0：Outline 的多轮树提交仍不稳定 | 一条试次在研究后重复对 `u6` 执行 `apply_to_plan`，又把已经删除的 `n17` 放入 `removed_node_ids`。另一条在研究前把 `apply_to_plan` 绑到 gap ID，修复时又对退休草稿 `d15` 提交冲突处置。两条都未交付。 | `ledger.py:727` 的输入决定校验、`tree.py:365` 附近的节点删除校验、`writing.py:349` 的草稿处置校验均按现有规则拒绝。`packets.py:358` 传入完整旧树、历史草稿、`applied` 输入及 `unapplied_input_ids`；Outline 仍可能把历史字段当成本次增量。`report-revision-plan/SKILL.md` 与 `hooks.py` 的研究后提示只能帮助特定阶段，最后一条受控试次在研究前出错，未触发新增的研究后说明。不能靠放宽校验掩盖它。 |
| P1：取消后报告轮次仍显示执行中 | 两个 C5 调试试次的 run 已 `interrupted`，head/active 仍为 t0005，但各自 t0006 仍是 `executing`。旧 t0005 均通过 `ReportTurnStore.verify()`。 | `turns/adapter.py:333` 的 `finalize_run` 有取消时 `store.end(..., status="cancelled")` 的路径；需追查 Gateway 取消后的图收束是否调用该路径，尤其是中断发生在 Outline 子代理运行中时。此处已证实的是状态不一致，尚未证实具体断点。 |
| P1：本实例模型配置曾触发 DeepSeek 400 | 12 月 5 日一个试次在 Writer 前收到 `reasoning_content` 续传 400。 | 本地忽略的 `config.yaml` 原写 `supports_thinking: false`，却未显式传 `thinking.type=disabled`；`models/factory.py` 只在有 `when_thinking_disabled` 设置时发送关闭参数。本开发实例补上该项后，模型实例检查显示 `extra_body.thinking.type=disabled`，后续试次未复现 400。该现象不证明所有部署均有同一配置问题。 |
| P2：引用与改稿精度 | 已存资料补引用的独立试次 9.8 秒交付，材料数不变，只改 n10，正文却把同一来源写成 `[1][1][1][1]`。C2 补证交付后，同节点内超出“补一小段”的范围并改写原句。 | 主要在条件 Writer 局部修改指令及模型产物验收范围；目前宿主校验关注文件、版本与结构，不对相邻文本做语义精度断言。评估应在执行后比较同节点目标外文字和重复引用，不把它变成线上审查 Agent。 |
| P2：UI 与可观察性边界 | 首轮文件刷屏已有真实页面回归证明修复；当前报告下载入口与刷新恢复也验证过。复杂任务的 run `success` 与报告 turn `failed` 仍可能同时出现；若只看运行状态会误判交付。 | UI 修复记录见 `UI_FIX_RESULT_20261204.md`。报告交付需同时检查 turn 状态、head、原生终稿及 SHA。前一轮复测入口仅请求 `stream_mode=values`，因此没有持久化 Writer 逐次工具事件；入口现已改为 `values,custom`，最后试次可看到 Outline 工具事件，但未走到 Writer。 |

## 本轮量化结果与边界

| 场景 | 实际结果 |
| --- | --- |
| C5 首次写稿成功试次 | run `7ff8daac-2aa7-4f15-b4ed-80cd57392dec`，396.9 秒、2,417,624 token，t0006 accepted。Outline → Researcher → Outline → Writer 一次 → Outline 验收。只有 n11 canonical SHA 变化，旧版 SHA 保持。 |
| C5 调试试次 A | run `fbd64361-2c12-486d-b39f-87c351a3202c`，790 秒、4,709,316 token 后取消；研究后两次 Outline 拒绝，未到 Writer。 |
| C5 调试试次 B | run `3987a8fd-3d46-425c-abc9-3712e0e439da`，345.9 秒、2,416,626 token 后取消；研究前两次 Outline 拒绝，未到 Writer。 |
| 已存资料补引用 | run `ef7d4202-ae40-46e5-af34-307250632288`，9.8 秒、53,510 token，Central → Writer local_edit，t0003 accepted；引用重复四次。 |

相关离线测试 **145 passed**，说明宿主校验、离线排练和当前提示注入契约在这些用例中通过；它不代表复杂模型任务稳定通过。逐字 Query 与原始 run 索引见 [FIXED_QUERIES.md](FIXED_QUERIES.md)，详细过程见 [H01_FOLLOWUP_20261205.md](H01_FOLLOWUP_20261205.md)。原始运行记录仍在本 checkout 的 `backend/.deer-flow/`，此目录的截图、输入文件和重复导入产物按用户要求清理。
