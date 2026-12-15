# 稳定版上的首轮/改稿提示分离

## 基线与范围

- 开发目录：`/data1/lyx/StackPlanner2.0_stable_20261209`。
- 分支：`feature/report-multiturn-on-stable`，基线 `9296ed3`。
- 选择性移入旧版 `6d67c8b` 的报告版本模块、条件 skill、API 和相关 UI；未整体合并旧分支。
- 保留稳定版首轮入口、固定补研、Outline 阶段协议、三模型/三字数档、模型适配和原生验收。
- 本次没有提交、推送或更新他人的运行服务；真实实验使用独立目录和 SQLite 检查点。

## 模式如何切换

`backend/packages/harness/deerflow/sp/report/context.py` 在每次 Central 请求前，
通过 `turns/adapter.py::central_context` 验证当前用户消息的显式报告绑定和成功交付快照。

| 状态 | Central 提示 | 行为 |
| --- | --- | --- |
| 尚无有效交付、首次报告、首轮澄清续答 | 原 `REPORT_CENTRAL_PROMPT` | 稳定版 Scaffold 报告生命周期 |
| 已有有效交付，当前消息显式绑定该报告 | `report-dialogue-routing` skill 替换首轮报告提示 | 根据本轮要求改稿、问答或版本操作 |
| 普通消息，没有绑定报告 | 保留原提示 | 不强制进入改稿 |

切换只改变当前模型请求，不修改共享 graph 的 system message，也不按聊天轮数判断。
改稿请求只向模型投影本轮消息及已验证的版本上下文；网页和检查点仍保留完整历史。
多轮 skill 放在 `skills/report-multiturn/`，不进入首轮公共 skill 目录。
若当前消息明确绑定报告但绑定无法验证，或首轮提示无法被改稿 skill 确实替换，middleware 会停止该模型请求，避免静默落入首轮提示；普通未绑定消息仍使用首轮路径。

## 改稿路径

- 已有章节的小改动由局部 Writer 读取和精确替换，宿主准备独立版本副本。
- 真正章节树变化由 Outline 处理；新增证据仍通过原生 gap/Researcher 路径。
- GitAgent 是报告版本协调角色，可选，并非执行 Git 命令或每轮必调。
- 保存成功交付后再发布版本；失败/取消保留上一成功版本，验证原版本 SHA。
- 只读问答和整版复用不要求 Writer 或 Researcher。
- 保留证据、引用、文件绑定、当前轮显式长度约束与原生缺稿校验。

主要代码：`sp/report/turns/{adapter,store,local_edit,tools}.py`；
共享接入点：`hooks.py`、`context.py`、`entry.py`、`acceptance.py`、原有动作处理器。
稳定版 `hooks.py` 按接口逐块接入，保留新版本独有逻辑。

## 网页使用

首轮从零生成并原生交付后，在输入框上方勾选“继续修改这份报告”，再提交局部要求。
不勾选的普通提问不附加报告绑定。每个成功改稿轮的聊天消息下显示对应版本的红绿差异；
下载保持干净 Markdown。报告副本的文件清单默认折叠，复制文件数不表述为正文修改处数。
局部改稿不显示继承自首轮的整篇章节进度。失败、取消和只读轮明确标注没有新交付。

浏览器检查时发现并修复：`available:false` 响应没有 `versions`，消息列表仍访问 `.find` 会使普通聊天崩溃。
已加分支判断及回归用例。

## 离线验证

执行工具链为旧目录的已有虚拟环境，但 `PYTHONPATH` 显式指向新 checkout，导入源码来自本目录。

```bash
cd /data1/lyx/StackPlanner2.0_stable_20261209/backend
export PYTHONPATH="$PWD/packages/harness:$PWD"
/data1/lyx/StackPlanner2.0_multiturn/backend/.venv/bin/python -m pytest \
  tests/test_sp_report*.py tests/test_report*.py tests/test_outline*.py \
  tests/test_invalid_tool_call_repair_middleware.py \
  tests/test_qwen_response_shape_trace.py tests/test_config_example_yaml.py -q
```

前端：`pnpm test`、`pnpm check`。
浏览器：隔离前端 `127.0.0.1:3129`，全 API mock，
`PLAYWRIGHT_BASE_URL=http://127.0.0.1:3129 PLAYWRIGHT_SKIP_WEB_SERVER=1 pnpm exec playwright test tests/e2e/report-dialogue.spec.ts --workers=1 --reporter=line`。

已验证：前端 641 项单元测试通过；浏览器 6 项通过，覆盖显式绑定、普通消息、逐轮差异、
手机宽度长行换行、刷新恢复、失败/取消/只读状态、文件折叠、旧进度隐藏和角色展示。
`pnpm check` 与后端最终汇总在实验结果文档中记录。
最初浏览器启动失败与后续两项页面检查失败均有实际排查，未作为通过结果计入。

## 五题真实实验

用户追加授权后运行 `backend/scripts/evaluate_report_prompt_switch.py`：
DRB 09、11、22、31、42，保留仓库中文原题，统一稳定版一万字档，DeepSeek，串行。
每题三个阶段：首轮生成；成功交付后在第一个可写章节末尾增加一个【阅读提示】自然段；只读问答。
没有成功交付则跳过后续阶段，不导入候选冒充首轮成功。

结果目录：`local-storage/runs/stable-prompt-switch-drb5-20261210/`。
每轮保留 query、原生 ledger/正文、Central 工具交互、耗时/token、模式标记和提示 SHA。
观测包装器只记录模型请求所用提示，不改变执行结果。
评估与正文 diff 在执行后进行，预期保留范围不作为隐藏评估答案传入模型。

离线通过不等于真实改稿质量通过；五题结果另行汇总。稳定版三个 DeepSeek 字数档保留原上下限，并允许一次有界的原生长度内容返修；超出一次后仍按原生失败路径留存候选，不自动重试或放宽验收。DRB 实跑与返修范围细节见 [2026-12-14 稳定性修复记录](STABLE_MULTITURN_STABILITY_FIX_20261214.md)。
