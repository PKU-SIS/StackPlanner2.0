# Harness-SFT 跨窗口完整上下文交接文档（Handoff Context）

## 1. 研究目标与范围
- **核心课题**：面向多智能体系统 **StackPlanner 2.0 (`SP2`, baseline commit `1fa314da6ac6e5997d2f464d80120fd9540c102e`)** 的 **Harness Post-Training / 黑盒 SFT 与后续 RL** 研究（应用场景：DCC 文档合规审查）。
- **评测基准（严格排除 `CLAUSE`，禁止触碰封存 `test` 集）**：
  - `RuleArena-NBA`：开发集面板 `nba_dev36`（36 题，按复杂度 `comp0/1/2` 各 12 题分层固定抽样），训练集共 137 题。
  - `FinAuditing`：开发集面板 `fin_canary18`（18 题：`6 FinRE + 6 FinMR + 6 FinSM`），训练集共 240 题。
- **底座学生模型**：`Qwen/Qwen3.5-4B`（关闭思考模式 `enable_thinking=False`，`max_model_len=65536`）。
- **教师模型**：官方 API `deepseek-flash`（`deepseek-chat`）。

---

## 2. 服务器、环境与硬性运行约束
1. **两台 8×A800-80GB 服务器**：
   - **`8A800-244`（主力存储与训练/评测机）**：`ssh -i ~/.ssh/id_ed25519_8a800_244 qiuzh@123.59.6.244`
     - 项目根目录：`/data/pkuiti/qiuzh/harness-sft/`（注意：`/data` 剩余约 `31G`，`/mnt/nas` 已满 `0B`；大体积临时缓存务必放在 `/dev/shm`，有 `>300G` 内存空间，用完即清）。
     - 基础环境：`/home/qiuzh/work/sp-research/runtime-venv/bin/python`；模型路径：`/home/qiuzh/work/models/Qwen/Qwen3.5-4B`。
   - **`8A800-245`**：`ssh -i ~/.ssh/id_ed25519_8a800_245 qiuzh@123.59.6.245`
     - 装有支持 `Qwen3.5` 的 `vLLM 0.19.1` 环境：`/data1/gyc/sft_eval_runtime_245_20261026`（禁止往 `245` 的 `/` 或 `/data1` 写持久文件；在 `244` 评测时可通过内网万兆直传将该环境解压至 `244:/dev/shm` 启动本地 `127.0.0.1` `vLLM`）。
2. **本地工作区（Mac）**：`/Users/dennis/science/harness-sft/`（所有核心训练/建树/评测脚本在 `scripts/`，汇总报告在 `results/`）。
3. **运维红线**：
   - **DeepSeek API 错峰规则**：北京时间周一至周五 `08:55–12:05` 及 `13:55–18:05` 严禁发起官方 DeepSeek API 请求（含 `FinMR` 裁判打分），其余时段与周末全天可用（脚本内置 `deepseek_offpeak_guard.py`）。
   - **共享机器礼仪**：严禁动其他用户进程；每阶段实验跑完立即汇报并暂停讨论，不擅自推进后续大阶段。

---

## 3. 已完成工作与关键路径清单

### 3.1 第一阶段（已完成对照基线）：事后状态提取 SFT（Post-hoc State SFT）
- **机制缺陷**：从 `trace.jsonl` 事后还原消息，丢失了 SP2 运行时每轮动态注入中枢的约 `21 KB` `TaskMemoryStack` 与阶段控制协议，并在 `18,432` tokens 处截断。
- **结果路径**：远端 `8A800-244:/data/pkuiti/qiuzh/harness-sft/runs/phase1_matrix_4b_20261126/`；本地 `results/phase1_matrix_4b/SUMMARY_4B_MATRIX.md`。

