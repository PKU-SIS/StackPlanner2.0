# 围串标审核系统交接与运行手册

## 新批次的配置与复核

标准入口 `collusion_audit/run_audit.py run` 默认请求 `COLLUSION_TEXT_FOCUS=1`。选用的环境文件优先于进程环境，填 `0` 可显式关闭。独立工作进程仍需显式启用。M01、M02、M07 使用逐规则交付、质量控制、通用质量模式和带版本的结构化知识库，保留原始材料。自定义规则参数等条件不满足时会回退。请新建批次，避免跨版本续跑同一计划。可复用校验通过的原件及知识库快照。

- 先看 `plan.json` 的 `text_focus_requested` 和规则目录中的 `text-mode.json`。再核对最终统计 `actual_calculation_engines` 与 `actual_code_result_delivery` 是否分别为 `text_focus_v1` 和 `focused_rule_evidence`。请求开关不保证实际使用对应引擎。
- M01 用 `audit_m01` 发起计算。根据 `first_review_locations` 取组和组内序号，例如位置 `21.3` 用 `collection="findings", offset=21, example_offset=3`。独立段落用 `collection="priority_passages", offset=1, limit=1` 取第二段，不传组内序号。位置从零开始，越界时按反馈的范围取值。
- 预览只是阅读起点。完整候选文件保留证据编号原序、重复和各来源。长编号列表的预览提供分文档统计和文件路径，按需连续回读。对每类独立疑点分别检查依据、来源和反证，在交接和报告中说明未解决的问题。请对照工具返回、模型输入和报告判断实际覆盖范围，不能把调用次数换算成审核完成率。
- M06 多来源图片可用 `view_image_pair` 并指定 `endpoint_indices=[0,2]` 查看第一和第三个来源。其余来源要单独核对或披露局限。两端都已提交也不能证明已完成语义判断。
- 本地 vLLM 的 `collusion.payload_budget` 记录文本估算、图片数和输出预留。估值不含图片实际 token，不据此删证据。服务端确认超长后，相同请求不重复发送。排查时查看 `first_context_error`、`catalog_error`、模型调用和工具回执。仅验格式的 HTML 交付不构造无用的证据编号目录，严格引用模式保留精确检查。

本手册对应 `PKU-SIS/StackPlanner2.0` 的 `CollusionAudit` 分支，更新日期：2026-12-23。
代码框架、15条通用规则、计算工具、提示/skill、HTML模板和启动入口均随分支提供。
不需要原开发机器的项目目录、旧知识库映射、历史审核结果或前端服务。

**模型适用范围：当前围串标流程仅在 Qwen3.8-27B 上测试过能够稳定运行。**
其他模型即使兼容 OpenAI API，也不表示工具协议、视觉输入、长上下文、阶段交接和流式HTML交付已验证。
原生 Central 自主选择角色和步骤。外层并发仅限制同时运行的独立任务数。

- 更换模型后先检查长上下文、真实工具调用、图片和流式 HTML。一次成功交付不能证明风险判断与原模型等价。
- 新建知识库沿用下文的 MinerU 参数。若既有快照关闭了表格增强，排查编号、调度或查询接口时可沿用通过校验的快照并记录差异。需要比较表格识别效果时再固定参数，另行核对关键表格与原件。
- 同一投标人有多个正文文件时，先确认是否同包、同轮、彼此连续的分册。只有确认属于同一投标书才按明确顺序用 `split_bids` 建立合并阅读视图。保留原件和页码映射，M10、M11、M12 继续使用原始文件。独立文件、报价附件、不同轮次不要混合。

## 1. 交付内容与运行前提

