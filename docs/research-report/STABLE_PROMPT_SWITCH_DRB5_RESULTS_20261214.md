# 稳定版首轮/改稿提示切换：5 个 DRB 实验

> 本文前半部分记录的是 2026-12-10 的旧试次。2026-12-14 的新一轮五题、两轮实验及后续提示修复验证追加在文末；新旧试次的结果不要合并计算。

日期：2026-12-10 至 2026-12-14（UTC）
代码基线：`feature/report-multiturn-on-stable`，`9296ed3` 加本工作区未提交改动。
实验：DeepSeek，1 万字档，串行；从原生首轮生成开始。只有原生交付通过后才运行局部改稿和只读探针。
原始数据：`local-storage/runs/stable-prompt-switch-drb5-20261210/` 与 `local-storage/runs/stable-prompt-switch-drb5-followupfix2-20261210/`。

## 判定标准

- 首轮：Central 请求包含稳定版 `REPORT_CENTRAL_PROMPT`，不包含 `<report-followup-mode>`。
- 后续：必须看到本轮新增 HumanMessage 和至少一个 Central 请求；Central 用改稿 skill。无效的零调用不算通过。
- 局部改稿：原生交付成功、正文 SHA 改变、指定的 `【阅读提示】` 标记出现；检查工具调用是否为 Reporter/Writer 路径。
- 只读：有本轮模型请求，原生只读归档成功，不派 Researcher/Reporter，报告 SHA 和活动版本不变。
- token 数为 checkpoint 中可观察到的 Central message usage 汇总，不含可可靠分解的全部子 Agent 用量，不能作为总账单。

## 五个 case 的实际输入与首轮结果

| DRB | 固定用户 Query | 首轮时间 | Central tokens | 调用轨迹摘要 | 原生交付 |
| --- | --- | ---: | ---: | --- | --- |
| 09 | 在计算化学这个领域，我们通常使用Gaussian软件模拟各种情况下分子的结构和性质计算，比如在关键词中加入'field=x+100'代表了在x方向增加了电场。但是，当体系是经典的单原子催化剂时，它属于分子催化剂，在反应环境中分子的朝向是不确定的，那么理论模拟的x方向电场和实际电场是不一致的。请问：通常情况下，理论计算是如何模拟外加电场存在的情况？ | 457.2 秒 | 49,519 | Recall Memory → Researcher → Outline(plan) → Researcher → Outline(revise) → Outline(integrate_review) → finish → present_files | 是，SHA `aa3ff234…028c90` |
| 11 | 请总结碳钢常用缓蚀剂种类，并分析每种缓蚀剂是具有拉曼活性还是红外活性。注意如果是复合缓蚀剂需要分别分析再总结。 | 348.4 秒 | 28,926 | Recall Memory → Researcher → Outline(plan，重复) → Outline(integrate_review，重复 3 次) → ASK_HUMAN | 否；没有用候选报告充当基线 |
| 22 | 中国的艺术生就业领域长期以来较为单一，主要集中在传统艺术机构、教育部门或文创企业。随着社会的发展，艺术与科技、商业、教育等领域的边界正在模糊，为艺术生提供了更广阔的职业发展空间。然请为我调研：艺术生如何突破传统就业领域的限制，实现多元化职业发展？当前社会评价体系如何影响艺术人才的发展空间与收入水平？知识产权保护与文化消费升级能否有效提升艺术人才经济待遇？不同国家在艺术人才社会地位提升方面有哪些可借鉴的经验与模式？ | 697.9 秒 | 97,815 | Recall Memory → Researcher → THINK → Outline(plan) → REPLAN → Outline(plan，重复) → Researcher → Outline(revise，重复) → Outline(integrate_review，重复 3 次) → ASK_HUMAN | 否；没有用候选报告充当基线 |
| 31 | 选题：中外博物馆教育的现状与未来趋势。要求1.分别总结国内外的现状与特点，特别是国外的现状要按代表性国家分别归纳。2.博物馆要进行分类总结，如按级别国家级、省级、市级、村级、或按国有和私人，分类要自成体系。3.结合科技发展趋势和教育理念发展，谈一下未来发展趋势，针对中国博物馆要详写。 | 396.8 秒 | 49,898 | Recall Memory → Researcher → Outline(plan) → Researcher → Outline(revise) → Outline(integrate_review) → ASK_HUMAN | 否；没有用候选报告充当基线 |
| 42 | 中共中央 国务院2025年印发的《教育强国建设规划纲要（2024—2035年）》指出实施学生体质强健计划，中小学生每天综合体育活动时间不低于2小时。目前中小学生每天综合体育活动时间是多少？什么因素影响了体育活动时间？如何制定相关政策来保证该计划的实施？ | 495.7 秒 | 49,165 | Recall Memory → Researcher → Outline(plan) → Researcher → Outline(revise) → Outline(integrate_review，重复 3 次) → finish → present_files | 是，SHA `97f4d46b…709279a9` |