### 3.2 第二阶段（当前已完成）：黑盒网关录制 + TITO + 会话前缀树 SFT
1. **黑盒网关录制教师轨迹**：
   - 在 SP2 模型入口挂载轻量网关录制器，原样记录每次 LLM 请求的 `messages + tools` 与原始输出。
   - `deepseek-flash` 在 `377` 道训练题（`137 NBA + 240 FinAuditing`）上跑完，经**三级拒绝采样**保留 **126 条终局正确轨迹**：
     - 第一层：官方评测器终局正确性过滤（`126/377` 通过）；
     - 第二层：子智能体剔除触发 `turn/token/loop_capped` 的异常会话与 `helper_*`，中枢保留完整恢复调度轨迹；
     - 第三层：按线上 `vLLM` 规则归一化后执行 `Qwen3.5-4B` Token-In-Token-Out (TITO) 严格前缀校验；单次调用 `>40,960` tokens 整次跳过、绝不截断尾部。
   - 远端录制目录：`8A800-244:/data/pkuiti/qiuzh/harness-sft/teacher_traces_bb/`。
2. **会话前缀树（Session Prefix-Tree）数据集**（脚本：`scripts/build_blackbox_prefix_tree_sft.py`，远端：`8A800-244:/data/pkuiti/qiuzh/harness-sft/datasets/blackbox_sft_v2/`）：
   - 纯追加会话自动合并为极大叶子序列，动态改写会话（如 `Central` 每轮重写 `TaskMemoryStack`）自动分叉，共享前缀祖先仅在首条分支监督一次：
     - `bb_central.jsonl`：`466` 次调用 → **`466` 条分支**（合并率 `0%`，`179,742` 监督 tokens）；
     - `bb_researcher.jsonl`：`1,149` 次调用 → **`206` 条分支**（合并率 `82.1%`，`151,139` 监督 tokens）；
     - `bb_coder.jsonl`：`1,853` 次调用 → **`158` 条分支**（合并率 `91.5%`，`691,473` 监督 tokens）；
     - `bb_shared_all.jsonl`：`3,468` 次调用 → **`830` 条分支**（合并率 `76.1%`，`Central` 自然占比 `56.1%`，`1,022,354` 监督 tokens）。
3. **4 个已训好的黑盒 LoRA 权重**（脚本：`scripts/train_blackbox_lora.py`，含分块 `lm_head` 显存优化，`r=16, alpha=32, epochs=2, max_seq_len=40960`）：
   - 远端保存于 `8A800-244:/data/pkuiti/qiuzh/harness-sft/loras_4b_bb/{bb-central-lora, bb-researcher-lora, bb-coder-lora, bb-shared-all-lora}`。
4. **干净无争抢评测结果目录**：
   - `--max-tokens 4096` 无争抢版：`8A800-244:/data/pkuiti/qiuzh/harness-sft/runs/phase2_bb_eval_4b_clean/`（本地 `results/phase2_blackbox_4b/comparison_report.md`）
   - `--max-tokens 8192` 验证版：`8A800-244:/data/pkuiti/qiuzh/harness-sft/runs/phase2_bb_eval_4b_mt8192/`（本地 `results/phase2_blackbox_4b/comparison_report_mt8192.md`）

---

## 4. 核心实验指标对比（`Qwen3.5-4B`，无算力争抢，`timeout = 0`）

### 4.1 `nba_dev36`（36 题）
- `B0` Single-ReAct (Base) / `B1` Single-ReAct (SFT)：完成 `36/36`，准确率均为 **`8.33%`**
- `M00` SP2 全底座：完成 `25/36`，无条件准确率 **`11.11%`**（条件 `16.00%`）
- 第一阶段最优 `v1-M11`（事后提取全角色分训）：完成 `26/36`，无条件准确率 **`19.44%`**（条件 `26.92%`）
- **第二阶段黑盒 SFT（`--max-tokens 4096`）**：
  - **`BB_All_Shared`（共享单 LoRA）**：完成 **`30/36`**，**无条件准确率 `27.78%`（条件 `33.33%`，`comp0=41.7% / comp1=33.3% / comp2=8.3%`）** —— 全场最高，较第一阶段最优提升 **`+8.34` 个百分点（相对 `+42.9%`）**，子智能体工具死循环 `0` 题。
  - **`BB_Central_Only`（仅训中枢）**：完成 **`29/36`**，**无条件准确率 `22.22%`**（条件 `27.59%`，较第一阶段 `v1-M10` `11.11%` 翻倍）。
  - **`BB_All_RoleSep`（三角色分训）**：完成 **`31/36`**（`mt=8192` 下升至 **`33/36` = 91.7%**），无条件准确率 `16.67%`。

