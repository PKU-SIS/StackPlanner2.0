"""The same native handoff must work with and without server-side JSON mode."""

import json
from types import SimpleNamespace

import pytest
from deerflow.sp.subagents import SPSubagentTask
from deerflow.sp.subagents.dr2_adapter import normalize_dr2_subagent_result

from tender_audit import delivery, prompts
from test_delivery import fixture


def test_handoff_example_ends_with_native_list():
    sample = json.loads(prompts.RESEARCH_EXAMPLE)
    assert prompts.RESEARCH_EXAMPLE in prompts.RESEARCHER
    assert prompts.RESEARCH_EXAMPLE not in prompts.REPORTER
    assert isinstance(sample["artifact_content"], list)
    assert list(sample)[-1] == "artifact_content"
    assert all(isinstance(s, str) for s in sample["artifact_content"])
    assert sample["artifact_type"] == "research_observation"
    assert sample["artifact_metadata"]["evidence_gaps"] == []
    assert '"artifact_content":"' not in prompts.RESEARCHER


@pytest.mark.parametrize(
    ("bad", "issue"),
    [
        ('{"summary":"a","artifact_content":"[\n{"i":1}]"}', "quoted_structure"),
        ('{"summary":"a\nb","artifact_content":"body"}', "control_character"),
        ('{"summary":"原文"引号"","artifact_content":"body"}', "delimiter"),
        ('{"summary":"ok", "artifact_content":', "syntax"),
    ],
)
def test_contract_failures_keep_native_retry_without_leaking_bad_body(
    tmp_path, bad, issue
):
    p = fixture(tmp_path)
    p.trace.model_records.append({"agent": "researcher", "outputs": [{"content": bad}]})
    task = SPSubagentTask(
        action_id="r", subagent_type="researcher", task="搜证", description="test"
    )
    result = normalize_dr2_subagent_result(
        SimpleNamespace(status="completed", result=bad), task=task
    )
    p.prepare_result(task, result)
    assert result.completion_status == "partial" and result.retryable
    assert not p.research_ready
    gaps = result.artifact_metadata["evidence_gaps"]
    assert all(s.isascii() for s in gaps)
    assert issue in gaps[-1]
    p.prepare_task(task)
    hint = task.context_refs["tender_handoff_recovery"]
    assert issue in hint and bad not in hint
    assert task.allowed_tools == ["read_evidence"]
    assert (
        delivery.diagnose(
            {
                "sp_recovery_exhausted": {
                    "target_agent": "researcher",
                    "evidence_gaps": gaps,
                }
            },
            False,
            None,
            False,
        )
        == "RESEARCH_CONTRACT_INVALID"
    )


def test_diagnostic_attributes_cause_and_preserves_unknowns():
    assert (
        delivery.failure_stage("RESEARCH_CONTRACT_INVALID", "central") == "researcher"
    )
    assert delivery.failure_stage("REPORT_SCHEMA_INVALID", "central") == "reporter"
    assert delivery.failure_stage("RULE_TIMEOUT", "central") == "central"
    assert delivery.failure_stage(None, "central") is None


def test_layout_risk_keeps_original_sources(tmp_path):
    p = fixture(tmp_path)
    p.ledger.add(
        [
            {
                "id": "table-3",
                "content": "标的名称：甲\n<table>试验条件</table>",
                "positions": [[7, 1, 2, 3, 4], [8, 1, 2, 3, 4]],
            },
            {
                "id": "safe",
                "content": "标的名称：乙\n<table>其他</table>",
                "positions": [[2]],
            },
        ],
        query="条件",
    )
    assert p.ledger.table_boundaries() == {"table-3": "试验条件"}
    assert p.ledger.read_source("table-3")[0]["content"].startswith("标的名称：甲")


def test_real_id_is_shared_and_ambiguous_versions_stay_raw():
    from langchain_core.messages import ToolMessage
    from tender_audit.evidence import project_sources

    def result(body):
        return ToolMessage(
            name="local_search_tool",
            tool_call_id="q",
            content=json.dumps(
                {"dataset_id": "d", "chunks": [{"id": "cid-x", "content": body}]}
            ),
        )

    m = result("本文" * 2000)
    messages, stats = project_sources([m, m], dataset_id="d")
    assert stats["applied"]
    assert json.loads(messages[0].content)["chunks"] == ["cid-x"]
    assert (
        json.loads(messages[1].content)["audit_shared_sources"]["cid-x"]["id"]
        == "cid-x"
    )
    other = result("另一版本")
    messages, stats = project_sources([m, m, other], dataset_id="d")
    assert not stats["applied"] and messages == [m, m, other]


def test_basis_reminder_is_scoped_to_the_rule(tmp_path):
    from tender_audit.profile import RequestMiddleware
    from tender_audit.cases import AuditCase
    from test_profile import Request

    p = fixture(tmp_path)
    p.case = AuditCase(
        4,
        "文件",
        "bound",
        ("规则",),
        "【法规依据】\n《某地区专项管理规定》第三条\n《某地区专项管理规定》第四条",
        "",
    )
    for role in ("researcher", "reporter"):
        req = RequestMiddleware(p, role, "a").project(Request([]))
        notes = [m.content for m in req.messages if m.name == "audit_scope"]
        assert len(notes) == 1 and notes[0].count("某地区专项管理规定") == 1
    assert not any(
        m.name == "audit_scope"
        for m in RequestMiddleware(p, "central", "b").project(Request([])).messages
    )


