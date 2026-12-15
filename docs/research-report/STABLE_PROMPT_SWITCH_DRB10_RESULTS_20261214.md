# 稳定版 SP2：十条新 DRB 的两轮交付与提示切换实验

> 本文合并两批相互独立的中文 DRB：6/15/24/33/47 与 3/13/21/39/44。DRB24/13 的“阅读提示”字面标记变化按用户指定的语义标准计为正确；原始 evaluator 的字面检查结果仍保留。

日期：2026-12-14（UTC）。代码：稳定版 `feature/report-multiturn-on-stable`，基线 `9296ed3` 加未提交的多轮实现。模型：配置中的 DeepSeek profile。每题首轮为新的独立线程和 1 万字档（估算验收 9,000–11,000）；首轮原生交付后，才在同线程提出一次局部改稿。所有题串行执行。

## 汇总

| 指标 | 结果 | 判定口径 |
| --- | ---: | --- |
| 首轮 prompt 正确 | 10/10 | 首轮请求含 Scaffold 报告提示，无多轮提示 |
| 首轮原生交付 | 8/10 | 交付绑定、终稿文件 SHA 均有效；候选文件不算交付 |
| 可执行的第二轮 prompt 正确 | 8/8 | 本轮真实 HumanMessage 和 Central 请求，含多轮提示、无首轮提示 |
| 可执行的第二轮局部改稿成功 | 8/8 | 新原生版本和新 SHA；目标章节追加两句话提示，旧文及其他章节 canonical 保留 |
| 两轮全流程完成 | 8/10 | 首轮失败的 33、39 不创建人工基线、不执行第二轮 |
| 全部已发出的 Central prompt 模式正确 | 42/42 次请求 | 按 observer 的 system prompt 检查；不等于全部子 Agent token 或报告质量 |

原始记录在 `local-storage/runs/stable-prompt-switch-drb5-new-trial2-20261214/` 与 `local-storage/runs/stable-prompt-switch-drb5-second-new-20261214/`。每题有 `query.json`、`events.jsonl`、`initial/metrics.json`、`central-interactions.json`；成功题还有 `local_edit/`、`original-sha-check.json`。`Reporter` 写作由宿主 writer pipeline 派发，不都表现为 Central 的 `sp_delegate`，所以轨迹表同时列出管线落盘草稿数。

## 逐题 Query、角色轨迹与结果

轨迹中 `Outline(plan/revise/review)` 是实际委派；`Reporter` 为宿主写作管线落盘草稿的数量，不推断其内部每个模型请求次数。多次 Outline 可能是初始规划、补充检索后的修订、最低验收或技术失败重试；不能仅凭次数判它“挑剔”。第二轮的 `Reporter(local_edit)` 是 Central 明确委派。Central tokens 是可观察 usage 汇总，未包含全部子 Agent 用量。

### DRB03

- 首轮 Query：中国金融未来的发展趋势，未来哪一个细分领域（例如投行、pe、固收等）更有上升空间
- 首轮调用：`Researcher → Outline(plan) → Researcher → Researcher → Outline(revise) → Outline(revise) → Outline(integrate_review)`；宿主 Reporter 管线已落盘草稿 10 份（含返修/废弃草稿）。
- 首轮：原生交付；377.0 秒；Central tokens 84,535；prompt 正确（5 次请求）；终稿 SHA `d76099d6f4…74b840`。
- 第二轮 Query：只修改现有章节【直接融资比重上升与金融结构的“历史性迁移”】（node_id=n2）：在该节末尾新增一个自然段，以【阅读提示】开头，用两句话提醒读者区分资料中的事实和报告作者的建议。只使用已经保存的材料，不新增检索、不改变章节树；保留该节其他原文和全部其他章节。
- 第二轮调用：`Central → Reporter(local_edit) → FINISH → 原生交付`；10.2 秒；Central tokens 18,074；prompt 正确（1 次请求）；新 SHA `1f0ccf938f…e7452f`。
- 正文范围：只变化 `n2`（指定 `n2`）；旧目标草稿为新草稿前缀=True，其他当前节点 SHA 不变，原首轮终稿 SHA 不变=True；语义“阅读提示”出现=True。字面 `【阅读提示】` 检查=True。

### DRB06

