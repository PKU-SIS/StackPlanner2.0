# 四轮报告运行检查（2026-12-02）

只读核查对象：会话 `e3a4520f-ec82-4a92-9944-24ff8388fdda` 的四个成功 run、各轮 `debug-trace`、`workspace-changes`、浏览器刷新后的会话页面，以及 r1–r4 原生终稿。没有启动新模型调用，也没有修改产品代码。下表 token 采用 run 记录中的**含子智能体**总量；聊天消息尾部的 Tokens 数字只汇总可见消息，口径不同。

## 每轮实际调度

| 轮次与请求 | run ID | 中枢及子智能体轨迹 | 完成时间 / 总 token | 终稿实质差异 |
| --- | --- | --- | --- | --- |
| r1 从零生成四章研究报告 | `4f0e4f01-fc3d-4f4f-a004-7224b0411784` | Central → memory_recaller 1 次 → Researcher 1 次 → Outline 1 次 → Researcher 补四个证据缺口 1 次 → Outline 定稿 1 次 → Writer（轨迹 actor 为 `reporter`）11 次写节点 → Outline 固定最低验收 1 次 → Central Finish。共 17 次子智能体调用，均标记 completed。 | 572.3 秒 / 2,137,398 | 生成 r1，四个要求的一级章节存在，原生交付成功。 |
| r2 在现有“退出迁移与验收”中加【迁移演练建议】段，只用已有材料 | `a0d322ef-a400-4e19-8d65-170a598e0cea` | Central → Writer 1 次：`report_read_section` → `report_read_material` → `report_replace_text` → `report_read_section` 核对 → Finish。无 Outline/Researcher/GitAgent。 | 30.6 秒 / 62,754 | 只插入目标段和空行；其余正文行相同。 |
| r3 加【交接复核建议】自然段，约 120–180 字，只用已有材料 | `a7f13b50-c80b-4aa1-b734-5aa2f00eaf19` | Central → Writer 1 次：`report_read_section` → `report_replace_text` → `report_read_section` 核对 → Finish。无 Outline/Researcher/GitAgent。 | 29.1 秒 / 51,832 | 只插入目标段和空行；该段含标记共 179 个字符，其余正文行相同。 |
| r4 把【迁移演练建议】整段精简为三条，保留交接段和此前正文 | `95ff8972-e698-4611-8a48-18c80bba08e9` | Central → Writer 1 次：`report_find_sections` → `report_read_section` → `report_replace_text` → `report_read_section` 核对 → Finish。无 Outline/Researcher/GitAgent。 | 20.4 秒 / 54,463 | 只替换目标段；【交接复核建议】等其它正文行相同。 |

这里的 Writer 是负责章节正文的报告子智能体，运行轨迹中使用内部 actor 名 `reporter`。Outline 管章节树和固定验收，Researcher 找并保存资料，Central 做选路和结束。这三次局部改稿都在现有章节内且明确禁止新检索，所以只调用 Writer 与交接文档的 Writer-first 预期一致。r1 中初次 `report_submit_outline` 曾返回 `invalid_outline_tree`（n6 的 relations 项结构错误）；同一 Outline 任务第二次提交通过，最终 run 成功。这是一次内部校验失败后修正，不能写成首轮从未出错。

## 页面上能看到什么

- 刷新后，r1 的页面有子任务卡、研究和草稿文件卡、`report-1.md` 下载卡，以及最后的交付消息。r2–r4 各有子任务卡、对应 `report-2.md` / `report-3.md` / `report-4.md` 下载卡和交付消息。可展开子任务的 `Execution steps` 查看执行步骤；主聊天默认只显示通用 `Executing subtask` / `Subtask completed`，不直接给出上述有顺序的角色总表。
- 四轮交付消息都写“报告最低验收已通过，交付当前最终报告”，并显示思考耗时及聊天消息 token。状态栏显示 `Report delivered`，继续改稿控件显示 `Current version 4`。默认视图没有明确突出最新 `report-4.md` 路径，也没有正文局部差异摘要。
- r1 的“已编辑 47 个文件”在聊天中铺开；r2–r4 折叠为相同的 `Report files / View changes` 卡。r3 与 r4 展开后分别为 124 与 140 个文件，后端和浏览器均显示不同路径，未发现 run 数据串轮。细节见 [README.md](README.md)。
- 页面尾部 Tokens 的 r1 约 77.0K、r2 约 18.8K、r3 约 17.8K、r4 约 17.8K，分别接近 run 中的 Central/lead token（76,965 / 18,849 / 17,761 / 17,760），**远低于**含子智能体的总量。`message-list.tsx` 的 per-turn 显示从可见 AI 消息汇总（第 724–744 行），`message-token-usage.tsx` 第 47–78 行按消息累加。用户若把这行“Total”理解为整轮成本，会低估；完整 run token 可从后端运行记录或调试轨迹查看。尚未检验页面顶部的独立 token 统计口径。

## 已发现的问题与判断边界

1. **已复现的 UI 问题**：r1 文件明细刷屏；r2–r4 的折叠卡文案无版本和修改位置；最新终稿入口不突出，历史版本卡容易误点。`workspace-change-badge.tsx` 的折叠条件漏掉首轮 `outputs/sp/` 路径。文件计数描述的是保存文件，包括版本副本，不代表正文修改处数。
2. **用量显示口径不清**：聊天尾部 `Tokens / Total` 对这四轮只反映可见消息汇总，未覆盖大部分子智能体用量。它与 run 总 token 的差距已由数据库与调试轨迹复核。这是用户理解耗时与用量时的明显误导风险。
3. **真实质量检查**：r2、r3、r4 均有目标位置改动，且按行比较没有改动其它原有正文。r4 的目标段由 669 字符缩到 602 字符，在同一自然段里用“其一/其二/其三”表达三项；若期望三条清晰独立的清单及显著压缩，这轮效果仍有争议，不能仅因原生交付成功判为完全合格。未做引文事实准确率的逐条外部核验。
4. **当前未证实的问题**：刷新后的页面没有发现同一终稿在子任务与交付区重复出现两张下载卡；`report-1.md` 在页面文字中出现两次，其中一次只是 r1 工作区文件列表。历史四版各有一张下载卡。局部改稿运行**中**是否仍显示整篇 Writer 进度、失败和取消的实时状态，这次只回看已完成会话，不能据此下结论。

核查方法：以每轮 `debug-trace` 的 `kind=subagent` 和工具步骤确认角色，分别读取各 run 的 `workspace-changes`，并以相邻原生 `final/report-N.md` 的 SHA 与按行 diff 检查正文范围。调试轨迹 `enabled=false`、`capture_level=baseline`，本次只作实际执行记录与界面显示核对；成本金额和资料事实准确率不在此检查结论内。