| 路径 | 内容 |
|---|---|
| `backend/packages/harness/deerflow/` | SP2原生框架及默认关闭的适配扩展接口 |
| `backend/app/experiments/collusion_audit/` | 围串标任务适配、原件/知识库工具、取证交接与HTML交付 |
| `vendor/bid_audit_tools/` | M01–M15计算工具、来源识别、文本/表格/图像/PDF/报价分析与公共词典 |
| `collusion_audit/rules.json` | 15条规则的9个通用字段；没有规则历史经验 |
| `skills/public/collusion-reporting-html/` | 面向读者的报告写作要求 |
| `backend/app/experiments/collusion_audit/templates/` | 最新HTML布局及离线交互脚本 |
| `collusion_audit/run_audit.py` | 统一操作入口：prepare/check/ingest/run |
| `configs/collusion_audit/` | 模型/RAG配置示例和原件清单示例 |

审核运行机建议使用Linux、Python 3.12和有充分空间的持久磁盘。模型在独立服务上运行时，审核机不需要GPU。
安装只建立本仓库的独立Python环境；不要求启动Gateway、前端、Docker、Node或浏览器。

准备好：有读取权限的原始PDF、可调用的Qwen模型服务、可用的RAGFlow服务。
模型需同时支持原生工具调用、流式返回和图像输入；M06等规则会读取PDF原图。
原件/快照/完整模型输入输出会占用较多磁盘，需按项目规模预留空间；不要放在临时磁盘。

## 2. 拉取与安装

```bash
git clone --branch CollusionAudit --single-branch https://github.com/PKU-SIS/StackPlanner2.0.git
cd StackPlanner2.0
# 若系统没有uv，请先按你所在环境的方式安装uv；可通过UV_BIN指定其路径。
bash collusion_audit/setup.sh
backend/.venv/bin/python collusion_audit/run_audit.py --help
```

`setup.sh`执行 `uv sync --frozen --group dev --python 3.12`，然后安装审核额外依赖及本地计算工具。
后续都使用 `backend/.venv/bin/python`，避免误用base环境。
如果checkout内已经存在供其他用途使用的 `.venv`，请换一个新checkout后安装。

## 3. 配置模型与共享RAGFlow

```bash
mkdir -p .deer-flow
cp configs/collusion_audit/config.example.yaml .deer-flow/collusion-config.yaml
cp configs/collusion_audit/model.env.example .deer-flow/collusion-runtime.env
```

编辑 `.deer-flow/collusion-runtime.env`：

```dotenv
DCC_MODEL_BASE_URL=由你填写模型的OpenAI兼容BaseURL，以/v1结尾
DCC_MODEL_API_KEY=由你填写；无鉴权服务填EMPTY
RAGFLOW_API_URL=https://v262-min-ragflow.pkubir.cn
RAGFLOW_API_KEY=ragflow-SBfgUdOh2P3C4njdnXHhqPMkWEnc87IJ6TIx2hL6AWU
```

本页和示例env中的RAG地址/密钥，已获仓库所有者明确授权共享，接手人可直接使用。
2026-12-04已实际验证列举知识库接口成功（HTTP200、业务码0）；本页不提供现有模型服务的连接地址。
密钥拥有共享账号授予的资源权限，审核只应使用本项目绑定的知识库；不要删除或重解析他人的资料。
若管理员轮换共享Key，请同步更新本页、示例env及你的本地env。

配置中内部模型别名为 `qwen3-8-27b`，实际API模型名为 `qwen3.8-27b`。
使用 `NativeToolVllmChatModel` 保留原生tool_call流；不要换回旧的文本工具调用适配器。
当前模型上下文为262144 tokens。端点还需能接受图像内容块；连通性通过不等于所有视觉能力都已验证。

使用另一套RAGFlow时，其账号必须注册匹配的MinerU解析器和embedding模型。
当前显式参数是：

- 每份PDF独立一个dataset，dataset内只放这一份原件；
- `chunk_method=naive`，`chunk_token_num=512`，`delimiter="\n"`；
- `layout_recognize=mineru-from-env@mineru-from-env@MinerU`；
- `embedding_model=qwen3-embedding-4b@qwen3-embedding-4b@VLLM`；
- `mineru_lang=Chinese`，`mineru_chunk_strategy=v3`，`mineru_paddle_table_enhance=true`；
- 自动关键词/问题为0，RAPTOR和GraphRAG关闭。

