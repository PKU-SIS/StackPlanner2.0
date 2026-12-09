# 本次真实多轮试次（持续更新）

日期：2026-12-02。产品代码未修改；真实请求通过本 checkout 的页面实例提交。下面的“通过”只针对列明的检查，不等于事实准确率全面通过。
八条本次实际提交题面的逐字记录和对应 run ID 见 [固定 Query 与 run 索引](FIXED_QUERIES.md)。数据库核对原会话全部第 1–6 轮与仓库 `REQUESTS.json` 对应题面逐字相同；本次新执行其中第 5、6 轮。
六个有原生交付的相邻正文差异保存在 diffs/（附件已清理）；两条新检索失败轮没有新终稿，所以没有伪造正文 diff。

## 原会话第 5、6 轮

会话：`e3a4520f-ec82-4a92-9944-24ff8388fdda`。两轮逐字使用 `docs/research-report/prompt-precision-20261125/REQUESTS.json` 的第 5、6 项，页面勾选“Continue this report”。提交前 head 为 t0004/r4。前两次现有报告试验的原版 SHA 已在 [README.md](README.md)。

| 轮次 | run ID | 页面与原生结果 | 实际角色/工具 | 耗时、完整 token | 正文及范围判定 |
| --- | --- | --- | --- | --- | --- |
| 5 删除交接复核段 | `05d5c75d-6acc-41ee-801c-c15987124241` | success，t0005/r5 已交付；SHA `e949152a7b820d64c97e86a8c144cb2caf4ceb2817fb66d4a667870a93c2d2a6` | Central → Writer（内部 `reporter`）一次；find sections、read section、replace text、read section | 14.313 秒；50,066 tokens | r4→r5 按行只有一个删除块：完整【交接复核建议】自然段及空行移除；【迁移演练建议】逐字保留；其它原有正文行相同。只有 n12 canonical 草稿 SHA 变化。 |
| 6 三项重构 | `23880e68-745c-4843-80a2-060c0a84a1bc` | success，t0006/r6 已交付；SHA `9461bdda594227a42de511642dcb6e0bd6e77f755aa8ce1ff5a65d16d2055b99` | Central → Writer 一次；find sections、read section、replace text、read section | 32.036 秒；59,302 tokens | r5→r6 按行只替换【迁移演练建议】目标行；用加粗“准备/执行/交接”标了三项，覆盖流程、数据附件、独立读取和人员交接；已删除的交接复核段未复活；其它正文相同。只有 n12 canonical 草稿 SHA 变化。三项仍挤在一段，格式与显著精简程度有争议。 |

第 6 轮浏览器首次登录后跳到 `/workspace/chats/new`，自动化脚本等待精确 `/workspace` 超时，**没有提交请求**；调整等待条件后只提交了一次第 6 轮。磁盘与 run 数据均只有一次新交付。此项是自动化等待条件错误，不计模型失败。

## 复杂任务独立会话

会话 ID 见 COMPLEX_THREAD_ID.txt（附件已清理）。通过 API 创建全新线程，使用 `report_pilot_entry.import_prefix(..., through=2)` 从原会话已接受 t0001/t0002 导入；原会话源文件 manifest 复核不变。新会话的 t0001/r3、t0002/r4 分别映射原 r1/r2，且网页能显示“Continue this report / Current version 2”。此独立会话**没有重跑首轮**；导入的原生终稿在新会话分别命名为 `report-1.md`、`report-2.md`，报告目录名与终稿编号不同。