- 首轮 Query：请帮我整理下目前全球具身智能发展的技术路线，以及各个路线的代表性公司，需要包括这些公司的技术路径，产品进度，商业化进度，融资情况，团队情况
- 首轮调用：`Researcher → Outline(plan) → Researcher → Outline(revise) → Outline(revise) → Outline(integrate_review) → Outline(integrate_review)`；宿主 Reporter 管线已落盘草稿 9 份（含返修/废弃草稿）。
- 首轮：原生交付；362.0 秒；Central tokens 66,186；prompt 正确（4 次请求）；终稿 SHA `f6f9daf3f9…0d7b1a`。
- 第二轮 Query：只修改现有章节【具身智能是什么，为什么当下路线会分化】（node_id=n2）：在该节末尾新增一个自然段，以【阅读提示】开头，用两句话提醒读者区分资料中的事实和报告作者的建议。只使用已经保存的材料，不新增检索、不改变章节树；保留该节其他原文和全部其他章节。
- 第二轮调用：`Central → Reporter(local_edit) → FINISH → 原生交付`；9.0 秒；Central tokens 18,363；prompt 正确（1 次请求）；新 SHA `7a5b857959…4620a2`。
- 正文范围：只变化 `n2`（指定 `n2`）；旧目标草稿为新草稿前缀=True，其他当前节点 SHA 不变，原首轮终稿 SHA 不变=True；语义“阅读提示”出现=True。字面 `【阅读提示】` 检查=True。

### DRB13

- 首轮 Query：为我调研AI算法能否提升现有电子学读出时幅修正方法
- 首轮调用：`Researcher → Outline(planning) → Outline(revise) → Researcher → Outline(revise) → Outline(revise) → Outline(integrate_review) → Outline(integrate_review)`；宿主 Reporter 管线已落盘草稿 11 份（含返修/废弃草稿）。
- 首轮：原生交付；440.3 秒；Central tokens 86,401；prompt 正确（5 次请求）；终稿 SHA `13bd6a239f…4b2e30`。
- 第二轮 Query：只修改现有章节【结论摘要：能提升，但取决于失效模式、信息量与硬件预算】（node_id=n1）：在该节末尾新增一个自然段，以【阅读提示】开头，用两句话提醒读者区分资料中的事实和报告作者的建议。只使用已经保存的材料，不新增检索、不改变章节树；保留该节其他原文和全部其他章节。
- 第二轮调用：`Central → Reporter(local_edit) → FINISH → 原生交付`；9.5 秒；Central tokens 18,396；prompt 正确（1 次请求）；新 SHA `94dc042532…032602`。
- 正文范围：只变化 `n1`（指定 `n1`）；旧目标草稿为新草稿前缀=True，其他当前节点 SHA 不变，原首轮终稿 SHA 不变=True；语义“阅读提示”出现=True。字面 `【阅读提示】` 检查=False。

### DRB15

- 首轮 Query：收集整理目前世界上关于量子网络的研究，横向比较各课题组的相关工作，从以下几个维度，也可以不局限于这些维度：文章发表期刊或会议的等级，课题组成员和领导者的技术背景或学术头衔，课题组经费来源，课题组横向或纵向项目等维度，并为我评估出最有潜力的可以引领未来量子网络发展的十个课题组
- 首轮调用：`Researcher → Outline(plan) → Outline(integrate_review)`；宿主 Reporter 管线已落盘草稿 9 份（含返修/废弃草稿）。
- 首轮：原生交付；236.1 秒；Central tokens 14,164；prompt 正确（1 次请求）；终稿 SHA `fa510f5076…3fe19d`。
- 第二轮 Query：只修改现有章节【量子网络研究的技术版图与竞争格局】（node_id=n2）：在该节末尾新增一个自然段，以【阅读提示】开头，用两句话提醒读者区分资料中的事实和报告作者的建议。只使用已经保存的材料，不新增检索、不改变章节树；保留该节其他原文和全部其他章节。
- 第二轮调用：`Central → Reporter(local_edit) → FINISH → 原生交付`；7.6 秒；Central tokens 17,918；prompt 正确（1 次请求）；新 SHA `0432708716…3bf9c1`。
- 正文范围：只变化 `n2`（指定 `n2`）；旧目标草稿为新草稿前缀=True，其他当前节点 SHA 不变，原首轮终稿 SHA 不变=True；语义“阅读提示”出现=True。字面 `【阅读提示】` 检查=True。