首轮 5/5 都观察到首轮提示标记正确。原生交付 2/5（09、42）。其余三题以 ASK_HUMAN 结束，未交付；本实验不把“有候选文件”算成功，也不对失败候选做改稿。

## 后续对话探针

成功首轮后运行同一固定局部修改：

> 只修改现有章节【章节标题】（目标 node_id）：在该节末尾新增一个自然段，以【阅读提示】开头，用两句话提醒读者区分资料中的事实和报告作者的建议。只使用已经保存的材料，不新增检索、不改变章节树；保留该节其他原文和全部其他章节。

然后运行简短只读查询：

> 只读回答：当前被绑定的已接受报告 ID 和活动版本 ID 分别是什么？不要修改正文、不新检索、不生成新版本。

| DRB | 阶段 | 实际调用/结果 | 提示切换 | 版本与正文 |
| --- | --- | --- | --- | --- |
| 09 | 首轮 | Recall Memory → Researcher → Outline → Researcher → Outline → Outline 验收 → finish | 首轮提示正确，3 次 Central 请求 | `r1` 原生交付，原 SHA `aa3ff234…028c90` |
| 09 | 局部改稿诊断重放 | Reporter(local_edit) → finish → present_files；21.4 秒，18,281 Central tokens | 改稿提示正确，1 次中央请求 | `r2/t0002` 已交付，新 SHA `e86365c1…fbf23c`；增加标记 `【阅读提示】`。最初错误重放 0.1 秒、0 token、0 请求，明确判为无效，保留在原始目录 |
| 09 | 只读简短探针 | Central 直接回答，未调用子 Agent；13.9 秒，15,793 Central tokens | 改稿提示正确，1 次请求 | 只读 turn 成功，head 仍 `t0002`，SHA 不变。未派 Researcher/Reporter |
| 42 | 首轮 | Recall Memory → Researcher → Outline → Researcher → Outline → Outline 验收 3 次 → finish | 首轮提示正确，3 次请求 | `r1` 原生交付，原 SHA `97f4d46b…709279a9` |
| 42 | 局部改稿 | Reporter(local_edit) → finish → present_files；18.9 秒，19,662 Central tokens | 首次观测文件中唯一一次改稿请求仍带首轮 prompt，切换检查失败；实际 Writer 改稿和交付成功。随后用新一轮诊断请求确认：当前 bound user message 下为改稿 prompt（详见下文） | `r2/t0002` 交付，新 SHA `60795859…7117ddf24`，目标标记出现 |
| 42 | 只读 | Central 直接回答 ID，未调用子 Agent；7.7 秒，17,027 Central tokens | 首次观测仍为首轮 prompt；后续新一轮诊断请求确认改稿 prompt | 只读归档 `t0003`，活动 head 为 `t0002`，SHA 不变，无 Researcher/Reporter |

## 发现与边界

