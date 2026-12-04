"""Trusted opt-ins for isolated runs; no model output or HTML repair."""

import copy
import json
import re

import html5lib

GUIDANCE = """【本轮交付验收范围】完整规则、原文与代码事实仍须用于审核。
Reporter只依据已有阶段证据组织一次完整HTML，不承担新增取证、交叉审核、代码测试或业务验收；局限如实写入报告即可。
本轮交付只验收实际文件、独立HTML完整性及浏览器解析，不以证据等级、内部编号、统计、覆盖metadata或正常解释的额外检查退回重写。
保留给定版式与可读性要求作为写作指导。文件确有HTML格式错误时再修订；不得伪称已写出不存在的文件。
报告尚未有当前契约文件的成功写入回执时，创建文件仍是本次交付任务；避免重复取证不禁止必要的write_file或revise_html。
不能仅回复Acknowledged、已收到或不再操作，不能把报告交付替换成research_observation；文件未创建就如实说明未交付。
只有成功写入报告后，才执行不再新增工具和简短原生收尾的要求；本提示不自动验收、不代写文件、不修复JSON。
原生Central自主决定角色、阶段与是否交付，不强制下一步。"""


def html_format_errors(text):
    """Check a complete renderable document, without business/style assertions."""
    if not isinstance(text, str) or not re.match(r"\s*<!doctype\s+html\s*>", text, re.I) or not re.search(r"<html(?:\s|>)", text, re.I) or not re.search(r"</html>\s*$", text, re.I):
        return ["HTML文件必须完整，包含DOCTYPE、html起止标签，不能是片段或截断内容。"]
    try:
        parser = html5lib.HTMLParser(namespaceHTMLElements=False)
        tree = parser.parse(text)
        body = tree.find("body")
        if body is None or not "".join(body.itertext()).strip():
            return ["HTML报告正文为空。"]
        if any("eof" in code for _, code, _ in parser.errors):
            return ["HTML内容被截断或标签未完整结束。"]
    except (ValueError, TypeError):
        return ["HTML文件无法解析。"]
    return []


def disable_model_thinking(config):
    """Both toggle branches are disabled, including auxiliary-model callers."""
    for model in config.models:
        disabled = copy.deepcopy(model.when_thinking_disabled or {})
        extra = disabled.setdefault("extra_body", {})
        extra.setdefault("chat_template_kwargs", {})["enable_thinking"] = False
        if "enable_thinking" in (model.when_thinking_enabled or {}).get("extra_body", {}) or "enable_thinking" in extra:
            extra["enable_thinking"] = False
        # Keep AppConfig name-index references coherent before its next rebuild.
        model.when_thinking_enabled = copy.deepcopy(disabled)
        model.when_thinking_disabled = disabled


def empty_memory_result(task, trace):
    if task.subagent_type != "memory_recaller":
        return None
    from deerflow.sp.subagents import SPSubagentResult, SPSubagentStatus

    trace.event("collusion.memory_recall_skipped", action_id=task.action_id, reason="long_term_memory_disabled", model_calls=0)
    return SPSubagentResult(
        status=SPSubagentStatus.COMPLETED,
        result=json.dumps({"summary": "长期记忆已关闭，没有找到可召回记忆。", "items": []}, ensure_ascii=False),
        task_id=task.action_id,
        completion_status="complete",
        artifact_metadata={"completion_status": "complete", "long_term_memory_disabled": True},
    )
