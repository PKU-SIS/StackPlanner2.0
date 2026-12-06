# Phase 2 Black-Box Prefix-Tree SFT Comparison (`Qwen3.5-4B`)

## Panel: `nba_dev36`

| Method | Done/Exp | `recov_exh` | `timeout` | Coder Verif% | Mean Sec | Key Metrics |
|---|---:|---:|---:|---:|---:|---|
| **B0: Single-ReAct (Base)** | `36/36` | `0` | `0` | - | 370.0s | Uncond=8.33% (Cond=8.33%) {'comp0': 0.1667, 'comp1': 0.0, 'comp2': 0.0833} |
| **B1: Single-ReAct (SFT)** | `36/36` | `0` | `0` | - | 1206.9s | Uncond=8.33% (Cond=8.33%) {'comp0': 0.1667, 'comp1': 0.0833, 'comp2': 0.0} |
| **M00: SP2 (Base + Base)** | `25/36` | `4` | `5` | 31% | 1192.5s | Uncond=11.11% (Cond=16.00%) {'comp0': 0.3333, 'comp1': 0.0, 'comp2': 0.0} |
| **v1-M10: Post-hoc Central-only** | `28/36` | `2` | `6` | 28% | 1185.6s | Uncond=11.11% (Cond=14.29%) {'comp0': 0.25, 'comp1': 0.0, 'comp2': 0.0833} |
| **v1-M01: Post-hoc Spec-only** | `21/36` | `1` | `14` | 22% | 1557.9s | Uncond=13.89% (Cond=23.81%) {'comp0': 0.3333, 'comp1': 0.0, 'comp2': 0.0833} |
| **v1-M11: Post-hoc RoleSep All** | `26/36` | `3` | `6` | 39% | 1165.3s | Uncond=19.44% (Cond=26.92%) {'comp0': 0.3333, 'comp1': 0.1667, 'comp2': 0.0833} |
| **v2-BB-Central: BlackBox Central-only** | `29/36` | `6` | `0` | 22% | 852.1s | Uncond=22.22% (Cond=27.59%) {'comp0': 0.3333, 'comp1': 0.25, 'comp2': 0.0833} |
| **v2-BB-Shared: BlackBox All (Shared 1-LoRA)** | `30/36` | `6` | `0` | 19% | 685.3s | Uncond=27.78% (Cond=33.33%) {'comp0': 0.4167, 'comp1': 0.3333, 'comp2': 0.0833} |
| **v2-BB-RoleSep: BlackBox All (Role-Sep LoRAs)** | `31/36` | `5` | `0` | 17% | 756.1s | Uncond=16.67% (Cond=19.35%) {'comp0': 0.4167, 'comp1': 0.0, 'comp2': 0.0833} |

## Panel: `fin_canary18`

| Method | Done/Exp | `recov_exh` | `timeout` | Coder Verif% | Mean Sec | Key Metrics |
|---|---:|---:|---:|---:|---:|---|
| **B0: Single-ReAct (Base)** | `18/18` | `0` | `0` | - | 284.7s | finre:{'macro_f1': 0.2667, 'acc': 0.6667, 'n': 6}; finmr:{'acc_pct': 16.67, 'ext_err_pct': 16.67, 'calc_err_pct': 33.33, 'n': 6}; finsm:{'f1@1_pct': 0.0, 'f1@5_pct': 0.0, 'hit@1_pct': 0.0, 'n': 6} |
| **B1: Single-ReAct (SFT)** | `18/18` | `0` | `0` | - | 300.8s | finre:{'macro_f1': 0.5833, 'acc': 0.6667, 'n': 6}; finmr:{'acc_pct': 16.67, 'ext_err_pct': 0.0, 'calc_err_pct': 16.67, 'n': 6}; finsm:{'f1@1_pct': 16.67, 'f1@5_pct': 6.67, 'hit@1_pct': 16.67, 'n': 6} |
| **M00: SP2 (Base + Base)** | `4/18` | `14` | `0` | 11% | 684.7s | finre:{'macro_f1': 0.2667, 'acc': 0.6667, 'n': 3}; finsm:{'f1@1_pct': 0.0, 'f1@5_pct': 0.0, 'hit@1_pct': 0.0, 'n': 1} |
| **v1-M10: Post-hoc Central-only** | `10/18` | `7` | `1` | 22% | 918.9s | finre:{'macro_f1': 0.2857, 'acc': 0.75, 'n': 4}; finmr:{'acc_pct': 0.0, 'ext_err_pct': 50.0, 'calc_err_pct': 50.0, 'n': 2}; finsm:{'f1@1_pct': 0.0, 'f1@5_pct': 12.5, 'hit@1_pct': 0.0, 'n': 4} |
| **v1-M01: Post-hoc Spec-only** | `5/18` | `12` | `1` | 11% | 977.7s | finre:{'macro_f1': 0.6667, 'acc': 1.0, 'n': 4}; finmr:{'acc_pct': 0.0, 'ext_err_pct': 100.0, 'calc_err_pct': 0.0, 'n': 1} |
| **v1-M11: Post-hoc RoleSep All** | `7/18` | `10` | `1` | 11% | 905.4s | finre:{'macro_f1': 0.2857, 'acc': 0.75, 'n': 4}; finmr:{'acc_pct': 0.0, 'ext_err_pct': 100.0, 'calc_err_pct': 0.0, 'n': 1}; finsm:{'f1@1_pct': 0.0, 'f1@5_pct': 16.67, 'hit@1_pct': 0.0, 'n': 2} |
| **v2-BB-Central: BlackBox Central-only** | `14/18` | `4` | `0` | 33% | 553.6s | finre:{'macro_f1': 0.6667, 'acc': 1.0, 'n': 5}; finmr:{'acc_pct': 0.0, 'ext_err_pct': 66.67, 'calc_err_pct': 33.33, 'n': 3}; finsm:{'f1@1_pct': 16.67, 'f1@5_pct': 16.67, 'hit@1_pct': 16.67, 'n': 6} |
| **v2-BB-Shared: BlackBox All (Shared 1-LoRA)** | `7/18` | `11` | `0` | 6% | 515.6s | finre:{'macro_f1': 0.6667, 'acc': 1.0, 'n': 3}; finmr:{'acc_pct': 0.0, 'ext_err_pct': 50.0, 'calc_err_pct': 50.0, 'n': 2}; finsm:{'f1@1_pct': 0.0, 'f1@5_pct': 0.0, 'hit@1_pct': 0.0, 'n': 2} |
| **v2-BB-RoleSep: BlackBox All (Role-Sep LoRAs)** | `7/18` | `10` | `0` | 17% | 422.9s | finre:{'macro_f1': 0.6667, 'acc': 1.0, 'n': 3}; finmr:{'acc_pct': 50.0, 'ext_err_pct': 0.0, 'calc_err_pct': 50.0, 'n': 2}; finsm:{'f1@1_pct': 0.0, 'f1@5_pct': 0.0, 'hit@1_pct': 0.0, 'n': 2} |
