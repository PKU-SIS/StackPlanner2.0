# StackPlanner 2.0 (SP2) 修改记录台账（SP2 Modifications Log）

本文件记录为适配 **Harness Post-Training (`CLaSP`)** 研究而对原生 `StackPlanner2.0`（基线 commit: `1fa314da6ac6e5997d2f464d80120fd9540c102e`）实施的所有逻辑修改。
- **自动安装脚本**：[apply_sp2_clasp_mods.py](../scripts/apply_sp2_clasp_mods.py)
- **离线回归单测**：[test_sp2_clasp_mods.py](../scripts/test_sp2_clasp_mods.py)（已全部通过）
- **导出 Git 补丁**：[sp2_clasp_mods_v1.patch](../patches/sp2_clasp_mods_v1.patch)

**基本原则**：所有机制改动默认关闭（`False` / `None`），100% 兼容原版开环行为，通过显式参数开启闭环模式以支持严格 A/B 消融。

---

## 已实施修改清单（v1 · 2026-11-26）

### Mod-1：解除读后强制剥夺控制工具锁，开启有界单调闭环核验（Inline + Artifact 双模式 + `Mod-1b` 安全回退不变量）
- **修改文件**：`backend/packages/harness/deerflow/sp/agent_tools.py`（`SPFinishAvailabilityMiddleware`）、`deerflow/sp/runtime.py` 及配套 [clasp_benchmarks_mono.yaml](../configs/clasp_benchmarks_mono.yaml)
- **原版问题**：
  1. **Artifact 模式（如 `CLAUSE`）**：初审专员生成合法 JSON 文件后，中间件强制收敛 `active_tools = [sp_finish]` 并提示禁止继续委派，导致中枢无法发起假阳性过滤或漏项复核；
  2. **Inline 模式（如 `RuleArena-NBA` / `FinAuditing`）**：`audit_complete=True` 后，中间件直接移除全部 `SP_CONTROL_TOOL_NAMES`（`active_tools = []`），导致中枢无法调用 `sp-coder` 做 Python 算术与规则阈值验算；
  3. **核验引发的恢复死锁（Phase 0 实测发现，`Mod-1b` 修复）**：原生 `_after_model_update` 将任何 `sp-coder` 的 `partial` 状态均按 SWE 软件修 Bug 任务强制打回重试 3 次直至 `sp_recovery_exhausted`，且 `_completed_deliverable_from_previous_delegate` 仅认最后一次 `action_id`，导致二次核验一旦未重写新文件或触发超限就会把初审已完成的合格答案作废。
- **修改内容**：
  1. 新增 `--enable-post-read-verification` 与 `--max-post-read-verifications`（默认 `2`）：基于 `TaskMemoryStack` 统计首次 `complete` 审计观察之后的二次核验次数，未达上限前保留 `{sp_delegate, sp_think}`（Artifact 模式同时保留 `sp_finish`）；
  2. 新增 `--monotonic-post-read-fallback`（`Mod-1b` 单调核验安全不变量）：当本轮初审已满足源文件覆盖（`audit_complete=True` 且输出格式合法）或已存在完整产物文件时，后续辅助核验若未产出更新产物或返回 `partial` 诊断信号，自动保留已验证产物供 `sp_finish` 提交并直接放行 Central 的合规终答，杜绝因辅助核验触发 `recovery_exhausted` 误杀已完成任务；同时在 `clasp_benchmarks_mono.yaml` 将子智能体累计 token 预算上限从 `2M` 提升至 `8M`。

### Mod-2：非交互评测跳过空长期记忆库的首轮强制 `sp_recall_memory`
- **修改文件**：`backend/packages/harness/deerflow/sp/central/prompt.py`（`build_central_action_prompt`）与 `deerflow/sp/runtime.py`
- **修改内容**：新增 `--skip-empty-memory-preflight`。开启后，移除 `new_conversation` 下首轮必须空查 `sp_recall_memory` 的系统提示硬约束并从控制工具集中隐藏该空操作，消除隔离评测中的首轮空转。

### Mod-3：Worker 重复长文本去重、多角色异构模型（Multi-LoRA）路由、32K 上下文自适应限幅与逐请求波谷守卫
- **修改文件**：
  - `backend/packages/harness/deerflow/sp/subagents/dr2_adapter.py`（`render_sp_subagent_prompt`）
  - `dcc_harness/evaluation/benchmark_runner.py`（`Settings`, `effective_app`, `_LoopLocalTransport`）
  - `scripts/infer_sp_benchmarks.py`
  - 配套运行配置：[clasp_benchmarks.yaml](../configs/clasp_benchmarks.yaml)