1. **实验入口的 checkpoint 续跑曾制造假成功。** 原始 DRB09 改稿、只读阶段只用 0.1 秒、没有本轮 HumanMessage、中央调用数/token 均为 0，却继承了首轮 delivered/SHA。根因是手写 evaluator 没有完全模拟 Gateway 的新用户轮生命周期：缺少 `fresh_user_turn_after_terminal`，并且同一 graph 对象被重复调用。现在 evaluator 每轮新建 graph、共享 SQLite checkpoint、标记 terminal 后的新用户轮，并把本轮 HumanMessage 与中央 prompt call 作为有效执行门槛。旧零调用记录保留且不算通过。

2. **改稿提示的隔离诊断结果是通过，但 DRB42 首次 follow-up 记录出现过不一致。** DRB42 首次实际局部改稿和只读请求的 prompt observer 显示首轮提示；我没有把这两行抹掉。之后在同一 thread/checkpoint 上执行独立诊断用户轮，observer 同时确认 `dialogue_active=true`、最新 state/model HumanMessage 带绑定、`<report-followup-mode>` 存在且首轮 prompt 不存在；Writer 不被派给只读问题。DRB09 的改稿和只读轮也分别观察到正确切换。因此本次能证明隔离 follow-up 路径可工作，但 DRB42 首次 run 为何没切换仍需独立复现，不能宣称五题所有实际后续切换均无异常。

3. **只读复杂任务暴露 Central 重复调用风险。** DRB09 最初要求概括第一节并区分事实/建议时，Central 连续发出 19 次 `sp_replan(inspect_version)`，耗尽 20 次动作预算，最后无法读取正文；这次失败原样保留。简化成读取绑定报告 ID 的新只读请求后，1 次中央请求完成归档，SHA/head 不变。只读简探针通过不能替代章节内容问答质量测试。

4. **首轮交付率偏低，且首轮有反复验收调用。** 本样本 2/5 原生交付；DRB11、22、42 有多次 Outline 验收/计划调用。它们不属于 prompt 切换的通过证据，后续应按既定 DRB 首轮流程单独分析 ASK_HUMAN 的实际原因。

5. SHA 只能证明文件变化/未变化，不能证明未指定范围完全保留或内容事实正确。本次核验了目标标记、原生交付绑定、版本 ID、SHA 和 Agent 路径；尚未对每份报告做完整 canonical 段落 diff、来源事实抽查或长只读问答评测。所有 token 是可观察到的 Central 用量，不是包含所有子 Agent 的完整费用账单。

## 实验入口修订

`backend/scripts/evaluate_report_prompt_switch.py` 现在按 Gateway 模式每个用户轮新建 graph，共用同一个 SQLite checkpoint；后续轮标记 `fresh_user_turn_after_terminal`。Metrics 明确记录本轮消息、中央模型请求、首轮/改稿 prompt、基线与最终 SHA、活动版本变化、目标标记与只读状态。首轮未取得原生交付则跳过 follow-up；不会自动导入失败候选。

验证：`test_sp_report_prompt_modes.py` 5 passed；Ruff 检查通过；`git diff --check` 通过。

## 2026-12-14 五题两轮新试次与提示修复复验

### 首轮生成

新试次位于 `local-storage/runs/stable-prompt-switch-drb5-two-turns-20261214/`。固定 DRB Query 与 1 万字档不变；首轮走 Scaffold prompt。只有首轮取得可验证原生交付的场景才执行第二轮。

| DRB | 首轮原生交付 | 用时 | Central tokens | 初始 SHA | 后续轮 |
| --- | --- | ---: | ---: | --- | --- |
| 09 | 否 | 430.6 秒 | 46,107 | 无交付 | 跳过；失败候选不作基线 |
| 11 | 是 | 257.4 秒 | 48,887 | `7cc68be8…fcc7faad` | 执行 |
| 22 | 是 | 420.8 秒 | 83,721 | `19e23558…8d84a32` | 执行 |
| 31 | 是 | 356.7 秒 | 49,997 | `0325210c…febe1` | 执行 |
| 42 | 是 | 311.5 秒 | 49,266 | `a81f64ee…5d0da` | 执行 |

