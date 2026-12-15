# 稳定基线与多轮版本对比

## 结论

后续开发以 `9296ed378220bd3509f76eb1896484c93c8163bf` 为基线，本地分支为
`feature/report-multiturn-on-stable`。旧多轮版本为 `6d67c8b`。
两者共同祖先为 `f94e066`；从共同祖先计算，旧版有 67 个独有提交，新基线有 4 个。
这不是同一版本，也不是新基线已经包含旧版全部功能的关系。

“首轮用原报告流程，交付后用改稿 prompt/skill”的方向可行。
但切换提示必须配套版本、工具和生命周期支持，不能只复制 skill 文件。
本次只检查代码、建立本地分支和记录；未迁移实现、合并或推送。

## 新基线保留什么

- 三种模型配置：DeepSeek、Qwen3.8-27B、Qwen3-30B-A3B。
- 中文全文一万、两万、三万档与模型各自正文预算。
- 原报告生命周期：预研究、Outline 初始规划、固定补研、Outline 汇总、节点写作、宿主验收。
- Outline 分阶段提示、工具协议与模型适配修复。

上述流程与师兄描述的 scaffold 首轮流程对应。仓库并没有一个以
`ScaffoldAgent` 命名、独立执行整个流程的 Agent；当前是 Central 配合原生报告宿主和角色执行。
两次 Outline 指规划和汇总，宿主验收还可能再调用一次 Outline，不能混为重复规划。

## 旧版 GitAgent 实际实现

| 环节 | 代码位置（相对旧 checkout） | 行为 |
| --- | --- | --- |
| 当前消息绑定 | `frontend/src/core/threads/report-dialogue.ts:62` | 给选中报告的消息附上 `report_dialogue`，普通消息不强制进入改稿 |
| 进入多轮模式 | `backend/packages/harness/deerflow/sp/report/turns/adapter.py:38` | 检查显式绑定、已接受交付、版本哈希和正在执行的轮次 |
| Central 条件上下文 | `backend/packages/harness/deerflow/sp/report/context.py:135`、`turns/adapter.py:305` | 注入多轮路由 skill、当前版本与最新需求；裁去本轮之前的模型消息上下文，历史聊天仍保留在页面/检查点 |
| GitAgent 角色配置 | `backend/packages/harness/deerflow/sp/report/turns/tools.py:206`、`:235` | `perception` executor 加 `report_profile=git_agent`；更换 system prompt，只提供版本工具 |
| GitAgent 的工具 | 同文件 `build_tools` | `report_inspect_version`、`report_prepare_turn`、`report_reuse_version`；不写正文、不调度其他 Agent |
| 版本准备与发布 | `backend/packages/harness/deerflow/sp/report/turns/store.py:190`、`:317`、`:339` | 冻结已接受报告，复制独立工作版本，校验 SHA，成功后发布；失败不覆盖旧交付 |
| 工作副本恢复 | `backend/packages/harness/deerflow/sp/report/turns/adapter.py:141` | 绑定工作副本、派生本轮需求、恢复原生 ledger；首轮长度约束不自动带入改稿 |
| 简单局部改稿 | `backend/packages/harness/deerflow/sp/report/turns/local_edit.py:19`、`:216` | 直接 Writer，专用 skill 与读取/精确替换工具，不必调用 GitAgent |
| 结构/证据变化 | `turns/adapter.py:106`、`skills/report-multiturn/report-dialogue-routing/SKILL.md` | Outline 调真实章节树；新证据登记 gap 后走 Researcher、Outline 汇总 |

这里的 GitAgent 是应用内报告版本管理角色，不是每轮建立 Git 代码分支或执行 Git 命令。
旧版目前也不是每轮必调 GitAgent：简单局部编辑、结构编辑和只读都有直接路径。
部分宿主错误文本仍写“requires GitAgent handoff”，但直接 Writer/Outline 会先准备副本；
这些文本不能证明该角色实际执行过。

## 旧版是否已完全切换 prompt

没有。`backend/packages/harness/deerflow/sp/runtime.py:889` 仍无条件追加
`REPORT_CENTRAL_PROMPT`。多轮路由 skill 由 `ReportContextMiddleware` 注入隐藏上下文消息。
因此 Central 同时能看到共享报告 system prompt 和多轮路由说明，并非互斥的两套模式。
GitAgent 和局部 Writer 的子角色 prompt 已做替换；Central 层仍需要明确分离。
这说明存在指令混用的风险，不能据此断言历史某次失败一定由它导致。