定义位于 `backend/app/experiments/collusion_audit/knowledge.py::DEFAULT_OPTIONS`。
建库后会核对服务端实际参数；不匹配时明确停止，不会悄悄换解析器。
若另一个RAG账号的注册名称不同，需要由维护者显式调整该参数并使用新的知识库版本目录。

## 4. 显式指定项目原件

将示例复制到仓库以外，或 `.deer-flow/` 等被忽略的目录：

```bash
cp configs/collusion_audit/project-inputs.example.json .deer-flow/project-inputs.json
```

填写项目名称、项目ID及每份原件路径。例：

```json
{
  "project_id": "my-procurement-project",
  "project_name": "某采购项目",
  "documents": [
    {"id":"d001","source":"/path/to/招标文件.pdf","role":"tender","round":"1","lot":"1"},
    {"id":"d002","source":"/path/to/甲公司投标书.pdf","role":"bid","bidder":"甲公司完整名称","round":"1","lot":"1"},
    {"id":"d003","source":"/path/to/乙公司投标书.pdf","role":"bid","bidder":"乙公司完整名称","round":"1","lot":"1"}
  ]
}
```

- `source`可为绝对路径，也可相对于这份JSON文件。文件名/目录不必采用旧机器的“采购包/公司(包1)”形式。
- `id`唯一且只含字母数字、下划线或连字符，建议使用d001、d002；企业名称用完整自然名称。
- `round`和`lot`必须显式填写字符串，不从文件名猜轮次或默认把所有包写成1。
- `role`：招标书`tender`、主投标书`bid`、独立开标一览表`quote_opening`、独立分项报价表`quote_detail`、真正公共格式`public_template`。
- 若报价表已经包含在主投标PDF里，不需要另行拆分或重复加入。确实独立的报价表应标明对应企业、轮次和采购包。
- **只接收PDF**。Word请在审核前自行转换、核对页数和内容后只列PDF。保留原Word供人工溯源，勿将Word和对应PDF作为两套独立正文重复审核。
- 不要列历史分析、专家意见、旧报告、比较结果，也不要在JSON里加历史结论字段。入口只复制明确列举的原件；不会扫描邻近目录自动加入材料。
- 文件名或目录明确标识为历史分析/审核报告的资料会拒绝；输入清单仍须由操作者复核，软件不可能仅凭文件名识别所有隐藏历史内容。

先准备并核查原件。WORK是新的独立工作目录，不能与原件目录重叠：

```bash
WORK=/path/to/persistent/my-project-work
backend/.venv/bin/python collusion_audit/run_audit.py prepare \
  --inputs .deer-flow/project-inputs.json --workspace "$WORK"
backend/.venv/bin/python collusion_audit/run_audit.py check \
  --workspace "$WORK" --originals-only
```

准备器复制原件、记录SHA256和物理页数、输出 `project_complete/manifest.json`，并复制当前通用规则。
请打开manifest检查招投标文件是否对应、投标人/采购包/轮次是否正确，尤其是新增招标书。
工作目录可在仓库外的持久磁盘；启动器只把当前已准备工作目录加入计算子进程的写入白名单，智能体参数不能扩大范围。
现有工作目录不覆盖；每个新项目用新目录。修改原件后必须重新准备并建新版本，不能继续沿用旧SHA快照。

### 多轮、多采购包和缺少招标文件

单个普通项目可运行15条。单轮M14通常报告缺少跨轮证据/不适用，这是正常结果，不应伪造第二轮。
跨轮任务需要两轮真实原件、明确round字段，以及同项目/包、金额单位和配置可比性核验。
建议每轮分别准备工作目录，运行除M14外的14条，再用两轮联合清单准备另一个工作目录，仅运行M14。
不要把不同采购包、不同轮次的正文混成一个无法区分的单包任务；需在清单标清，并按实际比较范围分批。
无招标文件时，只能对投标书之间和PDF本体做有条件筛查，不能声称“已排除招标模板”或完整执行依赖招标基线的判断；可用 `--rules` 选择适用条目。

## 5. 一次建库、持久复用