### DRB21

- 首轮 Query：现在AI这么热门，我最感兴趣的就是人工智能在教育领域应用现状，实际能落地的场景还有在教育领域所面临的挑战，再就是反过来教育对培养人工智能高尖端人才的支撑作用如何强化，学校都有怎样的对应的培养AI人才的体系。
- 首轮调用：`Researcher → Outline(plan) → Outline(integrate_review) → Outline(integrate_review)`；宿主 Reporter 管线已落盘草稿 10 份（含返修/废弃草稿）。
- 首轮：原生交付；140.7 秒；Central tokens 13,950；prompt 正确（1 次请求）；终稿 SHA `e6df7eb65d…f3dbe9`。
- 第二轮 Query：只修改现有章节【从工具尝试到制度化的双重转向】（node_id=n2）：在该节末尾新增一个自然段，以【阅读提示】开头，用两句话提醒读者区分资料中的事实和报告作者的建议。只使用已经保存的材料，不新增检索、不改变章节树；保留该节其他原文和全部其他章节。
- 第二轮调用：`Central → Reporter(local_edit) → FINISH → 原生交付`；8.2 秒；Central tokens 17,999；prompt 正确（1 次请求）；新 SHA `74a337a4dc…3df7b8`。
- 正文范围：只变化 `n2`（指定 `n2`）；旧目标草稿为新草稿前缀=True，其他当前节点 SHA 不变，原首轮终稿 SHA 不变=True；语义“阅读提示”出现=True。字面 `【阅读提示】` 检查=True。

### DRB24

- 首轮 Query：如何增强自闭症学生课堂参与度？有哪些有效的策略可供选择？
- 首轮调用：`Researcher → Outline(plan) → Outline(plan) → Researcher → Outline(revise) → Outline(revise) → Outline(integrate_review) → Outline(integrate_review) → Outline(integrate_review)`；宿主 Reporter 管线已落盘草稿 9 份（含返修/废弃草稿）。
- 首轮：原生交付；320.3 秒；Central tokens 81,596；prompt 正确（5 次请求）；终稿 SHA `cb96bcac11…03f7b7`。
- 第二轮 Query：只修改现有章节【参与的多维含义与选择策略的判断标准】（node_id=n2）：在该节末尾新增一个自然段，以【阅读提示】开头，用两句话提醒读者区分资料中的事实和报告作者的建议。只使用已经保存的材料，不新增检索、不改变章节树；保留该节其他原文和全部其他章节。
- 第二轮调用：`Central → Reporter(local_edit) → FINISH → 原生交付`；7.6 秒；Central tokens 17,631；prompt 正确（1 次请求）；新 SHA `4c004e0955…662743`。
- 正文范围：只变化 `n2`（指定 `n2`）；旧目标草稿为新草稿前缀=True，其他当前节点 SHA 不变，原首轮终稿 SHA 不变=True；语义“阅读提示”出现=True。字面 `【阅读提示】` 检查=False。

### DRB33

- 首轮 Query：在微电子工艺中，金属薄膜的生长可以使用多种设备，物理气相沉积设备，化学气相沉积设备，电子束蒸发沉积设备，原子层沉积设备和分子束外研设备。为我调研在如今先进制程的芯片工艺中金属薄膜的生长运用到了上面哪几种设备？分别用来沉积什么金属薄膜？为什么选择它们呢？
- 首轮调用：`Researcher → Outline(plan) → Researcher → Outline(revise) → Outline(integrate_review) → Outline(revise) → Outline(integrate_review) → Outline(integrate_review) → Outline(integrate_review) → Outline(integrate_review)`；宿主 Reporter 管线已落盘草稿 8 份（含返修/废弃草稿）。
- 首轮：未交付；438.0 秒；Central tokens 66,319；prompt 正确（4 次请求）；终稿 SHA `无`。
- 第二轮：跳过。没有已接受首轮版本，不把失败候选当基线。review 长度估算：rv1=8377, rv2=8600；最终 acceptance=`blocked_user`。

### DRB39

