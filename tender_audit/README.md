# 招标文件审核

给定一份已在 RAGFlow 建库的招标文件和一条完整审核规则，StackPlanner 检索相关条款、比较原文，交付一份 JSON 报告。批量输入里的每一项都独立执行，有自己的进程、记忆栈、证据账本和运行目录。同一份文件可以配多条规则，多份文件也可以放在同一批次。

入口为 `python -m tender_audit.run`。它直接调用后端的 `make_sp_agent`，独立于 DCC benchmark 的注册表和评测脚本。运行审核只需要后端、模型服务和 RAGFlow。

## 1. 准备环境

从仓库根目录执行以下命令。使用 Python 3.12 或更高版本和 uv。已有后端虚拟环境可直接激活，首次创建时执行第一行。

```bash
uv sync --project backend --frozen
source backend/.venv/bin/activate
export PYTHONPATH="$PWD:$PWD/backend:$PWD/backend/packages/harness"
python -m tender_audit.run --input tender_audit/examples/cases.json --output check
```

预期输出为 `Validated 2 case(s) offline`。默认只校验输入格式和编号，既不请求外部服务，也不创建批次目录。模型和数据集是否可用需通过实际运行确认。

首次使用时，tiktoken 需要加载 `cl100k_base` 词表，供上下文长度估算使用。离线机器请提前准备词表缓存，可通过 `TIKTOKEN_CACHE_DIR` 指定。运行离线回归使用以下命令，测试通过模拟模型和检索响应覆盖原生委派、恢复、验收和收尾。

```bash
python -m pytest -q tender_audit/tests
```

## 2. 配置服务

在 RAGFlow 中将每份标书分别放入一个数据集，完成解析和索引，确认 API Key 对该数据集有读取权限。检索按数据集过滤，`tender_name` 仅作为任务描述。若一个数据集混放多份文件，检索可能跨文件命中。

```bash
cp -n tender_audit/.env.example tender_audit/.env
mkdir -p tender_audit/local
cp -n tender_audit/examples/cases.json tender_audit/local/cases.json
```

在 `tender_audit/.env` 中填写以下变量。进程中已有的环境变量优先。

| 变量 | 含义 |
| --- | --- |
| `DEEPSEEK_API_KEY` | DeepSeek 模型服务密钥 |
| `RAGFLOW_API_URL` | RAGFlow 服务根地址或以 `/api/v1/retrieval` 结尾的完整检索地址 |
| `RAGFLOW_API_KEY` | RAGFlow API 密钥 |

默认加载 [config.example.yaml](config.example.yaml)。需要调整服务地址或模型标识时，复制为同目录的 `config.yaml` 再修改。首个模型为 DeepSeek Flash，`model` 是服务端模型 ID，`name` 是子代理引用的本地别名。保持思考模式、单步输出上限 8192 tokens 和 SDK 重试 0 次。上下文估算上限默认 1,048,576 tokens，可用 `TENDER_CONTEXT_WINDOW` 对齐服务端上限。

## 3. 编写输入

编辑 `tender_audit/local/cases.json`，将示例中的占位符替换为实际数据集 ID，并填写自己的规则。输入可以是单个对象或非空对象数组。参见[两条合成示例](examples/cases.json)。

| 必填字段 | 写法 |
| --- | --- |
| `case_id` | 批次内唯一的整数，用于选择任务和定位结果 |
| `tender_name` | 招标文件名或项目名称 |
| `dataset_id` | 该文件对应的 RAGFlow 数据集 ID |
| `rule_names` | 非空字符串数组，列出本次审核要点 |
| `rule_content` | 完整规则，包含判断标准、适用范围、例外及所需比较项 |
| `keywords` | 起始检索词字符串，可为空字符串 |

每个对象交付一个结论。需要逐规则独立统计时，每条规则写成一个对象。输入只接受表中六个字段，人工标注和预期答案请另存。

## 4. 执行

先跑单条，核对检索结果和报告。

```bash
python -m tender_audit.run --input tender_audit/local/cases.json \
  --case-id 1 --output first-audit --enable-live-audit
```

再按服务容量设置跨任务并发数，默认值为 1。

```bash
python -m tender_audit.run --input tender_audit/local/cases.json \
  --concurrency 4 --output batch-audit --enable-live-audit
```

