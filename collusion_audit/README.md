# 围串标审核运行入口

标准 `run` 入口默认请求文本聚焦模式，可在环境文件中用 `COLLUSION_TEXT_FOCUS=0` 关闭。请在新批次中核对实际引擎、阅读记录和未核事项，详见[交接手册](../docs/COLLUSION_HANDOFF.md)。

请从[交接手册](../docs/COLLUSION_HANDOFF.md)开始。

- `setup.sh`：安装本checkout独立后端环境。
- `run_audit.py prepare/check/ingest/run`：显式原件清单、持久MinerU快照、原生规则任务及并发/恢复。
- `rules.json`：M01–M15九个通用字段。
- `requirements-extra.txt`：实测额外依赖。

本目录下的实际项目、原件、结果和轨迹均被Git忽略，不随源码分发。

在线黑盒轨迹采集（HarnessSFT 数据回流）：在进程环境或 `--env-file` 中设置 `SP_RECORD_INTERFACE_CALLS=1`，每次规则运行会在对应的 `MXX/attempt_XXX/` 目录内额外无损落盘 `interface_calls.jsonl`（中枢及所有子智能体的真实 OpenAI wire 请求/响应，含完整 `tool_call_id`、`action_id`、`session_id`）和 `subagent_outcomes.jsonl`；未设置时零开销。


分册投标预处理：`python -m app.experiments.collusion_audit.split_bids --inputs inputs.json --workspace NEW_WORKSPACE` 接受显式排序的投标分册（bid文档用parts:[{source,label},...]代替source）。PDF页面拼接为一份完整投标书，报价表仍单列；原件字节、分册顺序、页码映射和连接处渲染核验独立留存。每份正文视图PDF单独建MinerU知识库；M10/M11/M12的计算与原文工具自动路由至哈希校验的originals-manifest.json，避免将拼接程序的元数据、字体或结构当成投标特征。未启用预处理的项目沿用既有行为。

折扣报价表允许折扣(%)、折扣率(%)、综合折扣率(%)同义表头；原单元格完整保留。开标表缺包号时，要求独立封面项目/企业/包号、配套明细品目与服务名共同佐证，输出带出处的范围关联，不写回或改造原PDF，也不把参考预算基数当实际报价。

本机HTML兼容：报告撰写时不再自动重复展开超大初始语义候选正文，完整候选及双端出处仍在原始结果文件；本轮阶段证据、词级疑点、报价与局限保持。已有文本池仅做按原值去重，二级替换导航示例使用既有完整来源入口。智能体仍自主补读、选择角色和收尾，不增加JSON修复。