```bash
backend/.venv/bin/python collusion_audit/run_audit.py ingest \
  --workspace "$WORK" --env-file .deer-flow/collusion-runtime.env --workers 3
backend/.venv/bin/python collusion_audit/run_audit.py check --workspace "$WORK"
```

先建完所有PDF，才允许启动模型审核。原始PDF保留供代码、元数据、字节和原图工具使用；MinerU快照和检索工具供模型阅读正文。

状态文件：`$WORK/knowledge/mineru-v1/index.json`。
每个逻辑文档目录有 `chunks.jsonl`、`parsed.md`、实际dataset配置、远程文档状态及物理页覆盖记录。
`ready=true`表示本次列举PDF均已完成并导出，不代表OCR没有错字，也不代表每页文字都完整。
源码中的来源记录和原图工具用于复核抽取错误。

网络中断或仍排队时，可原命令再次运行：按已有dataset/document ID续等，不重复上传已经提交的文件；已解析完成的文件不会重新触发解析。
远程FAIL/CANCEL会报错，需检查具体原因后由操作者决定是否显式重新解析；不自动反复重试。
不要删除index.json再“试一次”，否则会丢失本地恢复信息。

HTTP413是上传网关限制，不是文件一定损坏。使用管理员提供的大文件直连API地址与有效Key，不改原件、不拆成多份来改变“一PDF一库”的身份。
401通常是凭据/账号权限问题；解析器、embedding名称不匹配则是服务注册配置问题。

## 6. 启动15条审核

```bash
backend/.venv/bin/python collusion_audit/run_audit.py run \
  --workspace "$WORK" \
  --config .deer-flow/collusion-config.yaml \
  --env-file .deer-flow/collusion-runtime.env \
  --concurrency 6 --batch-name first-audit
```

先运行小型文本与原生工具调用往返探测；探测失败不提交规则任务。
默认提交M01–M15，每条一个独立进程/原生SP运行/完整轨迹，最多6条同时进行。
并发可修改，需按模型吞吐量选择；高并发不一定更快。建议首次单条验证，再运行全批。

```bash
# 单条验证或指定部分规则；每批独立保存。
backend/.venv/bin/python collusion_audit/run_audit.py run \
  --workspace "$WORK" --config .deer-flow/collusion-config.yaml \
  --env-file .deer-flow/collusion-runtime.env \
  --rules M07 M08 --concurrency 2 --batch-name punctuation-review
```

统一入口固定采用已经验证的当前配置：

| 项目 | 值 |
|---|---|
| 模型 | qwen3.8-27b，原生流式工具调用 |
| 思考模式 | 所有角色及辅助模型均关闭，两种provider参数分支均显式关闭 |
| 长期记忆 | 持久长期记忆/注入关闭，召回直接返回空，不调用模型 |
| 本轮短期记忆 | 原生任务栈、Pinned反馈、阶段Artifact、必要摘要交接仍保留 |
| 单规则总时限 | 14400秒，可用`--timeout`改；不是单次HTTP读取时限 |
| Central | 8192 tokens，后续决策/受控重试1200秒；SDK隐式重试0次，保留原生恢复 |
| Coder / Researcher | 16384 tokens，960秒 |
| Reporter | 32768 tokens，3600秒；原生流式输出及局部可见快照 |
| 报告 | HTML；只检验真实文件及格式，不额外强制逐候选验收 |
| 代码取证 | 完整规则级结果、事实导航、原件/MinerU/RAG工具；模型按需补查 |
| 输出修复 | 不修复模型JSON，不自动改写审核结论或HTML业务正文 |

代码工具优先取证、补查、复核和报告生成通过通用提示引导，下一步及角色仍由Central选择。
底层兼容项默认关闭，只有该专用入口显式启用；不改变普通SP任务默认行为。

## 7. 查看结果、轨迹和开销

