# SP2 报告模型与字数档位

三个模型通过同一个 `backend/scripts/evaluate_report_full.py` 运行研究、大纲、补研、写作和审查流程。运行脚本用 `--model-profile` 选择模型配置，用 `--length-band` 选择全文字数档位。

| 模型 | 参数 | 已配置档位 | 万字档 Outline 正文预算 |
|---|---|---:|---:|
| DeepSeek | `deepseek` | 10,000 / 20,000 / 30,000 | 3,000–4,000，默认 3,500 |
| Qwen3.8-27B v18 | `qwen27` | 10,000 | 7,800–9,000，默认 8,500 |
| Qwen3-30B-A3B | `qwen-a3b` | 10,000 | 9,000–9,500，默认 9,200 |

用已安装 SP2 依赖的 Python，从本分支根目录运行。可用 `--config` 指定现有 SP2 配置，两个千问配置另外指定本地 vLLM 模型及角色参数。用数据盘上的新目录作为 `--output`。下例准备 case17，加入 `--start` 启动完整任务。

```bash
python backend/scripts/evaluate_report_full.py \
  --model-profile qwen27 --length-band 10000 --ids 17 \
  --config /path/on/data-disk/SP2/config.yaml \
  --output /path/on/data-disk/run-case17 \
  --not-before 2026-12-01T00:00:00+00:00
```

Qwen3-30B-A3B 可通过 `--grammar-python` 或 `QWEN3_A3B_GRAMMAR_PYTHON` 指定安装了 xgrammar 的 Python，启用历史版本使用的结构化工具格式。运行时需要对应的 vLLM 服务。

后续为两个千问各自标定 20,000 和 30,000 字档后，分别在 `backend/scripts/report-models/qwen27.yaml` 和 `qwen-a3b.yaml` 的 `length_bands` 中添加测定的正文预算和留白。当前只登记已有的万字档。