### 4.2 `fin_canary18`（18 题：`6 FinRE + 6 FinMR + 6 FinSM`）
- `B0` / `B1` 单智能体：完成 `18/18`；`B1` 为 `FinRE F1=0.5833`、`FinMR Acc=16.67%`、`FinSM F1@1=16.67%`。
- 第一阶段最优完成率 `v1-M10`：完成 `10/18`（`FinRE F1=0.2857`，`FinSM F1@1=0.0%`）。
- **第二阶段黑盒 SFT**：
  - **`BB_Central_Only`**：`mt=4096` 完成 **`14/18`**，`mt=8192` 进一步升至 **`15/18`（`83.3%`，所有多智能体组最高）**，且 **`FinRE` Macro-F1 = `0.6667`（Acc `100%`, n=5）**、**`FinSM` 6/6 全完成且 `F1@1 = 33.33% / F1@5 = 22.22%`（全场最高，是 `B1` 的 2 倍）**。
  - **`BB_All_Shared` / `BB_All_RoleSep`**：完成 `7/18`（`mt=8192` 下为 `8/18`），其中 `BB_All_RoleSep` 在完成的 `FinMR` 上达 `50.0%`（1/2）。

---

## 5. 已彻查的底层机制与待推进问题（供新窗口直接讨论）
1. **子智能体 `token_capped` 真实机制（重大排查结论）**：
   - SP2 的 `--max-tokens` 仅作用于 `Central`；子智能体在 `clasp_benchmarks_mono.yaml` 中未限制单轮 `max_tokens`，单轮实际可一直生成到 `65,536` 总窗口耗尽。
   - `NBA` 剩余 6 道未完成复杂题中，`Researcher` 在 `temperature=0.0` 贪婪解码下陷入自我怀疑重复推演循环，**单轮连续生成 `30,000 ~ 37,750` 个 Token 直至打满 `65,536` 总窗口**。因此改进方向不是继续放宽长度，而是**给子智能体设置合理的单轮 `max_tokens`（如 `4096`）+ 轻微温度/重复惩罚，或引导将多笔薪资计算委派给 `Coder` 执行**。
2. **全角色共享单 LoRA vs 仅训中枢的互补现象**：
   - `NBA` 上 `BB_All_Shared`（`27.78%`）显著优于 `BB_Central_Only`（`22.22%`）与 `BB_All_RoleSep`（`16.67%`）；
   - 但在强门禁任务 `FinAuditing` 上，纯正样本子智能体 SFT 因构建时跳过了 `>40,960` 超长调用，导致子智能体倾向于“查到答案提前收工”（触发 `evidence_gaps` 源文件全读门禁拦截 4–5 题）以及 `FinSM` 二维数组 `[["us-gaap:..."]]` Schema 过拟合（2–4 题），反而不训子智能体的 `BB_Central_Only` 达到 `15/18` 完成与 `FinSM F1@1=33.33%`。
3. **下一窗口可直接切入的讨论方向**：
   - 如何结合 `BB_Central_Only` 的门禁稳健性与 `BB_All_Shared` 的任务推理能力（例如改进子智能体 SFT 数据覆盖、修正推理配置，或基于当前黑盒 TITO + 前缀树底座切入 **黑盒 RL 训练**）。
