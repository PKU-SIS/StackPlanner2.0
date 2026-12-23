# 围串标审核 · 第五批复测交接

上次同事复测首次交付 13/15。开启 `COLLUSION_TEXT_FOCUS=1` 后，M01、M02、M07 共 10 项均成功，余下两个交付故障出在项目 E 的 M11 和 M12。

## 本次更新与验证

| 反馈 | 处理与本地验证 |
|---|---|
| M11 输入超长、反复查字体来源 | 压缩超长编号预览，完整候选仍可回读。跨投标人同字节组直接附字体流类型、解码长度、描述符和 PDF 生成信息。20 份 PDF 的 52 组候选、80,382 条证据保持一致。本机 M11 从 114 次调用、6 轮复核降至 35 次、1 轮，耗时 55.50 → 12.31 分钟。首版 HTML 的范围合计误写，后续新增 PDF 合计字段，已用原件和工具验证 12 家、20 份、17,341 页，待复测报告引用。 |
| M12 证据编号不被接受 | 仅验 HTML 格式时跳过无用的编号目录，严格校验支持长编号并拒绝不存在的编号。1,699,349条证据的项目 E 已正常交付。 |
| 文本模式与查询参数 | 标准入口默认开启文本聚焦，记录实际引擎。平铺段落只用 `offset`、`limit`，仅 `findings` 的组内查询使用 `example_offset`。对冗余平铺参数增加兼容，越界返回有效范围。E 的 M01 仍有 4 次组内越界。 |
| 候选覆盖与重复思考 | M06 支持多来源选图，旧版失败的 8 组离线取图均成功。完整结果保留，模型按需复核。没有强制逐条读完或限制 Central 的思考次数。M01、M06 仍有未核线索。 |

本机使用 Qwen3.8-27B 关闭思考，1,809 项回归和 5 个子测试通过。A 的 M03、E 的 M01/M06/M12 沿用上一轮同配置测试，本轮只复测 E 的 M11。请单列 A3B-FP8 的结果，不直接比较耗时。

## 如何复测

1. 更新 `CollusionAudit` 分支，确认使用新代码和本地配置。可复用通过检查的原件与知识库快照，排查本次问题无需为表格增强重建库。确认同一投标书的连续分册后按顺序设置 `split_bids`，保留原始分册供 M10–M12 使用。独立投标文件不要合并。
2. 按[运行手册](https://github.com/PKU-SIS/StackPlanner2.0/blob/CollusionAudit/docs/COLLUSION_HANDOFF.md)准备环境，在环境文件中明确写入 `COLLUSION_TEXT_FOCUS=1`。将 `WORK_E` 设为项目 E 工作区绝对路径，从仓库根目录执行。每次使用新批次名。

```bash
set -e
audit=(backend/.venv/bin/python collusion_audit/run_audit.py)
"${audit[@]}" check --workspace "${WORK_E:?请先设置 WORK_E}"
"${audit[@]}" run --workspace "$WORK_E" --rules M11 M12 \
  --config .deer-flow/collusion-config.yaml --env-file .deer-flow/collusion-runtime.env \
  --batch-name "retest-$(date +%Y%m%d-%H%M%S)" --concurrency 2 --timeout 43200
```

3. 到 `runs/<批次名>/<规则>/attempt_001/` 检查 `metrics.json` 的 `status=completed`、`native_finish=true`、`report_valid=true` 和实际 HTML。M11 核对 `audit_m11` 回执中的 `metrics.shared_font_summary` 和 `metrics.font_scan_totals`，关注是否反复搜正文查 PDF 属性。M12 核对 Reporter 能否正常交付。
4. 再按上轮项目和规则分组复测其余 13 项。若有异常，请附代码版本、模型、规则、首个报错、调用次数及脱敏的请求和工具回执。不要发送密钥或完整敏感材料。
