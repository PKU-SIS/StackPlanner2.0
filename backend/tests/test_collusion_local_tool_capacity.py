"""A large but in-context receipt must not cancel a declared next tool."""

from types import SimpleNamespace

from langchain_core.messages import ToolMessage
from test_collusion_audit import scoped_profile as scoped_profile


def test_local_scoped_coder_keeps_tools_for_large_code_receipt(scoped_profile):
    from app.experiments.collusion_audit.closing import BudgetClosingMiddleware
    from app.experiments.collusion_audit.profile import CollusionProfile
    from deerflow.sp.subagents import SPSubagentTask

    p = CollusionProfile(
        scoped_profile.rule, scoped_profile.project, scoped_profile.outputs, scoped_profile.outputs / "large-tool-cache", scoped_profile.trace, quality_controls=True, rule_level_review=True, report_format="html", resilient_delivery=True
    )
    p.local_context_compat = True
    p.knowledge = SimpleNamespace()
    t = SPSubagentTask("a", "coder", "执行现成计算后读取集合概览，只交付统计和入口", "test")
    guard = next(m for m in p.extensions().subagent_middlewares(t) if isinstance(m, BudgetClosingMiddleware))
    body = "完整原文与两端证据，不要删改。" * 15000
    messages = [ToolMessage(content=body, name="audit_m01", tool_call_id="tool1")]
    tools = [SimpleNamespace(name="audit_collection_overview")]
    request = SimpleNamespace(messages=messages, tools=tools, override=lambda **kw: SimpleNamespace(messages=kw.get("messages", messages), tools=kw.get("tools", tools)))
    response = guard.project(request)
    assert response.tools == tools
    assert response.messages[0].content == body
    assert guard.context_reserve_chars is None