| 场景 | run ID | 目前结果 |
| --- | --- | --- |
| 已存资料补引用 | `f16ccb42-606d-462f-aaf3-6b175d7bcd8a` | success，t0003/r5 原生交付；36.846 秒、64,259 tokens。Central 只派 Writer 一次，读取 section 和已存材料，没有检索；r4 `report-2.md` → r5 `report-3.md` 只替换 3.1 一行，在综合判断附近加了 `[1]` 和材料支持范围说明。**问题：句尾重复 `[1][1]`**。 |
| 至少两份新官方资料补证 | `609f436d-6448-4326-a01b-89562dbe8526` | **失败，未交付**。run 数据库为 `success`，但报告 turn `t0004.status=failed`，head/active 保持 `t0003`，终稿 `report-4.md` 不存在。耗时 864.679 秒、4,227,161 tokens。Central 初次直接派 Researcher 被拒（需先准备复杂改稿副本），准备后又一次被拒（需 Outline 登记 gap）；Outline 建 g5/g6，Researcher 实际检索并保存 4 份新 Microsoft Learn 材料 S16–S19，研究被接受；之后 Outline 汇总第一次因重复应用 `u4` 计划决定被拒。最终 n16 缺稿，受限修复未完成。页面显示 `Need your help`，可见三个选择并显示 `Turn failed; previous version preserved`。旧成功版本和原终稿未覆盖，未选择接受不完整阶段稿。 |

导入后的空聊天页面曾显示旧基线的 `Chapter writing · 11/11` 进度面板，属于独立观察到的 UI 表现，需判断它是历史完成摘要还是误导性的当前进度。结构增删及后续改稿使用下面的另一独立会话，与此处新资料补证失败隔离。

## 结构任务独立会话

会话 ID 见 STRUCTURE_THREAD_ID.txt（附件已清理）。同样从原会话前两版经 `import_prefix(..., through=2)` 独立导入，源 manifest 保持不变。新会话 t0001/r3、t0002/r4 为基线。

| 场景 | run ID | 角色、耗时/token | 核对结果 |
| --- | --- | --- | --- |
| 增加独立一级章 | `6d1e8241-052d-4423-a474-94d9f269d462` | Outline → Writer 三次 → Outline 固定验收；220.519 秒，732,739 tokens；无 Researcher | t0003/r5 原生交付，`report-3.md` SHA `c41636f9b8648176e21719608899dc44e848c6f1cc5e12f1f4f2b0fb92e708b4`。第三章与结论间新增第四章“试点与退出决策流程”和准备/验证/决策三小节，原结论顺延为第五章；11 个原有 canonical 草稿 SHA 全部保持，只新增 n17/n18/n19 三个节点；来源数仍 15。**篇幅不合格**：题面要求约 400–600 字，新章实际约 1,218 个汉字（不计空白后 1,548 字符）。 |
| 删除该章 | `dacf6724-0eef-48ce-81b6-af4a8a91f69e` | Outline → Outline 固定验收；133.428 秒，462,517 tokens；无 Writer/Researcher | t0004/r6 原生交付，父版为刚新增章节的 t0003，`changes.json` 明确 `removed_nodes=[n18,n17,n19]`、11 个旧节点 kept；终稿 `report-4.md` SHA `509b14b467c9c720104ba29cb652c02d7a590acf445ead2ef6a22fed37aa60d8`。终稿恰与加章前报告逐字一致，因为加章轮未改其它正文；不能只凭同一 SHA 断言整体回滚，版本父链和节点操作证明结构删除。 |
| 删除后局部改稿 | `49e6b19d-12a8-41bb-8f0c-2692d7b98733` | Central → Writer 一次；12.186 秒，41,087 tokens；无 Outline/Researcher | t0005/r7 以 t0004 为父版；`report-5.md` SHA `312d4ec56652459b1206f17a635724a3a64084c3f1d8875bf69e5c197e83d8ce`。只在 2.2 作者建议末尾补指定一句，旧章节不复活，目标外正文行相同。 |
| 研究后重组已有 3.2 | `418119e1-0ab4-48e5-973e-522b70a41ee5` | GitAgent profile → Outline → Researcher → Outline 修正 → Writer/固定修复；995.636 秒，4,051,997 tokens | **未交付**：研究保存 3 份新官方来源，但 n11 新草稿缺失，t0006 failed，head 仍 t0005。没有新终稿，因此“新资料进入正文”和“重组后范围保留”都未通过。详见下文。 |

