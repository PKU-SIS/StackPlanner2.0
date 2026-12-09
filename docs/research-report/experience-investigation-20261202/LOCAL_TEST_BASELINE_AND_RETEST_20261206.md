# 本地落盘测试盘点与固定样本复测（2026-12-06）

本次通过本 checkout 的 Gateway API 自动执行，用户没有在浏览器中手动操作。原始请求、结果、审计和正文补丁在 `local-storage/runs/report-experience-20261206/`；本文只放文字记录。每次从原生 accepted 版本导入独立线程，原线程和历史版本不改。模型均为 `deepseek-v4-flash`，配置文件哈希 `5886c18ff17d51370fc65fe0e1673ce07952a734bc54c4e6b4348c48f7af9d55`。

## 有哪些可复现的本地测试

| 类型 | 已落盘入口 | 能检查什么 |
| --- | --- | --- |
| 离线协议与排练 | `backend/tests/test_sp_report_*.py`，本次选取 lifecycle、turns、writing、writer_first、recovery、multiturn_rehearsal、multiturn_cases 七组 | 宿主状态、版次、草稿/大纲协议；排练使用受控模型，不能代表真实写作质量 |
| 固定局部改稿 | `docs/research-report/prompt-precision-20261125/REQUESTS.json`、`CASES.md` | 六轮固定输入，其中前两轮可作导入基线，后四轮用于精度检查 |
| 固定复杂场景 | `experience-investigation-20261202/FIXED_QUERIES.md` | C1–C5 的逐字 Query 与历史运行标识；这次选已存资料补引用和 C5 新检索后重组 |
| 独立执行与审计 | `scripts/report_hardfix_retest.py`、`scripts/report_experience_audit.py`、`scripts/report_pilot_*.py` | 导入原生版本、跑一轮、记录 run/版次/token；再比较正文补丁、canonical SHA、来源和重复引用 |

本次选两条固定真实调用样本，因为它们分别覆盖简单 Writer 与 Outline→Researcher→Writer，且已有原生交付基线。结果只描述这两个样本，不外推为 SP2 总体成功率。离线基线七组 **150 passed / 31.72 秒**。

## 固定判定

- 执行成功：run 为 success，当前轮原生 accepted，head 前进，并通过 `ReportTurnStore.verify()`。
- 内容范围：目标节点 canonical SHA 变化；未要求的节点 SHA 不变；阅读正文补丁确认同一章内非目标段也保持。
- C1 质量：只给 3.1 综合判断补已有来源，来源数量不增，同一引用不连续重复，不夸大资料覆盖。
- C5 质量：保存此前未收录的至少两份官方资料并在 3.2 用到；3.2 按三个指定论证顺序组织，建议与机制事实区分；3.1、3.3、其余章节以及历史删章状态保持。原生 accepted 不能替代这些语义检查。
- 取消的运行记为“未交付”，不把候选副本里的 `final` 文件算成功。模型可恢复的工具拒绝单独记录为执行成本。

## 修复前基线

| 样本 | Query 与导入基线 | 原生结果 | 正文质量、角色与用量 |
| --- | --- | --- | --- |
| C1 | `saved_source.txt`，复杂会话 `report-complex-20261202-3535f945` 的 t0002 | `baseline-saved-source`，run `14a152ce-ba54-43c1-8f9b-b61a7b143e0f`，10.5 秒，t0003/r7 accepted，head 前进，两版 verify 通过 | Central→Writer local_edit，未调 Outline/Researcher；15→15 来源，仅 n10 canonical SHA 变化，补丁只改 3.1 综合判断；出现 `[1][1]`。63,597 token（lead 17,186 / subagent 46,411）。执行通过、质量未通过。 |
| C5 | `c5.txt`，结构会话 `report-structure-20261202-dc0ad7b2` 的 t0005 | `baseline-c5`，run `6c7f4e77-f39b-4e19-bab7-082c164d8af4`；226.7 秒时因反复拒绝主动取消，run interrupted，t0006 仍 executing，head t0005 | Outline→Researcher→Outline；保存 S16/S17 两份官方资料，但研究后 Outline 同时提交 node choices 与 `draft_dispositions`，宿主报 `invalid_node_choices`，未到 Writer，无新终稿。1,859,217 token。执行与质量均未通过。 |

修复前两样本中，原生交付 **1/2**，按固定内容要求通过 **0/2**。分母很小，且 C5 是达到高消耗后人工取消，不能解释成模型在固定截止时间内必然失败。

## 原因与改动

- C1 的 `turns/local_edit.py` 装载 `skills/report-multiturn/report-local-edit/SKILL.md`。原提示要求贴近论断补引用，却没有约束同一论断的重复标记；宿主校验只验证来源 ID 存在，语义排版不在其范围。本次在**多轮局部编辑提示**中明确同一来源在一个论断旁只标一次。
- C5 的 `draft_choices.py` 要求 node choices 恰好覆盖所有当前草稿，并拒绝与 `tree.draft_dispositions` 混用。研究前重写会使目标 n11 的旧草稿失去 current 状态；研究后 Outline 从旧树复制处置或继续把 n11 作为当前草稿，分别触发不同拒绝。本次先在条件多轮 Outline 提示中明确二选一，随后在研究后任务包列出**实时的当前草稿节点 ID**，要求只按该集合做 node choices，n11 的计划写作仍保留。没有改宿主校验、首轮默认流程或公共执行器。

