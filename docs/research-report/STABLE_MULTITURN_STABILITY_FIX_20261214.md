# 稳定性修复与复测

日期：2026-12-14 UTC
分支：`feature/report-multiturn-on-stable`，基线提交 `9296ed3`；代码改动尚未提交。
实验数据保存在 `local-storage/runs/` 下的独立目录。

## 修复

### Follow-up 提示不再静默回退

`SPReportContextMiddleware` 验证当前用户消息的报告绑定后才可切换提示。现在显式绑定存在、但交付快照不能验证时，或改稿提示没有实际替换首轮 `REPORT_CENTRAL_PROMPT` 时，会拒绝当前模型请求并留下错误，而不是用首轮 Scaffold prompt 继续运行。无绑定的普通消息仍走首轮路径。

测试覆盖有效绑定、Gateway 风格消息 ID/运行元数据、普通未绑定消息、无有效交付的绑定，以及投影不修改历史消息。

### 首轮长度验收失败允许一次定向内容返修

DeepSeek `contract_for_band()` 仍使用原本的 90%–110% 全文估算验收界限，现开启已存在的一次原生 Outline/Writer 内容返修。长度检查仍使用 `mixed-word-estimate-v1`，不表示真实 Word 实测；没有截断或无限重试，返修后仍不合格就按原有 ASK_HUMAN 路径保留候选。

返修范围依据宿主记录的估算差额和节点估算选择最小的一组章节：短报告只在被选节点补充必要分析，超长报告只压缩被选节点的重复/可选内容，其他已完成章节保留原草稿。任务附带当前估算、目标估算和变更幅度，不要求 Writer 对整篇补齐或压缩。现有用户显式提交 `length_auto_revision=false` 的合同仍按其配置停止自动长度返修。

## 新复测结果

原首次失败结果保留在 `stable-prompt-switch-drb5-20261210/` 和 `stable-prompt-switch-drb5-followupfix2-20261210/`；以下是相同固定 DRB query 的新独立试次。

| DRB | Query | 新试次交付 | 估算长度 | Central tokens | Agent / 提示 |
| --- | --- | --- | ---: | ---: | --- |
| 11 | 碳钢缓蚀剂类别及 Raman/IR 活性，复合剂逐组分分析 | 是，SHA `90fabfba…4e631` | 9,383 | 63,300 | 4 次首轮提示观测正确；Researcher → Outline plan → Researcher(g1–g3) → Outline revise → Outline acceptance → finish。首稿已达标，未触发返修。 |
| 22 | 艺术人才多元就业、评价体系、知识产权/文化消费及国际经验 | 是，SHA `e3a451ca…91fd4f` | 10,267 | 86,131 | 5 次首轮提示观测正确；Researcher、Outline、Writer 和一次验收后交付。首稿已达标，未触发返修。 |
| 31 | 中外博物馆教育现状、分类与未来趋势，中国部分详写 | 是，SHA `ac04c5b0…6988a8` | 10,931 | 29,405 | 2 次首轮提示观测正确；Researcher → Outline → 写作 → 一次验收后交付。首稿已达标，未触发返修。 |

三题新试次均在 9,000–11,000 的估算范围内交付，结果为 3/3。首次三题未交付的原始记录没有覆盖。此次成功反映生成输出存在波动；由于都没有触发新返修逻辑，不能称为定向返修已由真实失败 case 验证。

DRB09 和 DRB42 的 follow-up 也有新诊断。DRB09 局部 Writer 改稿产生新 SHA 并出现 `【阅读提示】`，简短只读未派 Writer/Researcher 且 SHA/head 不变。DRB42 首次 follow-up observer 显示首轮提示的记录仍保留；之后在同一已交付会话的新只读轮实际观察到改稿提示，成功归档为只读，SHA/head 不变且无子 Agent。故本次证明保护与切换路径能工作，但 DRB42 首次提示异常的根因尚未复现清楚。

## 长度返修诊断

启用长度返修后的首个 DRB11 新试次曾首稿估算 8,982。旧返修任务导致 Outline 重写全部章节，返修结果降为 8,057，仍失败。原始失败完整保存在 `stable-prompt-switch-drb5-lengthrevision-20261214/11/`。

随后改为定向返修：宿主根据估算差额选择最小章节集合，并要求其他章节保持原稿。DRB11 的后续独立试次首稿直接达标，未触发返修；所以真实返修分支仍需一个实际触发的 case。现有离线测试验证了章节选区和返修任务内容。

## 离线验证与边界

- 提示、长度、验收聚焦测试：80 passed。
- Ruff 与 `git diff --check`：通过。
- 字数是 `mixed-word-estimate-v1` 估算，不是 Microsoft Word 实测。
- 真实复测只覆盖固定五题中的指定复测 case，不能证明任意 Query 都落盘；SHA 不代表事实正确，也不代表所有未改段落 canonical 相同。
- DRB09 长只读摘要曾重复检查并耗尽动作预算。短只读探针通过不能替代复杂只读问答质量测试。

## 2026-12-14 follow-up prompt 残留修复

五题两轮新试次最初显示：四个已交付 case 的局部编辑虽由 Reporter 实际执行并生成新版本，observer 却看到首轮 Scaffold prompt。后续检查确认提示投影需要递归处理完整 system message content；此前逻辑不能覆盖任意嵌套的文本块，也无法可靠发现嵌套块中的首轮 prompt。

`SPReportContextMiddleware` 现对字符串、列表、元组和字典递归替换及检查 prompt。已验证 follow-up 如残留 `REPORT_CENTRAL_PROMPT`，或没有 `<report-followup-mode>`，会 fail closed。`test_sp_report_prompt_modes.py` 增加嵌套内容块测试。实验 observer 同步记录 `SystemMessage.content` 与 `SystemMessage.text` 的 prompt 命中情况，避免只看其中一个视图。

复测使用四个已原生交付 DRB case 的独立 checkpoint 副本，各新增 `【续测提示】` 段落。稳定版 checkout 显式通过 `PYTHONPATH=backend/packages/harness` 导入；四次都由 Central 调用 Reporter，创建新原生版本，SHA 改变，目标段落存在，且 observer 记录首轮 prompt=false、改稿 prompt=true。每轮细节见 [五题两轮结果记录](STABLE_PROMPT_SWITCH_DRB5_RESULTS_20261214.md) 的 2026-12-14 新试次小节和 `local-storage/runs/stable-prompt-switch-followup-verified-20261214/`。

其中有一次未设置 `PYTHONPATH` 的诊断错误地导入旧 checkout，导入路径由堆栈确认；该次无效运行保留在 `stable-prompt-switch-followup-diagnostic-20261214/`，不纳入四次通过统计。正确设置导入路径后再运行。

更新后的聚焦测试为 125 passed；Ruff 与 `git diff --check` 通过。此结果证明固定四个 follow-up case 的提示切换和局部编辑通过，不足以证明 DRB09 首轮可交付或任意复杂 Query 都能成功。