`--enable-live-audit` 会向所配服务发送请求，模型输入包含规则和召回的标书原文。`--output` 只接受新的单层目录名。重试时指定新批次名，配合 `--case-id` 可单独重跑失败项。批次等待所有任务结束，任一任务未完成时退出码为 1，参数或输入错误为 2。

## 5. 查看结果

例如首条结果位于 `.deer-flow/tender-audit/first-audit/case_01/result.json`。批次根目录的 `summary.json` 按输入顺序列出状态、耗时、模型用量和 RAGFlow 调用次数。启动失败时先看同级 `case_01.log`。

| case 目录内文件 | 内容 |
| --- | --- |
| `result.json`、`artifact_raw.json`、`validation.json` | 格式通过后的业务对象、选中的原始报告、校验结果 |
| `metrics.json`、`attempt-summary.json` | 分角色调用、输入与输出 tokens、耗时、检索开销和状态 |
| `model_requests.jsonl`、`model_calls.jsonl` | 可观察的模型请求、响应、调用耗时和服务端用量 |
| `tool_events.jsonl`、`tool_calls.jsonl`、`tool_raw_results.jsonl` | 工具执行事件、实际检索记录、原始召回响应 |
| `request_projections.jsonl`、`events.jsonl`、`native-events/`、`final_state.json` | 请求裁剪统计、执行事件和原生最终状态 |
| `runtime/`、`artifacts/` | 线程工作区及最终产物副本。在工作区的 `outputs/` 下可找到 `evidence-ledger.json` 和各次检索文件 |

按实际发生的事件生成日志。日志和输入副本含业务原文，应留在本地受控环境。`.env`、本地配置、`local/` 和运行结果已由 Git 忽略。

**先看执行状态，再读业务结论。** `completed` 表示原生 FINISH 选中了本次 Reporter 的报告且通过格式校验。`invalid_result` 表示缺少有效交付或报告格式有误，`failed` 表示启动、运行或超时失败。执行失败不能当作规则不通过。

业务结果中，`case_id` 对应输入，`pass=false` 表示发现违反规则的问题，`needs_review=true` 表示需人工复核。`score` 是 0 到 1 的自报置信度。`conclusion` 概述结论，`reference` 说明判断理由，`evidence` 数组逐项给出 `chunk_id`、`quote`、`position`。位置未知时可为空字符串。运行时校验字段、类型和编号，保留原始输出，禁止额外 JSON 修复。引用可以是忠实概括，证据与原因是否正确需要结合原文另行核对。

统计时使用 `metrics.json` 的 `llm_totals.input_tokens` 和 `output_tokens` 分别查看输入和输出。若 `token_usage_complete=false`，汇总值仅为已知用量下界。`retrieval_control.tool_requests` 包含命中缓存和被预算拦截的搜索请求，`http_attempts` 计实际发起的 RAGFlow 请求。`duration_seconds` 是单条运行时间，并发时各条之和会高于批次墙钟时间。

## 6. 审核流程与排查

- **中枢**使用原生调度，先委派 Researcher，再委派 Reporter。原生验收通过后用准确的产物引用调用 `sp_finish`。保留任务内 MemoryStack，关闭长期记忆写入、注入、空记忆预召回和自动摘要。
- **Researcher** 通过 `local_search_tool` 检索绑定的数据集，每次最多返回 15 个片段。独立方向建议同轮至少双查，单条最多同时发出 4 个检索请求。第 8 次提示收敛，最多 16 次检索、24 次研究模型生成，跨恢复委派共享预算。相同查询复用缓存，连续低增益时提示只补查会改变判断的缺口。恢复时可通过 `read_evidence` 回读本条账本。
- **Reporter** 优先接收研究产物引用的片段，再内联其余去重正文，预算为 96,000 字符。必要引用无法完整放入时会报错，可查账本和请求投影。正常委派以一次无工具模型调用交付 JSON Artifact，异常沿用原生有界恢复。
- **超时排查**先看 `metrics.json` 的 `stop_reason` 和最后一条模型、工具事件。单条图执行上限 1800 秒，无可观察进展上限 360 秒，外层进程上限 1900 秒。进程提前退出时还可查看批次中的单条日志。

[角色提示词](prompts.py)、[审核 Skill](skills/public/tender-audit/SKILL.md)、[执行策略](profile.py)、[检索控制](control.py) 和[证据账本](evidence.py) 均在本目录维护。通用框架只在调用方显式传入执行扩展时加载相应行为。