首轮结果为 4/5 原生交付。DRB09 有重复 Outline 计划/验收调用后未交付。五题首轮 prompt observer 均记录 Scaffold prompt；这里的首轮通过只表示提示选择正确和是否原生交付，不代表报告事实质量已全面抽查。

### 原始 follow-up 观测与代码修复

同一批最初的四个局部改稿都成功生成 `【阅读提示】` 并交付新版本，但 prompt observer 显示首轮 prompt。不能以正文成功推断提示切换正确。原因定位为报告中间件只覆盖字符串及浅层结构，而真实 system message content 需要递归处理；同时 fail-closed 检查也必须检查完整嵌套 content。现在 `context.py` 递归替换和检查字符串、列表、元组、字典中的 prompt 块，并在首轮 prompt 残留或改稿标记缺失时拒绝请求。新增单测覆盖嵌套块。

修复后使用原 DRB11 已交付 checkpoint 做验证时，第一次命令没有显式设置 `PYTHONPATH`，堆栈显示它导入了旧 checkout 的 `context.py`，该次结果无效并保留在 `stable-prompt-switch-followup-diagnostic-20261214/`。之后显式设置 `PYTHONPATH=backend/packages/harness`，并验证实际加载路径为稳定版，才将结果计入下表。为避免复用已出现的段落标记，四个场景各新增独立的 `【续测提示】` 段落；每个复制的 checkpoint 单独保存，不覆盖原始首次 follow-up 记录。

| DRB | Agent 路径 | 用时 | Central tokens | 提示模式 | SHA 改变 | 新段落存在 | 结论 |
| --- | --- | ---: | ---: | --- | --- | --- | --- |
| 11 | Central → Reporter(local_edit) → finish → present_files | 8.9 秒 | 15,631 | 首轮=false，改稿=true | 是，`d6d3faf5…ec69f8` → `03ae155b…5f5f2a` | 是 | 通过 |
| 22 | Central → Reporter(local_edit) → finish → present_files | 8.5 秒 | 16,628 | 首轮=false，改稿=true | 是，`1da4bc3d…17ee77d` → `70e8479c…9f1b1c` | 是 | 通过 |
| 31 | Central → Reporter(local_edit) → finish → present_files | 10.2 秒 | 16,845 | 首轮=false，改稿=true | 是，`2d4d5868…c40308` → `31a380cf…d7ed8b67` | 是 | 通过 |
| 42 | Central → Reporter(local_edit) → finish → present_files | 7.5 秒 | 15,675 | 首轮=false，改稿=true | 是，`a52927ab…f8bd4ae` → `39c15da9…cfd4f` | 是 | 通过 |

本轮四个 follow-up 均有本轮 HumanMessage、1 次 Central 请求、真实 Reporter 修改和原生交付；新旧报告 SHA 不同，目标段落存在，提示模式检查通过。诊断 observer 同时记录原始 `SystemMessage.content` 类型为 `str`、其中首轮提示为 false、改稿标记为 true，和 `SystemMessage.text` 检查一致。每轮实际记录见 `local-storage/runs/stable-prompt-switch-followup-verified-20261214/{11,22,31,42}/local_edit--verified-fix/metrics.json` 及 `prompt-modes.jsonl`。

`DRB09` 没有可接受的首轮基线，未执行后续改稿。因此本批可报告首轮 4/5 交付；在可执行的四个 follow-up 中，提示切换及这个固定局部编辑均为 4/4。它不证明所有任务类型都稳定，也不取代未修改范围的完整 canonical 比较或事实核查。

### 复现与离线验证

四个 follow-up 重放使用：

```bash
PYTHONPATH=backend/packages/harness python backend/scripts/evaluate_report_prompt_switch.py \
  --worker --followup-only --edit-only --stage-suffix=--verified-fix \
  --edit-marker='【续测提示】' --output local-storage/runs/stable-prompt-switch-followup-verified-20261214/<DRB_ID> \
  --config <独立配置路径> --env-file <独立环境文件路径> --turn-timeout 1200
```

