# Phase 1 (`Qwen3.5-4B`) `2×2` Role-SFT Attribution Matrix & Baselines Summary

Generated: `2026-11-27 17:19 CST`
Suite Dir (`8A800-244`): `/data/pkuiti/qiuzh/harness-sft/runs/phase1_matrix_4b_20261126`

## 1. Completion Status (18 Cells = 3 Panels × 6 Arms)
- **`RuleArena-NBA` (`nba_dev36`)**: **6/6 Arms 100% Completed & Scored**
- **`CLAUSE EVAL3` (`clause_canary20`)**: **6/6 Arms 100% Completed & Scored**
- **`FinAuditing` (`fin_canary18`)**: **5/6 Arms 100% Inference Done** (`B1_react_sft` at `14/18` finishing last 4 tasks). `FinRE` & `FinSM` deterministically scored offline across all 6 arms; `FinMR` (6 LLM-judge items) queued for `18:05 CST` off-peak window.
- *Note on `Qwen3.5-9B` LoRAs*: The 3 in-flight `9B` role LoRAs (`central-lora` loss `0.2007`, `researcher-lora` loss `0.0370`, `coder-lora` loss `0.1388`) finished saving cleanly to `/mnt/nas/qiuzh_clasp/loras_9b/`; all further `9B` training/evaluation is paused pending training design alignment.

---

## 2. Benchmark Results Across the `2×2` Role-SFT Matrix (`Qwen3.5-4B`)

### A. `RuleArena-NBA` (`nba_dev36`, N=36 — Unconditional Accuracy & Tier Breakdown)

| Arm | Architecture / Trained Roles | Completed | Coder Verif% | Uncond Acc | Cond Acc | `comp0` | `comp1` | `comp2` |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `B0_react_base` | Single-Agent ReAct (Base) | `36/36` | - | `8.33%` | `8.33%` | `16.67%` | `0.00%` | `8.33%` |
| `B1_react_sft` | Single-Agent ReAct (**ReAct-LoRA**) | `36/36` | - | `8.33%` | `8.33%` | `16.67%` | `8.33%` | `0.00%` |
| `M00_base_base` | Closed-Loop SP2 (Base + Base) | `25/36` | `31%` | `11.11%` | `16.00%` | `33.33%` | `0.00%` | `0.00%` |
| `M10_central_only` | Closed-Loop SP2 (**Central-LoRA** + Base) | `28/36` | `28%` | `11.11%` | `14.29%` | `25.00%` | `0.00%` | `8.33%` |
| `M01_spec_only` | Closed-Loop SP2 (Base + **Spec-LoRAs**) | `21/36` | `22%` | `13.89%` | `23.81%` | `33.33%` | `0.00%` | `8.33%` |
| **`M11_clasp_co_sft`** | Closed-Loop SP2 (**Central + Spec LoRAs**) | `26/36` | **`39%`** | **`19.44%`** | **`26.92%`** | **`33.33%`** | **`16.67%`** | **`8.33%`** |

### B. `CLAUSE EVAL3` (`clause_canary20`, N=20 — Micro F1, Miss Rate, Extra Rate)

| Arm | Architecture / Trained Roles | Completed | Coder Verif% | Micro F1 | Miss Rate (↓) | Extra Rate (↓) |
|---|---|---:|---:|---:|---:|---:|
| `B0_react_base` | Single-Agent ReAct (Base) | `14/20` | - | `0.1910` | `0.7736` | `0.8349` |
| `B1_react_sft` | Single-Agent ReAct (**ReAct-LoRA**) | `16/20` | - | `0.1589` | `0.8387` | `0.8434` |
| `M00_base_base` | Closed-Loop SP2 (Base + Base) | `9/20` | ~`25%` | `0.1414` | `0.8333` | `0.8772` |
| `M10_central_only` | Closed-Loop SP2 (**Central-LoRA** + Base) | `10/20` | `40%` | `0.0476` | `0.9231` | `0.9655` |
| `M01_spec_only` | Closed-Loop SP2 (Base + **Spec-LoRAs**) | `6/20` | `35%` | `0.0339` | `0.9583` | `0.9714` |
| **`M11_clasp_co_sft`** | Closed-Loop SP2 (**Central + Spec LoRAs**) | `11/20` | `30%` | **`0.2077`** | **`0.7317`** | **`0.8305`** |

