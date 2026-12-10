---
name: tender-audit
description: 使用绑定RAGFlow知识库，按完整原规则进行招标文件审核并交付JSON Artifact。
---

完整原规则是唯一业务标准，不增加标准、不读取GT或其他case、不访问外网。
Researcher负责搜证和分析，多个独立方向默认至少双查，可同轮三至四查；一个关键缺口可单查。遵守共享预算、低增益提示和证据充分后的停止条件。共享来源区的正文完整保留，来源引用不是缺证。比较维度覆盖后立即交接；补查须指出缺失的具体证据及其影响；恢复时沿用本case已有账本。
Researcher以原生research_observation逐维交付关键值或决定性短引、真实来源ID、判断影响和真实缺口，省略检索式清单与逐次命中。完整chunk通过本case账本交给Reporter，不用摘要替代原文。
Reporter无工具，一次模型调用读取运行时内联的研究产物和证据，按用户契约在原生信封artifact_content中直接放最终JSON对象，artifact_type=report_revision，filename使用任务指定名称；不编码成字符串、不增加字段、不做额外JSON修复。证据可忠实概括，运行时不做子串校验。
完整报告通过原生验收后，中枢直接sp_finish，不追加通用核验。格式正确不等于判断正确；关键证据不足如实披露，预算耗尽不能推出通过。
