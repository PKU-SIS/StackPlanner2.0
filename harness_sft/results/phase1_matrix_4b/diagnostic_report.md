# Phase 0 Suite Diagnostic Summary

| Panel | Model | Mode | Done/Exp | Verif% (Coder%) | Mean Deleg | Mean Sec | Key Metrics |
|---|---|---|---:|---:|---:|---:|---|
| `clause_canary20` | `Qwen3.5-4B` | `B0_react_base` | 14/20 | - | tools:3.5 | 343.4s | F1=0.191 (Miss=0.7736, Extra=0.8349, RL=0.7343) |
| `clause_canary20` | `Qwen3.5-4B` | `B1_react_sft` | 16/20 | - | tools:5.45 | 683.5s | F1=0.1589 (Miss=0.8387, Extra=0.8434, RL=0.7462) |
| `clause_canary20` | `Qwen3.5-4B` | `M00_base_base` | 0/0 | - | tools:- | - | {'error': 'missing eval report.json'} |
| `clause_canary20` | `Qwen3.5-4B` | `M01_spec_only` | 6/20 | 35% (35%) | 1.75 | 1525.0s | F1=0.0339 (Miss=0.9583, Extra=0.9714, RL=0.4059) |
| `clause_canary20` | `Qwen3.5-4B` | `M10_central_only` | 10/20 | 45% (40%) | 2.00 | 1506.2s | F1=0.0476 (Miss=0.9231, Extra=0.9655, RL=0.4061) |
| `clause_canary20` | `Qwen3.5-4B` | `M11_clasp_co_sft` | 11/20 | 30% (30%) | 1.90 | 1474.4s | F1=0.2077 (Miss=0.7317, Extra=0.8305, RL=0.3449) |
| `fin_canary18` | `Qwen3.5-4B` | `B0_react_base` | 18/18 | - | tools:11.78 | 284.7s | finre:{'macro_f1': 0.2667, 'acc': 0.6667, 'n': 6}; finmr:{'acc_pct': 16.67, 'ext_err_pct': 16.67, 'calc_err_pct': 33.33, 'n': 6}; finsm:{'f1@1_pct': 0.0, 'f1@5_pct': 0.0, 'hit@1_pct': 0.0, 'n': 6} |
| `fin_canary18` | `Qwen3.5-4B` | `B1_react_sft` | 0/0 | - | tools:- | - | {'error': 'missing eval report.json'} |
| `fin_canary18` | `Qwen3.5-4B` | `M00_base_base` | 4/18 | 17% (11%) | 2.94 | 684.7s | finre:{'macro_f1': 0.2667, 'acc': 0.6667, 'n': 3}; finsm:{'f1@1_pct': 0.0, 'f1@5_pct': 0.0, 'hit@1_pct': 0.0, 'n': 1} |
| `fin_canary18` | `Qwen3.5-4B` | `M01_spec_only` | 5/18 | 11% (11%) | 2.78 | 977.7s | finre:{'macro_f1': 0.6667, 'acc': 1.0, 'n': 4}; finmr:{'acc_pct': 0.0, 'ext_err_pct': 100.0, 'calc_err_pct': 0.0, 'n': 1} |
| `fin_canary18` | `Qwen3.5-4B` | `M10_central_only` | 10/18 | 28% (22%) | 2.83 | 918.9s | {'error': 'missing eval report.json'} |
| `fin_canary18` | `Qwen3.5-4B` | `M11_clasp_co_sft` | 7/18 | 11% (11%) | 2.67 | 905.4s | {'error': 'missing eval report.json'} |
| `nba_dev36` | `Qwen3.5-4B` | `B0_react_base` | 36/36 | - | tools:2 | 370.0s | Acc=0.0833 {'comp0': 0.1667, 'comp1': 0.0, 'comp2': 0.0833} |
| `nba_dev36` | `Qwen3.5-4B` | `B1_react_sft` | 36/36 | - | tools:2.14 | 1206.9s | Acc=0.0833 {'comp0': 0.1667, 'comp1': 0.0833, 'comp2': 0.0} |
| `nba_dev36` | `Qwen3.5-4B` | `M00_base_base` | 25/36 | 33% (31%) | 1.94 | 1192.5s | Acc=0.1111 {'comp0': 0.3333, 'comp1': 0.0, 'comp2': 0.0} |
| `nba_dev36` | `Qwen3.5-4B` | `M01_spec_only` | 21/36 | 28% (22%) | 1.75 | 1557.9s | Acc=0.1389 {'comp0': 0.3333, 'comp1': 0.0, 'comp2': 0.0833} |
| `nba_dev36` | `Qwen3.5-4B` | `M10_central_only` | 28/36 | 31% (28%) | 2.00 | 1185.6s | Acc=0.1111 {'comp0': 0.25, 'comp1': 0.0, 'comp2': 0.0833} |
| `nba_dev36` | `Qwen3.5-4B` | `M11_clasp_co_sft` | 26/36 | 42% (39%) | 2.06 | 1165.3s | Acc=0.1944 {'comp0': 0.3333, 'comp1': 0.1667, 'comp2': 0.0833} |