### 两条研究任务的失败对照

第二条研究后重组试次最终也**未交付**：数据库 run 为 `success`，但 t0006 `status=failed`、版本 head/active 仍 t0005/r7，候选 r8 没有新终稿。耗时 995.636 秒、4,051,997 tokens。轨迹为 GitAgent profile（内部 `perception`）→ Outline → Researcher → Outline → Outline 修复 → Writer → Outline 固定修复 → Writer；没有生成可接受的 n11 新草稿。后台 `writer_pipeline.last_outcomes` 的原始错误是 `Writer did not create the host-assigned draft: .../r8/drafts/n11/d18.md`，页面给出“Need your help”，说明旧版本保留。此轮源码目录新增的官方来源 URL 为：

- `https://learn.microsoft.com/en-us/power-platform/admin/backup-restore-environments`
- `https://learn.microsoft.com/en-us/power-platform/admin/copy-environment`
- `https://learn.microsoft.com/en-us/power-platform/admin/manage-dataverse-auditing`

第一条新资料补证试次的候选 r6 新增 4 个 URL：上述 `backup-restore-environments`、`manage-dataverse-auditing`，另有 `https://learn.microsoft.com/en-us/purview/audit-log-retention-policies` 和 `https://learn.microsoft.com/en-us/purview/audit-search`。最终失败节点 n16 没有新草稿，`writer_pipeline.last_outcomes` 也是 `Writer did not create the host-assigned draft: .../r6/drafts/n16/d17.md`。两轮 Researcher 都保存了满足“此前未收录”的官方材料，**但没有任何新终稿可证明材料已用于正文**；不能把候选文件或研究结果写成补证完成。

两轮都先出现“直接派 Researcher 被拒，因为复杂多轮需先准备副本”，准备后又出现“pre-research 只允许首轮，需 Outline 注册 gap”的拒绝；Central 随后修正路由。Researcher 之后，Outline 首次汇总均因重复对当前输入执行 `apply_to_plan` 被拒，后续恢复推进到 Writer。两轮最后的 Writer 对失败节点都返回空文本，没有生成宿主指定草稿，程序进入受限一次修复后阻塞。这是**两次独立复现**；目前不能仅凭轨迹证明最初的 Outline 拒绝直接导致 Writer 空输出，需在后续小范围诊断中分开查因。两轮的已接受版本快照经 `ReportTurnStore.verify()`、原生 delivered 校验和磁盘 manifest 比对全部通过，旧成功版本未覆盖。

结构会话失败后重新打开网页，仍显示 `Current version 5 / Turn failed; previous version preserved`。点击历史最新成功卡 `report-5.md` 下载，得到 47,939 字节、SHA `312d4ec56652459b1206f17a635724a3a64084c3f1d8875bf69e5c197e83d8ce`，与 t0005/r7 终稿一致；失败候选没有冒充下载终稿。

代码定位：前两种委派拒绝分别来自 `backend/packages/harness/deerflow/sp/report/hooks.py` 第 431、509 行；Outline 重复决定校验在 `sp/report/ledger.py` 第 752 行；Writer 草稿文件缺失由 `sp/report/hooks.py` 第 1701 行判定。条件多轮路由提示在 `skills/report-multiturn/report-dialogue-routing/SKILL.md` 第 98–102 行。下一轮小范围诊断应分别检查 Central 为什么先越过准备/gap 顺序、Outline 为什么重复应用 u4/u6，以及 Writer 为什么在读取材料后没有保存宿主路径；保留本试次作为失败基线，不直接调低宿主校验。

刷新后的页面截图：新资料补证失败（附件已清理）、研究后重组失败（附件已清理）。截图运行环境缺少中文字体，中文呈方框；英文状态和版本号仍可核对。