这是从原生已交付 checkpoint 副本续跑的诊断命令；没有导入或修改历史报告。运行时必须将 `PYTHONPATH` 指向本稳定 checkout。完整聚焦回归为 125 passed；Ruff 和 `git diff --check` 通过。

## 2026-12-14：五个未跑过的 DRB case，各两轮对话

本批使用新 case 6、15、24、33、47；不是前文 9、11、22、31、42 的重跑。数据目录为 `local-storage/runs/stable-prompt-switch-drb5-new-trial2-20261214/`。每题首轮从空白线程生成报告；只有拿到可验证的原生交付，才在同一线程执行第二轮。第二轮固定要求：只在首个可写章节（node `n2`）末尾增加一段两句话的 `【阅读提示】`，仅用已保存材料，不新检索，不改章节树，保留目标章节其他内容和所有其他章节。

### 固定首轮 Query 与子 Agent 调用

下表的序列按实际 `sp_delegate` 事件排列；重复出现表示确实再次委派，不是按 Agent 类型去重。`Outline × N` 包括首次规划、无效树修订、研究 gap 登记和交付前验收等调用。报告原生交付与否单独列出。

| DRB | 固定首轮 Query | 实际首轮子 Agent 调用顺序 | 首轮耗时 / Central tokens | 原生交付 / SHA |
| --- | --- | --- | ---: | --- |
| 6 | 请帮我整理下目前全球具身智能发展的技术路线，以及各个路线的代表性公司，需要包括这些公司的技术路径，产品进度，商业化进度，融资情况，团队情况 | Researcher → Outline → Researcher → Outline × 4（其中发生 `invalid_outline_tree` 字数预算拒绝，后续修复并完成验收） | 362.0 秒 / 66,186 | 是，`f6f9daf3…d7b1a` |
| 15 | 收集整理目前世界上关于量子网络的研究，横向比较各课题组的相关工作，从以下几个维度，也可以不局限于这些维度：文章发表期刊或会议的等级，课题组成员和领导者的技术背景或学术头衔，课题组经费来源，课题组横向或纵向项目等维度，并为我评估出最有潜力的可以引领未来量子网络发展的十个课题组 | Researcher → Outline × 2（首次树验证遇到字数预算问题，随后修订并交付） | 236.1 秒 / 14,164 | 是，`fa510f50…3fe19d` |
| 24 | 如何增强自闭症学生课堂参与度？有哪些有效的策略可供选择？ | Researcher → Outline × 2 → Researcher → Outline × 6（出现多次 `invalid_outline_tree` 预算/树校验拒绝，恢复后交付） | 320.3 秒 / 81,596 | 是，`cb96bcac…03f7b7` |
| 33 | 在微电子工艺中，金属薄膜的生长可以使用多种设备，物理气相沉积设备，化学气相沉积设备，电子束蒸发沉积设备，原子层沉积设备和分子束外研设备。为我调研在如今先进制程的芯片工艺中金属薄膜的生长运用到了上面哪几种设备？分别用来沉积什么金属薄膜？为什么选择它们呢？ | Researcher → Outline → Researcher → Outline × 7（字数预算树校验反复失败；定向长度修订后仍未通过长度验收，最终 ASK_HUMAN） | 438.0 秒 / 66,319 | **否**；无正式最终报告，未启动第二轮 |
| 47 | 2025 年，有哪些因素影响着旅客选择前往不同目的地旅游 | Researcher → Outline → Researcher → Outline × 7（初始章节树发生大量 `invalid_outline_tree` 字数预算校验拒绝；后续修订后交付） | 490.2 秒 / 47,303 | 是，`beac03c1…0401e` |

### 第二轮改稿结果

