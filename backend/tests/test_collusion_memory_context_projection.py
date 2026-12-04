"""Only local memory recall omits guidance for unrelated audit roles."""

import copy
from types import SimpleNamespace

import pytest
from test_collusion_audit import scoped_profile as scoped_profile


@pytest.mark.parametrize("enabled", [False, True])
def test_memory_keeps_query_rule_manifest_and_task_memory(scoped_profile, enabled):
    from app.experiments.collusion_audit.profile import CollusionProfile
    from deerflow.sp.subagents import SPSubagentTask

    p = CollusionProfile(scoped_profile.rule, scoped_profile.project, scoped_profile.outputs, scoped_profile.outputs / "memory-cache", scoped_profile.trace, quality_controls=True, rule_level_review=True, report_format="html")
    p.local_context_compat = enabled
    p.knowledge = SimpleNamespace(context=lambda **kwargs: {"connector_details": "Knowledge navigation for audit roles"})
    t = SPSubagentTask("a", "memory_recaller", "Recall this exact query:用户偏好", "test")
    t.context_refs.update(task_memory={"items": [{"content": "当前人工约束保持原生调度", "priority": "pinned"}]}, latest_user_input="当前原始用户要求")
    pinned = copy.deepcopy(t.context_refs["task_memory"])
    query = t.task
    p.prepare_task(t)
    assert t.task == query and t.context_refs["task_memory"] == pinned and t.context_refs["latest_user_input"] == "当前原始用户要求"
    c = t.context_refs["audit_task_context"]
    assert c["rule"] == p.rule and c["project_manifest"] == p.manifest
    for k in ["domain_guidance", "quality_guidance", "knowledge"]:
        assert (k in c) != enabled
    assert ("reader_report_goal" in t.context_refs) != enabled
    assert ("reader_source_facts" in t.context_refs) != enabled
    from app.experiments.collusion_audit.fact_context import CurrentCodeFactsMiddleware

    assert any(isinstance(m, CurrentCodeFactsMiddleware) for m in p.extensions().subagent_middlewares(t)) != enabled


@pytest.mark.parametrize("role", ["coder", "researcher", "reporter"])
def test_audit_roles_keep_full_guidance_and_knowledge(scoped_profile, role):
    from app.experiments.collusion_audit.profile import CollusionProfile
    from deerflow.sp.subagents import SPSubagentTask

    p = CollusionProfile(scoped_profile.rule, scoped_profile.project, scoped_profile.outputs, scoped_profile.outputs / "memory-audit-cache", scoped_profile.trace, quality_controls=True, rule_level_review=True, report_format="html")
    p.local_context_compat = True
    p.knowledge = SimpleNamespace(context=lambda **kwargs: {"connector_details": "Knowledge navigation for audit roles"})
    t = SPSubagentTask("a", role, "实际受托审核", "test")
    p.prepare_task(t)
    c = t.context_refs["audit_task_context"]
    for k in ["domain_guidance", "quality_guidance", "knowledge"]:
        assert k in c
    assert c["rule"] == p.rule and c["project_manifest"] == p.manifest
