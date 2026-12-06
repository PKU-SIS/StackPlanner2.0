# Phase 0 Suite Diagnostic Summary

| Panel | Model | Mode | Done/Exp | Verif% (Coder%) | Mean Deleg | Mean Sec | Key Metrics |
|---|---|---|---:|---:|---:|---:|---|
| `clause_canary20` | `deepseek-flash` | `single_react` | 13/20 | - | tools:19.7 | 46.2s | F1=0.196 (Miss=0.5208, Extra=0.8768, RL=0.7207) |
| `clause_canary20` | `deepseek-flash` | `sp2_closed` | 12/20 | 75% (75%) | 3.90 | 138.2s | F1=0.2569 (Miss=0.4048, Extra=0.8362, RL=0.6674) |
| `clause_canary20` | `deepseek-flash` | `sp2_closed_mono` | 13/20 | 75% (75%) | 3.45 | 139.2s | F1=0.2232 (Miss=0.44, Extra=0.8607, RL=0.6938) |
| `clause_canary20` | `deepseek-flash` | `sp2_open` | 16/20 | 15% (15%) | 2.25 | 74.5s | F1=0.2374 (Miss=0.4915, Extra=0.8452, RL=0.6454) |
| `clause_canary20` | `qwen3-32b` | `single_react` | 20/20 | - | tools:3.95 | 34.3s | F1=0.2083 (Miss=0.8649, Extra=0.5455, RL=0.9641) |
| `clause_canary20` | `qwen3-32b` | `sp2_closed` | 7/20 | 0% (0%) | 2.60 | 72.7s | F1=0.0 (Miss=1.0, Extra=1.0, RL=None) |
| `clause_canary20` | `qwen3-32b` | `sp2_open` | 13/20 | 0% (0%) | 1.95 | 54.8s | F1=0.0896 (Miss=0.9348, Extra=0.8571, RL=0.9333) |
| `fin_canary18` | `deepseek-flash` | `single_react` | 18/18 | - | tools:17.28 | 19.8s | finre:{'macro_f1': 1.0, 'acc': 1.0, 'n': 6}; finmr:{'acc_pct': 33.33, 'ext_err_pct': 50.0, 'calc_err_pct': 16.67, 'n': 6}; finsm:{'f1@1_pct': 33.33, 'f1@5_pct': 33.33, 'n': 6} |
| `fin_canary18` | `deepseek-flash` | `sp2_closed` | 16/18 | 67% (67%) | 2.56 | 45.3s | finre:{'macro_f1': 1.0, 'acc': 1.0, 'n': 5}; finmr:{'acc_pct': 40.0, 'ext_err_pct': 40.0, 'calc_err_pct': 20.0, 'n': 5}; finsm:{'f1@1_pct': 33.33, 'f1@5_pct': 15.0, 'n': 6} |
| `fin_canary18` | `deepseek-flash` | `sp2_closed_mono` | 15/18 | 61% (61%) | 2.89 | 96.0s | finre:{'macro_f1': 0.6667, 'acc': 1.0, 'n': 4}; finmr:{'acc_pct': 40.0, 'ext_err_pct': 60.0, 'calc_err_pct': 0.0, 'n': 5}; finsm:{'f1@1_pct': 33.33, 'f1@5_pct': 13.33, 'n': 6} |
| `fin_canary18` | `deepseek-flash` | `sp2_open` | 18/18 | 0% (0%) | 1.89 | 27.7s | finre:{'macro_f1': 1.0, 'acc': 1.0, 'n': 6}; finmr:{'acc_pct': 16.67, 'ext_err_pct': 50.0, 'calc_err_pct': 33.33, 'n': 6}; finsm:{'f1@1_pct': 33.33, 'f1@5_pct': 15.0, 'n': 6} |
| `fin_canary18` | `qwen3-32b` | `single_react` | 18/18 | - | tools:3.28 | 16.5s | finre:{'macro_f1': 0.6296, 'acc': 0.8333, 'n': 6}; finmr:{'acc_pct': 0.0, 'ext_err_pct': 50.0, 'calc_err_pct': 33.33, 'n': 6}; finsm:{'n': 6} |
| `fin_canary18` | `qwen3-32b` | `sp2_closed` | 0/18 | 0% (0%) | 3.00 | 112.5s |  |
| `fin_canary18` | `qwen3-32b` | `sp2_open` | 0/18 | 0% (0%) | 3.00 | 100.0s |  |
| `nba_dev36` | `deepseek-flash` | `single_react` | 35/36 | - | tools:14.5 | 27.4s | Acc=0.3056 {'comp0': 0.5, 'comp1': 0.3333, 'comp2': 0.0833} |
| `nba_dev36` | `deepseek-flash` | `sp2_closed` | 33/36 | 100% (100%) | 2.47 | 103.2s | Acc=0.4167 {'comp0': 0.5833, 'comp1': 0.4167, 'comp2': 0.25} |
| `nba_dev36` | `deepseek-flash` | `sp2_closed_mono` | 35/36 | 100% (100%) | 2.39 | 86.5s | Acc=0.3889 {'comp0': 0.4167, 'comp1': 0.5, 'comp2': 0.25} |
| `nba_dev36` | `deepseek-flash` | `sp2_open` | 36/36 | 0% (0%) | 1.00 | 18.8s | Acc=0.3889 {'comp0': 0.5, 'comp1': 0.5, 'comp2': 0.1667} |
| `nba_dev36` | `qwen3-32b` | `single_react` | 36/36 | - | tools:7.06 | 82.4s | Acc=0.2778 {'comp0': 0.3333, 'comp1': 0.25, 'comp2': 0.25} |
| `nba_dev36` | `qwen3-32b` | `sp2_closed` | 32/36 | 0% (0%) | 1.64 | 96.4s | Acc=0.4167 {'comp0': 0.5833, 'comp1': 0.4167, 'comp2': 0.25} |
| `nba_dev36` | `qwen3-32b` | `sp2_open` | 30/36 | 0% (0%) | 1.69 | 92.7s | Acc=0.2778 {'comp0': 0.25, 'comp1': 0.3333, 'comp2': 0.25} |