```text
$WORK/
  project_complete/manifest.json 与入选原件
  rules.json
  knowledge/mineru-v1/                 # 持久解析快照
  runs/first-audit/
    index.html                        # 本批逐规则报告入口
    reports/M01.html ... M15.html      # 成功原生交付的报告
    status.json                       # 完成、失败、待执行状态
    plan.json / source-freeze.json     # 输入、配置路径与源码指纹；不包含密钥值
    results.json / manifest.json       # 原生完成状态、真实报告路径、费用统计
    preflight/                        # 连通性探测及其单独开销
    M01/attempt_001/ ...               # 每次实际尝试；重试独立保留
```

每次attempt含模型实际输入/输出、工具调用及结果、原生事件、阶段观察、最终状态、metrics、原生报告，以及model-streams/reporter-streams的可见分片快照。
在进程环境或 `--env-file` 中开启 `SP_RECORD_INTERFACE_CALLS=1` 时，还会在每次 `attempt_XXX/` 目录内无损落盘 `interface_calls.jsonl` 和 `subagent_outcomes.jsonl`（由模型工厂捕获中枢与全部子智能体的真实 OpenAI wire 请求/响应，供 HarnessSFT 数据回流训练；未开启时零开销）。
流式快照用于观察中断前输出，不自动补齐报告。图片可能在模型输入日志中以base64形式存在。
`metrics.json`含角色调用次数、provider输入/输出tokens及耗时；失败尝试也保留已知开销。
`manifest.json`分别汇总选定成功尝试和全部已记录尝试；preflight独立列出，不重复计入规则成本。
未知usage标为不完整；不能把未返回tokens当成真实零消耗。并发任务的耗时合计不等于整批墙钟时间。
本地推理没有直接可核的人民币API费用；远程费用需依据实际服务单价及账单，程序不编造金额。

`native_finish=true`与`report_valid=true`表示原生完成且报告满足交付格式，**不是判断每条风险都正确**。
尚存的模型局限包括：已识别公共来源但风险措辞仍偏重、已有正确计算后叙述中错配金额/企业、抽样覆盖不能代表全量排除。
接手人仍应优先核验报告中的核心引文、原图、材料归属和金额。

## 8. 中断恢复与故障处理

普通规则失败不会被驱动器自动重跑，其他已排队规则继续执行；本次所有尝试的日志都保留。
终端Ctrl+C会停止本批启动的子进程，不停止他人的模型服务；保留已完成结果和中断尝试。运行状态在启动及规则完成时更新，单次模型的实时状态可查看attempt中的model_requests/model-streams。
需要恢复时，保留工作目录、批次名、原件、规则、源码、配置和env文件不变，显式追加 `--resume`：

```bash
backend/.venv/bin/python collusion_audit/run_audit.py run \
  --workspace "$WORK" --config .deer-flow/collusion-config.yaml \
  --env-file .deer-flow/collusion-runtime.env \
  --concurrency 6 --batch-name first-audit --resume
```

成功且真实报告仍在的规则跳过；失败/中断的规则创建attempt_002等新尝试，旧轨迹不覆盖。
同名批次有互斥锁，不能被两份监督器同时提交。源码、原件、知识库或配置改变时恢复会拒绝，应改用新批次名。
原生运行自身的重试和恢复仍按当前框架执行；这与外层是否重新跑整条规则不同。

- 400：查看对应model_requests/model_calls，核对模型名、输入长度、多模态和工具协议；不要盲目重复长请求。
- 504、ReadTimeout、incomplete chunked read：先看模型服务吞吐量/网关与可见流式快照，再判断资源和并发；不等同于代码工具错误。
- 工具计算失败：查tool_calls与计算子进程记录、原件SHA、解析覆盖；不要仅凭报告“partial”推断整条审核无效。
- HTML打开问题：先看真实文件与UTF-8编码、文件权限、浏览器脚本错误。正常原生交付不自动保证任意自写JavaScript无误。

## 9. 当前8075部署配置及完整参考命令

这是**模型服务独立环境**，不要安装到审核backend环境。以下是2026-12-04只读核实的现部署：