- **修改内容**：
  1. 新增 `--dedup-duplicate-query`：当子智能体载荷中 `original_query` 与 `latest_user_input` 完全相同且超过 500 字符时，在线路 JSON 中折叠重复副本（保留内存对象不变），防止 32K 上下文窗口被重复题面挤爆；
  2. 新增 `--researcher-model` / `--coder-model` / `--reporter-model`（及对应 `--*-base-url`），支持同一 vLLM 端口挂载多角色 LoRA 适配器并自动写入 `manifest.json` 溯源；
  3. 对非 DeepSeek 的本地 vLLM 端点：自动透传 `chat_template_kwargs: {"enable_thinking": ...}`（确保 Qwen3/Qwen3.5 真正按需关闭隐式长思考链），并在消息体超过 `55,000` 字符时自动释放固定 `max_tokens` 请求项，由 vLLM 自动按剩余窗口分配生成上限，彻底消除读入 98KB 规则文件后的 `HTTP 400 (max_tokens > context_len - prompt_tokens)` 报错；
  4. 配套 `clasp_benchmarks.yaml` 显式开启 `read_file_output_max_chars: 262144` 与 `subagents.max_turns: 480`（LangChain/LangGraph 中间件图中单次 LLM+工具轮次消耗约 8–10 个图超步，`128` 仅约 12 步会导致 9 文件 FinAuditing XBRL 审计被提前 `turn_capped`，对齐官方 wide-budget `480` 超步配置），修复默认 20KB 截断与超步过早截断两项宿疾；
  5. 在 `_LoopLocalTransport._get_request_payload` 内置 `api.deepseek.com` 逐请求北京时间波谷守卫（自动避开工作日 `08:55–12:05` 与 `13:55–18:05`），确保跨夜长任务绝不触发高价计费。

### Mod-4：多角色子智能体完整多轮工具轨迹无损录制（`CLASP_RECORD_ROLE_TRACES`）
- **修改文件**：`backend/packages/harness/deerflow/subagents/executor.py`
- **原版问题**：原生 SP2 仅在 `attempts/*/trace.jsonl` 保存 Central 图状态（`delegations` 为空），子智能体（`sp-researcher` / `sp-coder`）内部的多轮 `read_file` / `grep` / `bash` 工具调用与输出在内存中摘要为单条 `StackMemoryEntry` 后即被丢弃，无法直接构建 Specialist SFT 与多角色协同 SFT 数据集。
- **修改内容**：当环境变量 `CLASP_RECORD_ROLE_TRACES=1` 时，在 `SubagentExecutor` 正常完成时将子智能体的完整消息序列（`messages`）及绑定的 OpenAI 工具 Schema（`tools`）无损追加至 `DEER_FLOW_HOME/role_traces/{thread_id}.jsonl`，默认不开启时零开销。

### Mod-5（含 `Mod-1b v3` 补强）：跨评测集工具参数兼容、消除读后 `sp_think` 空转陷阱与单调格式修复透传
- **修改文件**：`backend/packages/harness/deerflow/sp/agent_tools.py`、`deerflow/models/vllm_provider.py`、`dcc_harness/evaluation/benchmark_runner.py`
- **Phase 1 实测暴露的原版问题**：
  1. **跨 Benchmark `bash` Schema 不对称**：原生 SP2 仅在 `clause_provider.py`（`CLAUSE` 专用）实现了 `_normalize_shell_labels` 为省略 `description` 字段的 Qwen `bash(command=...)` 调用补齐默认描述，而在 `NBA` / `FinAuditing` 使用的 `VllmChatModel` 中缺失该兼容，导致 `4B` 子智能体的合法 Python 验算命令因缺 `description` 连续报错触发 `loop_capped (partial)`；
  2. **`Mod-1b` 下 `partial` 核验阻断 `public_format_repair`**：原生 `_output_contract_update` 一旦看到最近一次 `sp-coder` 观察为 `partial` 就直接返回 `None` 跳过格式修复，叠加 `Mod-1b` 放行后，若 `4B` 中枢输出了带推导前缀的正确答案（如 `"Based on calculations:\n\n**Answer: False.**"`），将跳过原生的格式自修直接报 `final_parse_error`；
  3. **读后 `sp_think` 无操作自旋与超步上限**：`audit_complete=True` 后保留无文件读取能力的 `sp_think` 会诱发小模型连续空转至 `max_actions-1`（`iters=13`），再叠加格式修复跳转触碰 `recursion_limit=256`（`GraphRecursionError`）。