### C. `FinAuditing` (`fin_canary18`, N=18 — Completion + Local Deterministic `FinRE` & `FinSM`)

| Arm | Completed / Done | `FinRE` Uncond Acc | `FinRE` Cond Acc (`Macro-F1`) | `FinSM` Cond `HR@1` (`Macro-F1@1`) | `FinMR` (Off-Peak Judge) |
|---|---:|---:|---:|---:|---|
| `B0_react_base` | `18 / 18` | `66.67%` | `66.67%` (`0.2667`) | `0.00%` (`0.00%`, n=6) | `16.67%` (calc_err `33.3%`) |
| `B1_react_sft` | `14 / 18` *(running)* | `66.67%` | `66.67%` (`0.5833`) | `0.00%` (`0.00%`, n=2) | Pending `18:05 CST` |
| `M00_base_base` | `4 / 18` | `33.33%` | `66.67%` (`0.2667`) | `0.00%` (`0.00%`, n=1) | `0.00%` (n=0 completed) |
| `M10_central_only` | **`10 / 18`** | `50.00%` | `75.00%` (`0.2857`) | **`25.00%` (`12.50%`, n=4)** | Queued `18:05 CST` (n=2) |
| `M01_spec_only` | `5 / 18` | **`66.67%`** | **`100.00%` (`0.6667`)** | `n=0` completed | `0.00%` (n=1) |
| `M11_clasp_co_sft` | `7 / 18` | `50.00%` | `75.00%` (`0.2857`) | **`50.00%` (`14.29%`, n=2)** | Queued `18:05 CST` (n=1) |

---

## 3. Key Takeaways & Diagnostic Bottlenecks for Next-Stage Training Discussion

1. **Multi-Role Co-SFT (`M11`) vs. Single-Agent ReAct SFT (`B1`)**:
   - Under identical `Qwen3.5-4B` backbone and outcome-verified teacher data, `B1_react_sft` stalls at `8.33%` on `NBA` and degrades to `0.1589` on `CLAUSE`, whereas `M11_clasp_co_sft` reaches **`19.44%` (`2.33×`)** on `NBA` and **`0.2077` (`+30.7%`)** on `CLAUSE`.
2. **Severe Cross-Role Interface Mismatch under Partial SFT (`M10` / `M01` on `CLAUSE`)**:
   - Training only one side of a multi-agent protocol (`M10: 0.0476`, `M01: 0.0339`) can actually perform *worse* than `M00` (`0.1414`) due to handoff expectation mismatch, before rebounding strongly when co-trained (`M11: 0.2077`).
3. **Three Concrete Training Weaknesses Exposed in `v1` Off-Policy SFT**:
   - **Off-Policy Exposure Bias (`recovery_exhausted` on `FinAuditing`: `M11` `7/18` vs `M10` `10/18`)**: `central-lora` was trained exclusively on clean `671B` teacher specialist outputs; when `4B` specialists return noisy/partial outputs on 9-file XBRL tasks, `central-lora` lacks recovery trajectories over *student-distribution* errors.
   - **Missing `sp-perception` (`CLAUSE` Auditor) Supervision in `researcher_sft.jsonl`**: `v1` extracted `sp-researcher` (`NBA`/`FinAuditing`) and `sp-coder`, leaving `sp-perception` (`72` verified `CLAUSE` auditor traces on disk) out of `researcher-lora` training.
   - **Pure Imitation Ceiling on Complex Rule Logic (`NBA comp2 = 8.33%` & Verbose Reading Timeouts)**: Teacher distillation teaches *when* to verify (`Coder Verif% = 39%`), solving `comp1` (`16.67%`), but does not teach `4B` `sp-coder` to self-correct subtle multi-exception Python bugs or compact over-fragmented `read_file` loops (`5–6` timeout cases).