- 首轮 Query：我是一名游戏开发，帮我分析一下不同类型游戏的用户群体画像
- 首轮调用：`Researcher → Outline(planning) → Researcher → Outline(revise) → Outline(integrate_review) → Outline(revise) → Outline(integrate_review) → Outline(integrate_review)`；宿主 Reporter 管线已落盘草稿 8 份（含返修/废弃草稿）。
- 首轮：未交付；365.4 秒；Central tokens 48,526；prompt 正确（3 次请求）；终稿 SHA `无`。
- 第二轮：跳过。没有已接受首轮版本，不把失败候选当基线。review 长度估算：rv1=8383, rv2=8959；最终 acceptance=`blocked_user`。

### DRB44

- 首轮 Query：国内城市轨道交通行业（主要指地铁）每年的碳滑板用量是多少？主要供应商的份额以及行业趋势分析
- 首轮调用：`Researcher → Outline(plan) → Researcher → Outline(revise) → Outline(integrate_review) → Outline(integrate_review) → Outline(integrate_review)`；宿主 Reporter 管线已落盘草稿 9 份（含返修/废弃草稿）。
- 首轮：原生交付；357.5 秒；Central tokens 48,033；prompt 正确（3 次请求）；终稿 SHA `44c685a106…a96951`。
- 第二轮 Query：只修改现有章节【碳滑板的产品定位与“用量”的三层口径】（node_id=n2）：在该节末尾新增一个自然段，以【阅读提示】开头，用两句话提醒读者区分资料中的事实和报告作者的建议。只使用已经保存的材料，不新增检索、不改变章节树；保留该节其他原文和全部其他章节。
- 第二轮调用：`Central → Reporter(local_edit) → FINISH → 原生交付`；7.9 秒；Central tokens 17,726；prompt 正确（1 次请求）；新 SHA `3fe77df4b1…d0a48e`。
- 正文范围：只变化 `n2`（指定 `n2`）；旧目标草稿为新草稿前缀=True，其他当前节点 SHA 不变，原首轮终稿 SHA 不变=True；语义“阅读提示”出现=True。字面 `【阅读提示】` 检查=True。

### DRB47

- 首轮 Query：2025 年，有哪些因素影响着旅客选择前往不同目的地旅游
- 首轮调用：`Researcher → Outline(plan) → Researcher → Outline(revise) → Outline(integrate_review) → Outline(integrate_review) → Outline(revise) → Outline(revise) → Outline(integrate_review) → Outline(integrate_review)`；宿主 Reporter 管线已落盘草稿 10 份（含返修/废弃草稿）。
- 首轮：原生交付；490.2 秒；Central tokens 47,303；prompt 正确（3 次请求）；终稿 SHA `beac03c173…30401e`。
- 第二轮 Query：只修改现有章节【2025年目的地选择的三个判断条件】（node_id=n2）：在该节末尾新增一个自然段，以【阅读提示】开头，用两句话提醒读者区分资料中的事实和报告作者的建议。只使用已经保存的材料，不新增检索、不改变章节树；保留该节其他原文和全部其他章节。
- 第二轮调用：`Central → Reporter(local_edit) → FINISH → 原生交付`；7.3 秒；Central tokens 17,784；prompt 正确（1 次请求）；新 SHA `1d56be3acf…22bee9`。
- 正文范围：只变化 `n2`（指定 `n2`）；旧目标草稿为新草稿前缀=True，其他当前节点 SHA 不变，原首轮终稿 SHA 不变=True；语义“阅读提示”出现=True。字面 `【阅读提示】` 检查=True。

## 现存问题与优先级

1. **首轮长度返修偶发不能交付（当前最直接的失败原因）。** DRB33 首稿 8,377 → 返修 8,600；DRB39 8,383 → 8,959，后者距离 9,000 下限仅差 41 个估算字。两者均 `blocked_user`、无终稿，按合同处理正确，但真实交付率受影响。此问题和 DRB47 的成功返修（8,367 → 9,023）一起保留为非紧急诊断 case，后续若修应看定向返修实际增量与选章，而非默默放宽验收。
2. **Outline 预算草案被拒后重复提交，增加耗时与 token。** 两批多题出现 `invalid_outline_tree`，常见为可写节点目标总和超出内部 3,000–4,000 预算。大多可在当前运行恢复；暂记为非紧急。必要的补研究修订和交付前验收不应作为多余调用删除。
3. **验收技术重试和提示文案仍可优化。** 部分成功题 `technical_failure_count` 大于零，DRB33 的 ASK_HUMAN 文案混入 advisory，真实阻塞原因不突出。应先按原始事件区分模型返回异常、树校验与长度问题，再决定是否调整；不把告警一概算失败。
4. **测试范围有限。** 两轮第二轮只测了同一种已保存材料下追加提示段，未覆盖结构改稿、新检索补证、复杂只读问答；正文事实和引文真实性尚未逐条人工核对。语义通过不等于完整报告质量通过。