## 建议的迁移边界

1. 保留新基线的首轮提示、三模型适配、Outline 阶段提示、字数档与验收行为。
2. 移入旧版多轮快照、绑定、工作副本、成功发布、失败/取消归档及必要 API。
   对共享文件逐块接入，不能整体用旧版 `hooks.py` 覆盖新基线。
3. Central 依据宿主验证的状态选择互斥提示：尚未交付的首轮/首轮续答使用原流程；
   已接受报告且当前消息明确绑定该报告，使用改稿流程。普通任务保持原路径。
   在每次模型请求中按状态选择，避免在构建一次 graph 时固定后漏掉状态变化。
4. 改稿模式内保留分流：局部正文和旧材料补引直接 Writer；结构变更 Outline；
   新证据 Outline 登记 gap 后 Researcher、Outline；复杂历史版本需求可用 GitAgent；
   只读/整版复用不调用 Writer 或 Researcher。
5. 接入旧 UI 的版本选择、状态、正确下载和逐轮差异，保留新基线模型行为。

“不是第一次生成”不能按聊天消息序号判断。首轮澄清、首次生成失败后的继续处理，
都不等于已经有可改稿的成功交付。同一会话明确从零做另一份报告也不能误入旧报告修改。

## 验证顺序

- 首先固定新基线首轮的提示/工具/入口行为回归，确保未被迁移改变。
- 离线测试模式选择、版本 SHA、失败保留、旧版选择、只读、幂等和取消。
- 用同一份原生交付独立测试加段、删段、精简、旧材料补引、新证据和章节增删；
  检查本章范围外正文和其他章 SHA。
- 然后跑一份真实首轮加两轮修改，记录 query、配置、轨迹、耗时、token、刷新和下载。
- 比较不同版本时固定 query、模型、长度契约、并发和步数上限，不把配置差异算成修复收益。

## 本次新基线验证

- 确认导入路径来自本独立 checkout；Python 依赖复用原 checkout 的虚拟环境，
  通过 `PYTHONPATH` 显式选新源码，并未把旧源码当作新实现测试。
- 报告/Outline/相关恢复离线测试 631 项通过；额外证据 middleware、Qwen 响应与示例配置测试
  12 项通过，共 643 项。
- `stable-drb09-trial1-20261210`：模型调用前配置失败。旧 `.env` 使用 `LLM_API_KEY2`，
  配置要求 `LLM_API_KEY`。首次失败保留；第二试次只在进程环境映射变量，未改 `.env`。
- `stable-drb09-trial2-20261210`：使用新分支 `query.jsonl` 中完整中文题 9，DeepSeek，
  一万档，步数上限 1600、Writer 并发 6。498.7 秒后等待用户，未交付，无模型执行异常。
- 轨迹：memory_recaller 1 → Researcher 1 → Outline 规划 → Researcher 2 → Outline 汇总
  → Writer 8 个节点 → Outline 宿主验收 → ASK_HUMAN。
  14 个子任务均报告完成，8 个节点均有当前草稿，无缺章、无 GraphRecursionError。
- 停止原因：宿主估算全文 7,932，低于档位最低 9,000，`length_only_blocking=true`，
  `length_auto_revision=false`；接受状态 `blocked_user`。候选 SHA 校验通过，但不是已交付终稿。
- 子任务 token 4,473,562（含输入与输出），Central 最终消息累计 token 49,170，
  合计这两项为 4,522,732；不据此计算未经核实的费用。
- 候选涵盖关键词/单位、取向、取向平均、局域场和方法选择；人工抽读发现引言
  沿用“SAC 属于分子催化剂”的笼统前提，并把 `NoSymm` 与固定取向的关系写得过于绝对。
  这些是需验证的论证风险，未在本次进行完整来源事实核验或外部质量评分。
- 与旧 DRB09 的 query 和长度要求不同；旧网页上限 100，新评测上限 1600。
  这一试次不能证明稳定性提高，也不能归因为旧多轮功能造成的失败。
- 网页启动/刷新/下载与两个 Qwen 的真实生成尚未测试。未修改或重启已有运行服务。

原始记录位于本 checkout 的 `local-storage/runs/stable-drb09-trial*-20261210/`。