- **修改内容**：
  1. 在 `VllmChatModel._create_chat_result` 统一内置 `bash` 缺省 `description` 补齐，使 `NBA`、`FinAuditing` 与 `CLAUSE` 在基座与微调各组间完全对称；
  2. `Mod-1` 读后核验阶段移除无实际作用的 `sp_think`（Inline 仅保留 `{sp_delegate}`，Artifact 保留 `{sp_finish, sp_delegate}`），并将 Central 图 `recursion_limit` 从 `max(256, 16*N)` 提升至 `max(512, 32*N)`；
  3. `Mod-1b` 在初审已完备的 Inline 交付上显式透传 `public_format_repair_update(state, contract, central=True)` 并强化裸值输出提示，确保答案正确但带 Markdown/前言的草稿可按原生机制完成一次格式收敛；
  4. **消除跨角色工具授权死锁（`_apply_task_tool_policy`）**：当小模型中枢委派 `sp-coder` 时若沿用了初审的 `metadata.tool_names=["read_file", "grep"]`，原生 `runtime.py` 会将 `sp-coder` 的 `bash`/`write_file` 剥夺，而原生验收器 `dr2_adapter` 又硬性要求 `data_processing` 类 `sp-coder` 必须产出 `bash` 执行退出码，形成 100% 死锁触发 `recovery_exhausted`。现保证 `sp-coder` 始终保留其角色允许的 `bash` 与 `write_file` 执行工具；
5. **消除前序连续 `sp_think` 自旋陷阱与 `sp-perception` 角色模型泄漏（`Mod-5b`）**：
   - 在 `CLAUSE` 任务中，中枢常在首轮执行一次 `sp_think` 记录审查规划；原生中间件未对连续 `THINK -> THINK` 施加状态转移约束（而 `CLAUSE` 的 `_central_control_channel` 又强制设置 `tool_choice="required"`），导致 `4B`–`32B` 模型在首轮 `sp_think` 后陷入连续重复调用 `sp_think` 直至 `recovery_exhausted`。现于 `SPFinishAvailabilityMiddleware._filter_request` 中规定：当上一轮动作为 `THINK` 时，下一轮自动隐藏无状态推进的 `sp_think`，强制中枢向 `sp_delegate` 推进；
   - 在 `benchmark_runner.py` 多角色异构路由中，当指定 `--researcher-model` 时同步将同属只读初审角色的 `sp-perception` / `sp-outline`（及未单独指定时的 `sp-reporter`）绑定至初审模型，防止在 `M10` / `M11` 组中 `CLAUSE` 委派 `perception` 时误继承 `app.models[0]`（即仅训过编排指令的 `central-lora`）。

### Mod-6：纯黑盒大模型网关接口调用记录器（`CLASP_RECORD_INTERFACE_CALLS`）
- **修改文件**：`dcc_harness/evaluation/benchmark_runner.py`（`_LoopLocalTransport`、`_run_task`）、`backend/packages/harness/deerflow/subagents/executor.py`（`SubagentExecutor._create_agent`）
- **原版问题**：事后从 `trace.jsonl` 的最终 `state["messages"]` 抽取训练数据会丢失 SP2 在每次调用 LLM 前动态组装/阅后即焚的上下文（如 Central 实时变化的 `TaskMemoryStack`、当前产物表、临时注入的 `<sp-text-delivery-protocol>` 及每轮动态裁剪的 `tools` 列表），导致训练与推理上下文失配。
- **修改内容**：当设置环境变量 `CLASP_RECORD_INTERFACE_CALLS=1` 时，完全不改动 SP2 内部控制逻辑，仅在最底层 `_LoopLocalTransport`（覆盖同步/异步生成与流式生成）拦截每次真实大模型请求的报文 `(messages, tools, tool_choice, response_format)` 与返回消息，按会话 ID 与角色身份（`central`、`sp-researcher`、`sp-coder` 等）落盘至 `attempts/*/interface_calls.jsonl`，供离线构建 TITO + 单会话 Token 前缀树 SFT 数据集。默认不开启时零开销。
