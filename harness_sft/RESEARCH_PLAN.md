# StackPlanner 2.0 (SP2) Harness Post-Training 研究方案（v1 定稿版）

> **核心定位（`CLaSP`: *Closed-Loop Asymmetric Harness & Specialist Post-Training*）**：
> 1. **统一论文故事**：以 **“共享基座上的闭环非对称多角色协同后训练（`CLaSP`）”** 为完整方法，将 **`Central-Only SFT`**、**`Specialist-Only SFT`** 与 **`去 Harness 单智能体蒸馏（CoA 范式）`** 作为三大核心消融（Ablations），同时吃满 Central 闭环控制与 Specialist 执行提质的双重红利，并通过 vLLM Multi-LoRA 实现零额外显存开销部署。
> 2. **原生 SP2 可配置改造**：所有对 SP2 的逻辑修改均由显式 Config 开关控制，完整台账见 [docs/SP2_MODIFICATIONS.md](docs/SP2_MODIFICATIONS.md)。
> 3. **技术边界**：聚焦独立的 Harness Post-Training（输入锚定解耦 SFT + 校准回执 + 接口级反事实恢复 SFT/Step-DPO），暂不耦合 RL。
> 4. **教师与算力**：`8A800-244`（`152G` 磁盘余量 + 空闲 GPU 5 + `8000` 端口常驻 `Qwen3-32B`）与共享 `/mnt/nas`（`566G` 余量）作为主实验底座（避开磁盘已达 100% 的 `8A800-245` 本地写入）；通过 [scripts/deepseek_offpeak_guard.py](scripts/deepseek_offpeak_guard.py) 在 DeepSeek 官方波谷时段（工作日 `12:05–13:55`、`18:05–08:55` 及周末全天）自动化合成高质量闭环轨迹。

---

## 一、拟对原生 SP2 实施的 3 项逻辑修改（详见 `docs/SP2_MODIFICATIONS.md`）

1. **Mod-1（核心闭环解锁）**：修改 `deerflow/sp/agent_tools.py`（`SPFinishAvailabilityMiddleware`, `L1388–L1410`），新增 `enable_post_read_verification`，解除初审 `audit_complete` 后强制剥夺 `SP_CONTROL_TOOL_NAMES` 的硬锁，使 Central 能在读后按需委派 `sp-coder`（Python 算术/规则核查）或 `sp-researcher`（矛盾点补证）。
2. **Mod-2（消除首轮空转）**：修改 `deerflow/sp/central/prompt.py`（`L46–L55`），新增 `skip_empty_memory_preflight`，在非交互单题隔离评测且长期记忆为空时跳过首轮强制 `sp_recall_memory`。
3. **Mod-3（上下文卫生与异构 LoRA 路由）**：对初始 Worker 载荷中逐字节重复的 `latest_user_input` 与 `original_query` 去重，统一 `max_tokens >= 4096`，并支持按角色传入独立模型/LoRA 名称（`--central-model` / `--researcher-model` / `--coder-model`）。

---

## 二、`CLaSP` 三大方法模块

1. **M1 阶段非对称与输入锚定 `Args` 加权 SFT（Grounding-Constrained Interface SFT）**：
   - 读前保持极简结构化分派；对 `sp_delegate` 参数中未出现在当前可见输入中的训练集专有实体词降权，彻底消除跨题背诵会计科目/实体名的过拟合幻觉。
2. **M2 校准型回执专员微调（Handoff-Calibrated Specialist SFT）**：
   - 训练 `LoRA-Researcher` 输出诚实的边界不确定项与结构化证据，抑制 `CLAUSE` 假阳性（`Extra`）爆炸；训练 `LoRA-Coder` 编写确定性 Python 规则/薪资帽/财务勾稽验算脚本。
3. **M3 接口级在线反事实恢复训练（Counterfactual Interface Recovery）**：
   - 在学生 Specialist 真实产生的非完美回执状态上，利用波谷 `DeepSeek` 采样单步反事实分支（直接交付 vs 启动 Coder 验算 vs 定向重读），教会 `LoRA-Central` 在精度与 Token 成本之间做最优闭环决策。

---

## 三、分阶段执行路线图

- **Phase 0（第 1–3 天）**：在 `8A800-244:/data/pkuiti/qiuzh/harness-sft/` 归拢 SP2 源码与三套 DCC 数据（`clause-eval3-v1` 已在 `244` 就绪，同步 `finauditing-80-20-v1` 与 `rulearena-nba-80-20-v1`），落地 `Mod-1~3` 并通过测试，冻结 `CLAUSE-Val120` 与 `FinAuditing-Val120`，跑通 `Single-Agent` vs `SP2 Open-Loop` vs `SP2 Closed-Loop` 零样本对账表。
- **Phase 1（第 4–10 天）**：利用夜间/周末波谷 `DeepSeek` 合成闭环多角色示范轨迹，完成 `4B/9B` 上的 `2×2` 角色 SFT 归因矩阵与 `Single-Agent SFT` 对照（产出论文核心 Motivation 图表）。
- **Phase 2（第 11–21 天）**：完整实现 `CLaSP`（`M1 + M2 + M3`）及全组件消融实验。
- **Phase 3（第 22–30 天）**：在封存测试集 `CLAUSE Test (500)`、`FinAuditing Test (220)`、`NBA Test (43)` 出最终主表，并扩展至 `CUAD`、`WideSearch` 与 `MuSiQue-Full` 绘制精度-成本帕累托前沿。
