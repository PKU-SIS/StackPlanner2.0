import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import HumanMessage
from deerflow.sp.subagents import SPSubagentTask
from deerflow.sp.subagents.dr2_adapter import normalize_dr2_subagent_result
from deerflow.sp.actions.run_policy import scoped_delegate_stage
from tender_audit.profile import RequestMiddleware
from test_profile import Request
from test_delivery import fixture, handoff


def typed(p, item, body="引用abc，存在适用性疑问"):
    task = SPSubagentTask(
        action_id="a", subagent_type="researcher", task="搜证", description="研究"
    )
    raw = json.dumps(
        dict(
            summary="已核对",
            artifact_type="research_observation",
            artifact_content=body,
            artifact_metadata=dict(
                completion_status="complete",
                evidence_gaps=[],
                audit_unresolved_items=[item],
            ),
        )
    )
    result = normalize_dr2_subagent_result(
        SimpleNamespace(status="completed", result=raw), task=task
    )
    p.prepare_result(task, result)
    return result


@pytest.mark.parametrize(
    "text",
    [
        "原文未给出替代口径，影响兼容性，需补澄清文件",
        "缺《采购目录》具体品目，影响适用条件，需提供目录",
    ],
)
def test_typed_limits_do_not_depend_on_wording(tmp_path, text):
    p = fixture(tmp_path)
    assert typed(p, text).completion_status == "complete"
    assert p.unresolved[0]["description"] == text
    assert p.unresolved[0]["source_ids"] == ["abc"]
    assert handoff(fixture(tmp_path), gap=text).completion_status == "partial"


def test_typed_does_not_override_access_or_source(tmp_path):
    p = fixture(tmp_path)
    text = "原文未给出替代口径，影响兼容性，需补澄清文件"
    assert typed(p, text, "共享来源s0001").completion_status == "partial"
    assert typed(p, "检索工具失败，仍需获取合同正文").completion_status == "partial"
    p.control.record_search("合同", False)
    assert typed(p, text).completion_status == "partial"


def test_role_stage_bound_only_to_explicit_audit_research(tmp_path):
    p = fixture(tmp_path)
    assert scoped_delegate_stage("researcher", {}) is None
    with p.bind():
        assert scoped_delegate_stage("researcher", {}) == "research"
        assert (
            scoped_delegate_stage("researcher", {"target_agent_inferred": True}) is None
        )
        assert scoped_delegate_stage("coder", {}) is None
    assert scoped_delegate_stage("researcher", {}) is None


def test_fully_inlined_recovery_never_offers_ledger_tool(tmp_path):
    p = fixture(tmp_path)
    from tender_audit import tools

    tools.configure(p.trace, SimpleNamespace(ledger=p.ledger))
    req = Request([HumanMessage(content="恢复")], tools=[tools.read_evidence])
    mid = RequestMiddleware(p, "researcher", "a")
    assert not mid.project(req).tools


@pytest.mark.asyncio
async def test_read_only_omitted_ids_once_per_delegation(tmp_path):
    from tender_audit import tools

    p = fixture(tmp_path)
    p.ledger.add([{"id": "outside", "content": "段" * 97000}], query="test")
    tools.configure(p.trace, SimpleNamespace(ledger=p.ledger))
    req = Request([HumanMessage(content="恢复")], tools=[tools.read_evidence])
    mid = RequestMiddleware(p, "researcher", "a")
    assert mid.project(req).tools

    async def invoke(name):
        return json.loads(await tools.read_evidence.ainvoke({"chunk_id": name}))

    assert (await mid.awrap_tool_call("abc", invoke))["status"] == "already_inlined"
    assert (await mid.awrap_tool_call("outside", invoke))[0]["content"] == "段" * 97000
    assert (await mid.awrap_tool_call("outside", invoke))["status"] == "already_read"
    assert not mid.project(req).tools
    assert RequestMiddleware(p, "researcher", "b").project(req).tools
