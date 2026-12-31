# 招标文件审核

给定一份已在 RAGFlow 建库的招标文件和一条完整审核规则，StackPlanner 检索相关条款、比较原文，交付一份 JSON 报告。批量输入里的每一项都独立执行，有自己的进程、记忆栈、证据账本和运行目录。同一份文件可以配多条规则，多份文件也可以放在同一批次。

入口为 `python -m tender_audit.run`。它直接调用后端的 `make_sp_agent`，独立于 DCC benchmark 的注册表和评测脚本。运行审核需要后端、模型服务和 RAGFlow 或导出的本地快照。

[本次更新说明与生产升级清单（2026-12-28）](UPDATE-2026-12-28.md) · [上次更新（2026-12-24）](UPDATE-2026-12-24.md)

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
| `interface_calls.jsonl`、`subagent_outcomes.jsonl`（可选） | 启动时设置 `SP_RECORD_INTERFACE_CALLS=1` 时由模型工厂无损录制的全链路 OpenAI 请求/响应与子智能体结果（含完整 `tool_call_id`、`action_id` 与 `session_id`，供 HarnessSFT 训练直接消费；未开启时零开销） |

按实际发生的事件生成日志。日志和输入副本含业务原文，应留在本地受控环境。`.env`、本地配置、`local/` 和运行结果已由 Git 忽略。

**先看执行状态，再读业务结论。** `completed` 表示原生 FINISH 选中了本次 Reporter 的报告且通过格式校验。`invalid_result` 表示缺少有效交付或报告格式有误，`failed` 表示启动、运行或超时失败。执行失败不能当作规则不通过。

业务结果中，`case_id` 对应输入，`pass=false` 表示发现违反规则的问题，`needs_review=true` 表示需人工复核。`score` 是 0 到 1 的自报置信度。`conclusion` 概述结论，`reference` 说明判断理由，`evidence` 数组逐项给出 `chunk_id`、`quote`、`position`。位置未知时可为空字符串。运行时校验字段、类型和编号，保留原始输出，禁止额外 JSON 修复。引用可以是忠实概括，证据与原因是否正确需要结合原文另行核对。

统计时使用 `metrics.json` 的 `llm_totals.input_tokens` 和 `output_tokens` 分别查看输入和输出。若 `token_usage_complete=false`，汇总值仅为已知用量下界。`retrieval_control.tool_requests` 包含命中缓存和被预算拦截的搜索请求，`http_attempts` 计实际发起的 RAGFlow 请求。`duration_seconds` 是单条运行时间，并发时各条之和会高于批次墙钟时间。

## 6. 审核流程与排查

- **中枢**使用原生调度，先委派 Researcher，再委派 Reporter。原生验收通过后用准确的产物引用调用 `sp_finish`。保留任务内 MemoryStack，关闭长期记忆写入、注入、空记忆预召回和自动摘要。
- **Researcher** 通过 `local_search_tool` 检索绑定的数据集，每次最多返回 15 个片段。独立方向建议同轮至少双查，单条最多同时发出 4 个检索请求。第 8 次提示收敛，最多 16 次检索、24 次研究模型生成，跨恢复委派共享预算。相同查询复用缓存，连续低增益时提示只补查会改变判断的缺口。恢复时，只有本次委派证据包中未内联的真实 ID 可以通过 `read_evidence` 回读。
- **Reporter** 优先接收研究产物引用的片段，再内联其余去重正文，预算为 96,000 字符。必要引用无法完整放入时会报错，可查账本和请求投影。正常委派以一次无工具模型调用交付 JSON Artifact，异常沿用原生有界恢复。
- **超时排查**先看 `metrics.json` 的 `stop_reason` 和最后一条模型、工具事件。单条图执行上限 1800 秒，无可观察进展上限 360 秒，外层进程上限为图执行预算另加 60 秒。进程提前退出时还可查看批次中的单条日志。

[角色提示词](prompts.py)、[审核 Skill](skills/public/tender-audit/SKILL.md)、[执行策略](profile.py)、[检索控制](control.py) 和[证据账本](evidence.py) 均在本目录维护。通用框架只在调用方显式传入执行扩展时加载相应行为。

## 7. 交付诊断与本地复测