## 复测

| 样本/试次 | 原生结果 | 正文与轨迹判定 |
| --- | --- | --- |
| C1 `postfix-saved-source` | run `077445ab-2ee9-4303-acb3-ae325dda24e1`，9.9 秒、53,223 token，t0003/r7 accepted，两版 verify 通过 | Central→Writer；15→15 来源，仅 n10 SHA 变化，补丁仍只改目标段，连续重复引用消失；同时明确标识体系只能得到资料中的所有者与命名维度支持。此样本执行与内容范围通过，引用断言较基线更准确。 |
| C5 `postfix-c5` | run `bceac51e-797d-4067-a5c5-912e41691322`，281.8 秒时因反复读取拒绝候选主动取消；run interrupted，head 仍 t0005 | 研究后改为 `Node choices must cover exactly all current drafts` 拒绝，未到 Writer。2,505,190 token。第一次提示修复没有解决 C5。 |
| C5 `postfix2-c5` | run `7b35b02f-0117-4d89-b134-2a82345f3c51`，296.0 秒、1,914,215 token，run error，t0006 executing，head t0005 | Outline→Researcher→Outline→Writer→Outline。Outline 经两次 `Node choices must cover exactly all current drafts` 拒绝后通过；Writer 首次写出 n11/d17。候选 c6 已形成并经 Outline 显式审查，但在最终 Finish 前命中 `recursion_limit=100`，故无正式交付。候选仅 n11 canonical SHA 变化，S16–S18 三份新资料进入 3.2；正文按三段重排且区分建议。候选质量有改善，成功率仍未改善。 |
| C5 `postfix3-c5` | run `e0972605-6774-43df-a910-b28e25f24fc7`，350.8 秒、2,598,206 token，反复拒绝后主动取消；run interrupted，head t0005 | 研究前仍有旧 input ID 拒绝，研究后多次把已失效的 n11 放入 `rewrite_nodes`，而实时 current 草稿只有其余 10 个节点。宿主持续报选择集合不匹配；虽有一次计划提交通过，后续汇总又回到相同错误，未到 Writer，无交付。说明增加实时 ID 的任务说明仍未稳定解决 C5。 |
| C5 `postfix4-c5` | run `5557f573-7311-43ae-a5b2-d4c1fc1db0bd`，181.9 秒、1,322,404 token，run error，t0006 executing，head t0005 | 新增错误诊断明确显示 `missing=[]; extra=['n11']; current=['n10', 'n12', 'n14', 'n15', 'n2', 'n3', 'n4', 'n6', 'n7', 'n8']`。Outline 下一次提交已通过，但委派 Writer 前碰到 `recursion_limit=100`，没有新终稿。精确错误帮助纠正了一次提交，却不足以让整轮交付。 |

`postfix-c5` 的失败也说明“二选一”提示不足以表达**研究前重写后当前草稿集合已经变化**。第三试次证明 Writer 首次落稿，但最终交付被图步数截断。第四试次重复将 n11 加入 `rewrite_nodes`，尽管实时列表中已无 n11。研究前任务包的补充通过 `test_sp_report_lifecycle.py` 的 42 项测试，真实效果未达预期。七组相关离线回归修后仍为 **150 passed / 32.54 秒**。

从首次 C5 基线到最终 C5 试次，正式交付仍为 **0/1 固定场景**；这次不能声称复杂任务成功率提高。C1 同题修前/后分别为“交付但重复引用”和“交付且无重复引用”，该项质量提高。两场景修后最新试次的正式交付仍是 **1/2**，固定内容判定 **1/2**。四次独立 C5 试次有不同模型轨迹，不能把一次进入 Writer 的候选质量当作稳定交付。

最终代码状态的相关离线回归（上述七组加 `test_sp_report_draft_choices.py`）为 **164 passed / 34.10 秒**；Ruff check 和 `git diff --check` 通过。真实调用轨迹与 token 保存在各试次 `trace-summary.json`，两条 C1 的 `audit.json` 与 `body.patch` 显示同一目标段的修前修后差异；C5 未交付试次的 `audit.json` 保留旧版已验证、head 未前进这一事实。

## 剩余问题

C5 的 Outline 会提交历史已删节点、未知旧 input/material ID、研究后已失效草稿 n11 等无效参数，虽有时自行恢复，却消耗大量 token。第三和第五试次最终撞到图步数上限；其他 C5 试次因反复纠错在 185–260 万 token 时取消。最新错误信息已指出多选的 n11，但完整规划仍要重复提交大树；应先减少 Outline 无效步骤并明确它与 Writer 的交接状态，再做同题付费复测。取消/错误后报告轮次仍显示 executing、run 已 interrupted/error 的状态不一致仍未修复。C1 的事实支持目前仅核对了已保存资料与正文措辞，未做独立来源逐条事实审计。