| 项目 | 实测配置 |
|---|---|
| API模型名 | qwen3.8-27b |
| 权重路径 | `/data/Qwen3.8-27B`（部署参考，权重未随仓库提供） |
| GPU | 两张NVIDIA A800-SXM4-80GB，当前可见设备3、5，TP=2 |
| vLLM / PyTorch | 0.18.0 / 2.10.0 |
| transformers | 安装包4.57.6；权重config记录5.8.0.dev0 |
| 权重结构 | `Qwen3_5ForConditionalGeneration`，text_config为bfloat16，最大位置262144 |
| CUDA环境 | `CUDA_HOME=/usr/local/cuda-12.9` |
| 工具/推理解析器 | `qwen3_xml` / `qwen3` |
| 优化项 | prefix caching、chunked prefill、mamba cache mode align |
| 其他环境 | `VLLM_PLUGINS=''`、`HF_HUB_OFFLINE=1` |

服务名称和目录名不足以证明权重相同；本分支验证的是上述现用权重/接口组合。
有reasoning-parser并不表示审核时开启thinking，客户端仍显式关闭。
当前进程未在命令行显式给max-model-len，服务报告262144；参考命令将此值显式固定。

在你单独创建并装好相应CUDA/PyTorch/vLLM的模型环境中，设置权重路径和监听接口后执行：

```bash
# 不提供当前模型服务的连接地址；监听接口由你的部署网络决定。
export MODEL_DIR=/path/to/your/Qwen3.8-27B
export MODEL_BIND_HOST=请替换为部署机允许的监听接口
export CUDA_VISIBLE_DEVICES=3,5       # 换成你自己的两张可用卡
export MODEL_PORT=8075
bash configs/collusion_audit/deploy_qwen_reference.sh
```

脚本展开后的完整启动命令：

```bash
VLLM_PLUGINS='' HF_HUB_OFFLINE=1 CUDA_VISIBLE_DEVICES=3,5 \
vllm serve "$MODEL_DIR" \
  --served-model-name qwen3.8-27b \
  --host "$MODEL_BIND_HOST" --port 8075 \
  --tensor-parallel-size 2 \
  --reasoning-parser qwen3 \
  --enable-auto-tool-choice --tool-call-parser qwen3_xml \
  --enable-prefix-caching --mamba-cache-mode align \
  --enable-chunked-prefill --max-model-len 262144
```

如果采用现有模型环境，原调用的vllm可执行文件为
`/data2/xyf/conda_envs/xuyf/vllm_hook_env/bin/vllm`；接手人可替换为自己的独立环境。
这是一份经过实测参数核对的参考命令，并未承诺在另一款GPU、任意同名权重或任意vLLM版本上一条命令即可复现性能。
不要为照抄GPU编号或端口而终止他人的现有服务。模型监听地址不等于审核端填的BaseURL，请按你的网络转发情况填写。

## 10. 维护与验证

```bash
cd backend
.venv/bin/python -m pytest -q
.venv/bin/ruff check app/experiments/collusion_audit tests/test_collusion*.py
.venv/bin/ruff format --check app/experiments/collusion_audit tests/test_collusion*.py
```

关键入口回归：`backend/tests/test_collusion_operator_handoff.py`。
规则通用字段与代码/提示修改要保持同步，保持证据来源、原文、公共模板解释及未核范围，不把候选数量当风险数量。
通用规则内容可以升级，但不要将某个项目的历史结论、企业名或指定金额硬编码成风险规则。
仓库不含项目原件、知识库快照、报告、轨迹、运行env、虚拟环境、模型权重及浏览器缓存。
唯一经所有者授权的共享凭据是本页及示例env的RAGFlow Key；未公开任何模型密钥、现有模型服务连接地址或SSH凭据。

本次交接验证：全量后端8484项通过、25项跳过；新增入口回归19项通过。纯源码导出中，三份合成PDF各自完成MinerU建库；原生M10完成并生成浏览器可读HTML，实际全部请求关闭thinking；外置持久工作目录下M03/M04/M07计算子进程均正常返回。上述仅为软件交付验证，不代表对真实项目风险判断的准确率评测；合成资料及轨迹不随仓库分发。