- 先检查 `attempt-summary.json` 的 `status` 和 `failure_code`。没有成功收尾的报告不对外发放。被父进程终止时，通过 `live-stage.json`、已落盘的模型及工具调用统计已知开销。服务端未回传的 token 消耗未知。
- 研究阶段对同一缺口只允许一轮定向补查。连续低增益且补查未带来新材料，或本次委派连续两轮仅重复使用缓存、触发缺口拦截时，停止新增检索。拦截提示不影响已有片段共享。若剩下的是核对材料后仍不能确认的事实，研究产物应在 `artifact_metadata.audit_unresolved_items` 中列出未决事项及影响。审核策略检查检索记录、来源引用、未完成动作和失败信号，有依据的材料局限随报告交接。格式错误进入原生有界恢复，有账本时只读复用。真实访问失败、截断或尚未执行的核查不得据此转为完成。
- 有未决事项时，Reporter 必须披露并设置 `needs_review=true`。仅在没有确认违规时可同时写 `pass=true`，此组合表示待复核。已确认违规且另有疑点时两个字段分别为 false、true。下游展示应同时读取两项。报告标识符按原规则和本次召回原文检查，不要求把所有出现过的编号写入结论。
- 研究恢复耗尽查看 `RESEARCH_CONTRACT_INVALID` 或 `RESEARCH_RECOVERY_EXHAUSTED`，访问失败查看 `SOURCE_ACCESS_FAILED`。报告阶段区分来源、结构和其他验收失败。中枢缺少报告和缺少收尾分别记录 `CENTRAL_REPORT_MISSING`、`CENTRAL_FINISH_MISSING`。只在模型仅返回文字且原生工具允许时，对缺失的委派和收尾动作各提示一次。调度、产物和验收仍由 SP2 执行。
- 按需在启动进程前设置环境变量 `TENDER_AUDIT_RULE_TIMEOUT_SECONDS`，默认 1800 秒，预留至多 300 秒或预算的 30% 用于收尾。预留用于限制新增检索，无法中断正在生成的请求。父进程和子进程应使用相同环境。
- `TENDER_SNAPSHOT_FILE` 指向与输入同一数据集的单个 JSON 文件，包含 `dataset_id` 及 `documents[].chunks[]`，每段带 `dataset_id`、`id`、`content`。只读取可用片段，用中文二、三元词和字母数字串做 BM25 排序，每次最多 15 段。研究请求仅保留快照正文、页码和标识，完整坐标随原始工具响应保留。该方式跳过外部 RAGFlow 请求，检索计入 `tools.snapshot_calls`。排名可能与生产服务不同。不同数据集应分进程指定对应文件。
- 本机兼容 vLLM 的 Qwen 服务使用 `TENDER_LOCAL_QWEN=1`，同时提供 `DCC_MODEL_NAME`、`DCC_MODEL_BASE_URL`、`VLLM_API_KEY` 和对应的 `TENDER_CONTEXT_WINDOW`。温度为 0，关闭思考，最大输出 8192。本地模型请求超时 480 秒，模型中间件上限 540 秒，无进展上限 600 秒。中枢仍受自身时限约束。可设 `TENDER_JSON_MODE=1` 在无工具子代理请求中使用服务端 JSON 对象模式。该模式约束生成格式，不修改模型输出。默认 DeepSeek 配置不使用此选项。

## 8. 审核专用的交接、回读与委派

1. Researcher 完成搜证后，若原生交接为 `complete`、没有执行缺口，且 `audit_unresolved_items` 已逐项列出限制及影响，系统依据该结构识别业务未决事项。仍检查有效正文、真实来源标识、检索充分性、工具失败及技术性缺口。旧式 `evidence_gaps` 继续保守识别。Reporter 对未决事项仍须显式披露并设置 `needs_review=true`。
2. 每次恢复委派按当前证据包重新计算可回读范围。若全部正文已内联，模型不再看到回读工具。超出内联预算的来源在同一次委派中每个 ID 只允许成功读一次，重复或非清单 ID 不返回正文，连续出现无效请求会关闭当次回读。拦截事件记录为 `audit.ledger_read_denied`。研究产物应使用来源对象中的真实 ID，避免用仅在单个请求中生效的引用序号。
3. 标书审核在可信的 `RunPolicy.delegation_stage` 中为显式委派给 Researcher 的工作声明 `research` 阶段。价格、计算和费用等用词不会单独触发通用角色重判。中枢仍负责决定是否委派、补查及收尾，未绑定审核策略的任务沿用通用路由。

## 9. 交接格式、来源定位与升级

原有 CLI、配置、规则输入和最终报告字段不变。兼容没有服务端 JSON 模式的模型。接入方若有自定义模型适配器，保留自己的鉴权、请求参数及超时设置，更新本目录的审核逻辑并重新加载进程。无需新增模型调用、JSON 修复器或输出约束参数。

