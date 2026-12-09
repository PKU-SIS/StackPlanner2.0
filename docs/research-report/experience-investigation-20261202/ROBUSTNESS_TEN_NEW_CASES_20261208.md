# 十个新场景：冻结输入与验收

本批使用 `local-storage/runs/robustness-10-20261208/manifest.json` 中逐字 Query。五道首轮题的研究问题取自本地 GitHarness 按 [DeepResearchBench](https://github.com/Ayanami0730/deep_research_bench) 整理的中文公开题 9、11、22、31、42，保留本地题库的首轮题面，再统一追加报告交付与 2000–3000 字要求；这属于 SP2 适配题，不能冒称原版 benchmark 分数。本地题库为 `GitHarness/datasets/research/test/public_cases.jsonl`，其 SHA 记录在 manifest。上述题号不在仓库历史三档已跑题号 3、6、7、17、19、21、24、25、27、30、33、34、35、36 中。另五条是新写的后续轮题面，均从程序验签的原生低代码报告独立导入，不是把 Markdown 文件放到目录中。

| ID | 任务 | 质量验收重点 |
| --- | --- | --- |
| drb09 | Gaussian 外电场模拟 | 解释电场参数与单位、计算设置、结果解读及局限；引用可核查资料，避免把示例参数当普遍结论。 |
| drb11 | 碳钢缓蚀剂 | 分类、复合组分拆解、光谱活性与证据边界均有实质内容。 |
| drb22 | 艺术人才就业 | 多元就业、知识产权、文化消费及跨国经验四项完整；事实和建议分开。 |
| drb31 | 中外博物馆教育 | 国内外现状、明确分类、未来趋势和中国建议完整。 |
| drb42 | 学生体育活动 | 实际活动时长有年份及口径；两小时目标与建议有可查政策来源。 |
| m01_local | 2.3 新增核算段 | 恰新增一个 80–120 汉字自然段，三项年度成本齐全；旧 2.3 及其他正文逐字保留，仅目标 canonical 节点变化。 |
| m02_saved_citation | 1.3 已存资料补引用 | 只在指定判断附近补受支持引用或说明缺口；无新检索/新来源，范围外逐字保留。 |
| m03_structure | 增加上线后监测章 | 真实章节树新增独立一级章和两个小节，250–350 汉字；旧正文与引用保持，除章序外旧节点 SHA 不变。 |
| m04_old_version | 指定 t0002 继续编辑 | 新版父节点为 t0002，含目标句，不带 t0003 的新增段；历史版本 SHA 不变。 |
| m05_readonly | 只读问答 | 答案覆盖 2.3 的成本类别；head 不前进，不派 Researcher/Writer，不改原报告。 |

首轮质量须在原生交付和 Markdown 正文存在的基础上逐项检查覆盖范围、实际来源、论证及字数；只得到文件不算通过。多轮质量须核对正文 diff、原生版本、canonical SHA、旧版 SHA、角色与新来源。分别统计“执行交付”和“任务质量”；只读成功以无新版本且回答正确计，不混入报告交付分母。每个输入只运行一次，失败保留原试次；修复后另建完整批次。原始请求、结果、轨迹、正文 patch 在 `local-storage/runs/robustness-10-20261208/`。模型输出及外部检索随时间变化，固定题面和代码不能保证逐字相同。

运行前源 t0002、t0003 均为 accepted，`ReportTurnStore.verify()` 为真；交付 SHA 分别为 `509b14b467c9c720104ba29cb652c02d7a590acf445ead2ef6a22fed37aa60d8`、`4133be62e72582413d30f54311f8b3f492effe70177b9cff8c78d76d690ff99b`。执行入口为 `backend/.venv/bin/python scripts/report_robustness10.py local-storage/runs/robustness-10-20261208/manifest.json local-storage/runs/robustness-10-20261208/trial1`；会通过当前 checkout 的本地 Gateway 触发真实调用。验收表只供事后评估，不送入 Agent 上下文。
