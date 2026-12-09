# SP2 报告模型与字数档位

三个模型通过同一个 `backend/scripts/evaluate_report_full.py` 运行研究、大纲、补研、写作和审查流程。运行脚本用 `--model-profile` 选择模型配置，用 `--length-band` 选择全文字数档位。

全链路评测使用 `query.jsonl` 中标记为 `zh` 的题目。下表列出 Outline 分配给各章的正文预算范围，括号内为默认值。全文按所选字数档位的 ±10% 验收。

| 模型 | 参数 | 1 万字档 | 2 万字档 | 3 万字档 |
|---|---|---:|---:|---:|
| DeepSeek | `deepseek` | 3,000–4,000（3,500） | 8,000–11,500（9,500） | 13,000–16,500（15,000） |
| Qwen3.8-27B v18 | `qwen27` | 7,800–9,000（8,500） | 18,500–20,000（19,500） | 30,000–30,800（30,500） |
| Qwen3-30B-A3B | `qwen-a3b` | 9,000–9,500（9,200） | 18,000–20,000（19,500） | 27,000–30,000（28,500） |

Qwen3.8-27B 的 2 万字档建议 Writer 写到分配目标的 95%–100%，3 万字档建议写到 90%–100%。Writer 根据证据展开各章论点，该建议用于首稿生成。

用已安装 SP2 依赖的 Python，从本分支根目录运行。可用 `--config` 指定现有 SP2 配置，两个千问配置另外指定本地 vLLM 模型及角色参数。用数据盘上的新目录作为 `--output`。下例准备 case17，加入 `--start` 启动完整任务。

```bash
python backend/scripts/evaluate_report_full.py \
  --model-profile qwen27 --length-band 10000 --ids 17 \
  --config /path/on/data-disk/SP2/config.yaml \
  --output /path/on/data-disk/run-case17 \
  --not-before 2026-12-01T00:00:00+00:00
```

Qwen3-30B-A3B 可通过 `--grammar-python` 或 `QWEN3_A3B_GRAMMAR_PYTHON` 指定安装了 xgrammar 的 Python，启用历史版本使用的结构化工具格式。运行时需要对应的 vLLM 服务。

两个千问的正文预算和留白配置位于 `backend/scripts/report-models/qwen27.yaml` 和 `qwen-a3b.yaml` 的 `length_bands`。