- Researcher 按单一示例输出原生对象，最后一项 `artifact_content` 直接放短句数组。每项写出原词、真实片段 ID 与判断影响。报告使用独立示例，`artifact_content` 是完整业务对象。原生解析仍兼容旧研究正文。自建轨迹查看器不要假定研究正文只能是字符串。
- 研究交接格式不合规时记录 `audit.handoff_invalid` 事件。诊断值包括疑似把结构写成字符串的 `quoted_structure`、控制字符 `control_character`、分隔符或引号 `delimiter`、其他语法错误 `syntax` 和契约不完整 `contract`。输出截断等有独立停止原因的情况先查看模型调用记录和停止原因。诊断仅用于反馈。恢复沿用 SP2 次数限制，复用已有证据。耗尽后查看 `RESEARCH_CONTRACT_INVALID`。
- 共享正文按真实来源 ID 索引，出现同一 ID 对应不同文档或正文时保留原始工具消息。轨迹读取器应按当前请求内的键查找来源，兼容历史记录的临时索引。表头跨页、多标题和疑似型号仅提供定位线索。应回查表格正文或原件，不自动重命名设备、不凭字符串判定违规。
- 审核按原规则逐项核实适用前提，区分资格门槛与评分影响。Reporter 的完整规则保存在 `context_refs.tender_audit_requirements`，用户任务模板内重复的规则块和委派中逐字重复的长分句改用引用，减少规则文本触发通用“没有实际数据”检查的情况。独立追加的用户要求仍保留。
- Researcher 已明确交接待复核事项时，Reporter 即使倾向于不适用，也需保留疑点、影响及复核标志。假设表格存在跨页截断的说明只作为版面风险处理，仍需满足来源、检索充分性等要求。工具失败、模型截断和未完成的核查继续阻断交付。
- 对接系统请先读 `attempt-summary.json.status`。仅对 `completed` 的结果解释 `pass` 和 `needs_review`。执行失败显示“未交付”，按 `failure_code` 决定补审，不能靠错误信息中是否有中文判断缺材料。查看 `metrics.json.failure_stage` 定位失败环节，`last_model_agent` 指最后一次调用的角色，两者可能不同。未交付不能计入业务待复核。

升级后建议用既有失败任务逐条验收，观察原生收尾、研究交接失败率和报告重试次数。另行核对报告是否覆盖预期问题、引用是否准确。交付率不代表业务正确率。

## 10. 长表和跨章节核对

入口、模型参数、RAGFlow 接口、输入字段和报告格式沿用原设置。更新整个 `tender_audit/` 目录并重新加载进程，保留部署侧的认证与模型适配。无需新建索引或另配模型。

- Researcher 和 Reporter 使用原规则。若包含编号式“统一要求”，会再次提示各项的开头，分别核实适用前提和影响。摘句仅用于定位。请在送审端保留完整总纲、成员判法及例外，审核端无法还原送入前删掉的文字。
- `audit_locators` 从当前检索证据提取位置和对照线索。按规则名称选择检查维度，例如货物清单中的跳号、计量、物理量、相对规格、并列数值要求、疑似复用参数、证明组合，以及不同条款中的交付地点、付款口径、被引用的附表。仅就同一包件、标的、阶段核实，结合上下文决定是否构成问题。对无法对应的引用说明具体对象和影响，只有完整核过相应范围才可断言原文缺失。
- 若清晰性相关规则命中相对规格或下限与目标值并列的候选，报告员会收到核查基准值、中间取值和响应后果的提示。仍在原有 `reference` 中说明，不新增结果字段。候选不能代替对规则范围、原始表格及上下文的判断。
- 轨迹中的 `audit_coverage.jsonl` 按请求记录扫描的 HTML 表行、首列数字行、候选类型和送入提示的数量。行数含续表、表头等，不能当作采购项数或模型已逐行完成审核的证明。定位正文最多 3,200 字符，附加核对提示最多 680 字符。若上下文不足，先移除整条辅助消息，并在 `request_projections.jsonl` 标记 `omitted_locator_for_context`。原有证据包预算和上下文保护仍生效。
- 恢复研究时，若账本正文在本次检索结果中已有相同数据集、文档、片段 ID 及正文版本，按 ID 复用，见 `reused_packet_ids`。达到检索软预算并已有两轮完成的检索后，若一轮只重复已用完补查机会的缺口，提前交接。出现真实检索失败时仍走原生恢复。
- 仅在已有引用、研究完成且有足够检索记录等条件成立时，特定外部核验事项可随报告待复核。先前的执行失败、工具失败、未完成证据工作仍应单独排查。报告中评分指标的描述与用户声明无数据分别处理。

当结果不稳定时，按相同文档、规则完整正文、地区、包件、检索库及模型参数分组，分别核对实际召回、两端是否进入报告员输入、最终是否写出问题。建议同时记录 `pass`、`needs_review` 和具体问题点，避免用相同的布尔值推断两次找到了相同问题。

包件归属也要回看正文。若片段以包件标题起头，表格却直接从商务分项开始，提示中会并列分项及已召回的商务总分。分值只辅助核查续表关系，不能单靠标题或加总结果重新指定包件。未能确认时请回看原件。局部混用编号标点也可能影响定位，任何定位结果都须核对相邻原文。

若研究员已核过材料并在未决事项中描述表格断句，保留真实片段 ID 和单元格末尾的短引。程序只在可核对的文字确实位于对应单元格末尾时，才将这类引文中的“截断”与模型输出截断区别处理。输出截断、工具错误、来源不符、仍有可执行补查等继续按原有恢复机制处理。不能据断句直接判原件缺项。