四个取得首轮原生交付的线程都执行了第二轮。实际轨迹均为 Central → Reporter（`local_edit`）→ finish → 原生交付；没有调用 Researcher 或 Outline。每轮只有一个 Reporter 局部编辑委托、一个 Central prompt 请求。首轮与第二轮 observer 均确认 prompt 模式正确；目标 node 的旧正文逐字保留，变化只是在末尾追加目标段落；未修改节点 canonical 内容保持不变。`original-sha-check.json` 显示首轮报告源文件 SHA 前后相同。

| DRB | 第二轮目标章节 | 用时 / Central tokens | 第二轮 SHA | prompt / 原生交付 | 目标标记 | 结论 |
| --- | --- | ---: | --- | --- | --- | --- |
| 6 | `具身智能是什么，为什么当下路线会分化`（n2） | 9.0 秒 / 18,363 | `7a5b8579…4620a2` | 改稿模式正确 / 是 | `【阅读提示】` 存在 | 通过 |
| 15 | 由 evaluator 选定首个可写章节（n2） | 7.6 秒 / 17,918 | `04327087…3bf9c1` | 改稿模式正确 / 是 | `【阅读提示】` 存在 | 通过 |
| 24 | 由 evaluator 选定首个可写章节（n2） | 7.6 秒 / 17,631 | `4c004e09…662743` | 改稿模式正确 / 是 | 输出为 Markdown `**阅读提示**`，没有按要求保留方括号标记 | 交付成功，严格格式验收未通过 |
| 47 | `2025年目的地选择的三个判断条件`（n2） | 7.3 秒 / 17,784 | `1d56be3a…22bee9` | 改稿模式正确 / 是 | `【阅读提示】` 存在 | 通过 |

DRB24 的新增段落语义符合要求，局部保留检查也通过；但固定输入要求的是字面标记 `【阅读提示】`，实际变成 `**阅读提示**`，因此不计严格通过。失败原样保留，没有通过重跑覆盖。DRB33 没有已接受首轮版本，故按规则跳过改稿；失败候选没有被导入或当作基线。

### DRB33 未交付诊断

DRB33 首轮的 Outline 多次提交未通过宿主 `invalid_outline_tree` 检查的章节树，错误包括节点 word budget 超出内部正文预算等。随后有界长度返修选择目标章节继续修订，但后续 review 仍记录估算长度低于用户合同下限；最终 ledger 的 acceptance 为 `blocked_user`，执行 `ASK_HUMAN`，没有生成已接受终稿。故这是首轮未交付，不是“有文件即成功”。日志中 Ask Human 同时夹带了部分 advisory 文案，用户看到的阻塞原因不够聚焦；这需要继续检查 ASK_HUMAN 汇总逻辑和长度/树预算的交互。现有证据不支持把问题归因于第二轮 prompt，也不支持放宽宿主缺稿或交付校验。

### 稳定性结论与复核边界

- 首轮原生交付 4/5（80%）；仅这四题有资格执行局部改稿。
- 可执行的第二轮原生改稿为 4/4；首轮/改稿 prompt 分离正确、源文件 SHA 未变、局部保留检查通过。
- 按固定标记的严格要求，第二轮通过 3/4；DRB24 有可见格式偏差。
- 因此本批整体不是“五题两轮全通过”：一题首轮失败、一题第二轮严格格式失败。
- 首轮反复 Outline 调用和预算校验失败是本批明显的稳定性成本；DRB33 表明长度合同修订仍不能保证收敛到原生交付。调用次数本身不是报告事实质量指标。
- Central tokens 是 checkpoint 中可观察的 Central usage 汇总，不含所有子 Agent 的完整 token/费用；报告内容未做全面事实核查。成功交付仅表示系统形成可接受版本，不代表内容事实均正确。

逐题原始 query、事件、Central 委派和快照见上述批次目录下各自的 `query.json`、`events.jsonl`、`initial/central-interactions.json`、`local_edit/central-interactions.json`、`metrics.json`、`ledger.json` 与 `original-sha-check.json`。