def test_reporter_gets_one_nested_example_in_unconstrained_mode(tmp_path):
    from tender_audit.profile import RequestMiddleware
    from test_profile import Request

    p = fixture(tmp_path)
    req = RequestMiddleware(p, "reporter", "a").project(Request([]))
    sample = json.loads(req.messages[-1].content.splitlines()[-1])
    assert sample["artifact_type"] == "report_revision"
    assert sample["artifact_content"]["case_id"] == p.case.case_id
    assert "case_id" not in sample
    assert sample["artifact_metadata"]["filename"] == "audit-case-04.json"


def test_candidate_identifiers_only_from_visible_sources_on_relevant_tasks(tmp_path):
    from tender_audit.profile import RequestMiddleware
    from tender_audit.cases import AuditCase
    from test_profile import Request

    p = fixture(tmp_path)
    p.ledger.add(
        [
            {
                "id": "doc42",
                "content": "<table>控制模块 ABT-900A、BCA-360#，两只。ABT-900A</table>",
            }
        ],
        query="产品",
    )

    def get_notes():
        req = RequestMiddleware(p, "reporter", "b").project(Request([]))
        return [m.content for m in req.messages if m.name == "audit_identifiers"]

    assert not get_notes()
    p.case = AuditCase(
        4, "文档", "bound", ("指定品牌",), "不得以指定型号排斥供应商", ""
    )
    notes = get_notes()
    assert (
        len(notes) == 1 and notes[0].count("ABT-900A") == 1 and "BCA-360#" in notes[0]
    )
    assert "doc42" in notes[0]
    assert "ABT-900A" not in str(p.unresolved)


def test_report_brief_separates_generated_rule_data_from_user_constraints(tmp_path):
    from dataclasses import replace
    from deerflow.sp.actions.handlers.delegate import _unsupported_no_data_report_claims
    from tender_audit.profile import _AuditPolicy

    p = fixture(tmp_path)
    case = replace(p.case, rule_content="检查是否含无依据的主观量化指标。")
    p = type(p)(case, p.ledger, p.control, p.trace)
    brief = p.case.user_input()
    task = SPSubagentTask(
        action_id="q", subagent_type="reporter", task="报告", description="报告"
    )
    task.context_refs.update(latest_user_input=brief, original_query=brief)
    claim = "本项最高得分为三分"
    assert _unsupported_no_data_report_claims(claim, task=task)
    _AuditPolicy(p).configure_task(task, None)
    assert p.case.rule_content in task.context_refs["tender_audit_requirements"]
    assert not _unsupported_no_data_report_claims(claim, task=task)
    task.context_refs["latest_user_input"] = brief + "\n用户没有提供实际数据。"
    _AuditPolicy(p).configure_task(task, None)
    assert _unsupported_no_data_report_claims(claim, task=task)


def test_table_note_distinguishes_body_from_uncertain_heading(tmp_path):
    from tender_audit.profile import RequestMiddleware
    from test_profile import Request

    p = fixture(tmp_path)
    body = "设备名称：乙\n<table><tr><td>甲设备：高压调节</td></tr></table>"
    p.ledger.add([dict(id="cross", content=body, positions=[[4], [5]])], query="设备")
    for role in ("researcher", "reporter"):
        req = RequestMiddleware(p, role, "a").project(Request([]))
        note = next(
            m.content for m in req.messages if m.name == "audit_table_boundaries"
        )
        assert "甲设备" in note and "cross" in note and "乙" not in note
        assert any(body in m.content for m in req.messages)


def test_review_contract_wins_over_scope_example(tmp_path):
    from dataclasses import replace
    from tender_audit.profile import RequestMiddleware
    from test_profile import Request

    p = fixture(tmp_path)
    p.case = replace(p.case, rule_content="【法规依据】《区域采购办法》")
    p.unresolved = [{"description": "项目地点未核实"}]
    req = RequestMiddleware(p, "reporter", "a").project(Request([]))
    messages = req.messages
    assert "无需人工复核" not in "".join(m.content for m in messages)
    assert "项目地点未核实" in messages[-2].content
    sample = json.loads(messages[-1].content.splitlines()[-1])["artifact_content"]
    assert sample["needs_review"] is True
    assert "needs_review=true" in messages[-1].content
    assert "pass" in messages[-1].content


def test_reporter_delegation_keeps_focus_and_aliases_only_verbatim_rule(tmp_path):
    from dataclasses import replace
    from deerflow.sp.actions.handlers.delegate import _unsupported_no_data_report_claims
    from tender_audit.profile import _AuditPolicy

    p = fixture(tmp_path)
    clause = "评审表中不得出现没有依据的主观指标"
    p.case = replace(p.case, rule_content="须确认" + clause + "。")
    task = SPSubagentTask(
        action_id="a",
        subagent_type="reporter",
        description="交付",
        task="保留费用条款，" + clause + "。",
    )
    _AuditPolicy(p).configure_task(task, None)
    assert "保留费用条款" in task.task and clause not in task.task
    assert not _unsupported_no_data_report_claims("最高得分为10分", task=task)
    assert clause in p.case.task_context()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("若表格出现跨页截断，需人工复核原件中参数是否完整", "complete"),
        ("参数表可能跨页截断，但模型输出也截断，需人工核实", "partial"),
        ("工具响应截断，原文需要人工复核", "partial"),
        ("检索失败且表格出现跨页截断，无法核实", "partial"),
    ],
)
def test_layout_caveat_is_distinct_from_execution_failure(tmp_path, text, expected):
    from test_second_stage import typed

    p = fixture(tmp_path)
    result = typed(p, text)
    assert result.completion_status == expected
    if expected == "complete":
        assert p.unresolved[0]["description"] == text