## 网页实际体验：两条独立新会话

为查 UI，另在**本 checkout 的独立网页实例**实际运行 DRB3 与 DRB21；这两次不并入上面脚本十题的交付率或 prompt 比率。网页入口 `http://123.59.6.243:2131/login`，Gateway 8231、Frontend 3231，使用本 checkout 的独立数据目录；原 2127 服务未用于本次页面检查。登录账户仅属于此实例，凭据保存在被 Git 忽略且权限 0600 的 `backend/.deer-flow/ui-test-auth/login.txt`。页面运行脚本为 `frontend/ui-live-drb-check.mjs`；截图、原始 Query 和浏览器观测在同目录的 `3/` 与 `21/`。

网页首轮 Query 是“请生成一份完整的调研报告，约一万字：”加上各题原始 DRB Query；第二轮两题相同：

> 只修改报告的第一个正文小节：在该节末尾增加一个“阅读提示”自然段，用两句话区分资料事实与报告建议。保留该节原文和其他章节，不新增检索。

在交付后，浏览器先勾选 **Continue this report** 再提交第二轮。以下是真网页新会话的观测，不是脚本 checkpoint 的回放。

| 网页 DRB | 首轮页面 | 第二轮页面 | 刷新、差异与下载 |
| --- | --- | --- | --- |
| 3 | 新会话 `a0fa8318-342d-4fe3-905e-f6b8265b7c4c`；约 472 秒出现 report-1.md、`Report delivered` 和版本 1；运行中看到 Researcher、Outline、17/17 章节写作进度 | 约 12 秒出现 report-2.md、`New version delivered`；显示改动章节“研究问题、判断框架与数据口径说明”，未沿用整篇章节写作进度 | 刷新后仍为版本 2；`t0001 → t0002` 差异为 +2/−0 行，绿色新增段落；420px 视口差异区 `scrollWidth=clientWidth=330`；下载 SHA `6f0000c559…5d0cff058`，与服务端正式终稿和版本快照相同 |
| 21 | 新会话 `2fd76d4e-b6a9-424f-a41a-9bd2b052698f`；约 510 秒出现 report-1.md、`Report delivered` 和版本 1；运行中看到研究、大纲和 19/19 章节写作进度 | 约 13 秒出现 report-2.md、`New version delivered`；显示改动章节“研究背景、问题结构与报告框架”，未沿用整篇章节写作进度 | 刷新后仍为版本 2；差异 +2/−0 行；420px 视口差异区 `scrollWidth=clientWidth=330`；下载 SHA `a86e221285…77c82adc`，与服务端正式终稿和版本快照相同 |

两题的报告文件清单在各自轮次都显示为折叠的 `Report files / View changes`，默认页面没有展开 `drafts/...` 路径。刷新后每轮保留自己的文件变化摘要和对应版本差异；当前版本下载按钮明确指向 report-2.md。两个浏览器运行均未捕获 JavaScript page error 或 HTTP 4xx/5xx。实际下载的 Markdown 含新增提示，下载文件与服务端 SHA 一致。截图见 `first-running.png`、`first-finished.png`、`edit-running.png`、`edit-refresh.png`、`edit-diff.png`。服务器上的无头 Chromium 没有中文字体，截图中的中文显示为方框；DOM 文本和下载正文是中文，故截图只用于布局/颜色检查，中文排版需在用户自己的浏览器再看。

可直接打开：

- DRB3：`http://123.59.6.243:2131/workspace/chats/a0fa8318-342d-4fe3-905e-f6b8265b7c4c`
- DRB21：`http://123.59.6.243:2131/workspace/chats/2fd76d4e-b6a9-424f-a41a-9bd2b052698f`

独立实例已转到 tmux 会话 `sp2_stable_ui_20261214`，并在转移后验证登录会话和版本 2 页面仍可读取。用户浏览器还没有人工确认；此处描述的是自动化真实浏览器检查。
