from types import SimpleNamespace

import pytest
from langchain_core.messages import HumanMessage, SystemMessage

from tender_audit.cases import AuditCase
from tender_audit.observability import AuditTrace
from tender_audit.control import ResearchControl
from tender_audit.evidence import EvidenceLedger
from tender_audit.profile import AuditContextLimit, AuditProfile, RequestMiddleware


class Request:
    def __init__(self, messages, tools=(), system_message=None, state=None):
        self.messages, self.tools, self.system_message = (
            messages,
            list(tools),
            system_message,
        )
        self.state = state or {}

    def override(self, **changes):
        return Request(**{**vars(self), **changes})


def profile(tmp_path, context_window=128000):
    case = AuditCase(4, "doc", "bound", ("rule",), "完整原规则不得删", "词")
    return AuditProfile(
        case,
        EvidenceLedger("bound", tmp_path / "sources"),
        ResearchControl(),
        AuditTrace(tmp_path / "trace"),
        context_window=context_window,
    )


def test_native_extensions_are_explicit_and_defaults_do_not_change():
    from inspect import signature

    from deerflow.sp.extensions import SPExecutionExtensions
    from deerflow.sp.runtime import make_sp_agent
    from deerflow.subagents.executor import SubagentExecutor

    assert signature(make_sp_agent).parameters["extensions"].default is None
    assert signature(SubagentExecutor).parameters["extra_middlewares"].default is None
    assert SPExecutionExtensions().central_prompt is None


def test_reporter_receives_all_full_versions_without_search_or_summary(tmp_path):
    p = profile(tmp_path)
    body = '完整正文\n"引号" ' + "不许截断" * 1000
    p.ledger.add([{"id": "A", "content": body}], query="q")
    middleware = RequestMiddleware(p, "reporter", "report-action")
    request = Request([SystemMessage(content="role"), HumanMessage(content="原生委派")])
    projected = middleware.project(request)
    text = "\n".join(str(m.content) for m in projected.messages)
    assert body in text and "原生委派" in text
    assert [m.model_dump() for m in request.messages] == [
        SystemMessage(content="role").model_dump(),
        HumanMessage(content="原生委派").model_dump(),
    ]
    assert text.count(body) == 1


def test_context_limit_accounts_for_system_tools_and_output_reserve(tmp_path):
    p = profile(tmp_path, context_window=11000)
    request = Request(
        [HumanMessage(content="很长" * 10000)],
        system_message=SystemMessage(content="系统" * 1000),
    )
    with pytest.raises(AuditContextLimit):
        RequestMiddleware(p, "researcher", "a").project(request)


def test_budget_exhaustion_removes_only_rag_and_keeps_honest_final(tmp_path):
    p = profile(tmp_path)
    p.control.calls = p.control.hard_limit
    from langchain_core.tools import StructuredTool

    tools = [
        StructuredTool.from_function(
            lambda query: query, name=name, description="offline test"
        )
        for name in ("local_search_tool", "read_file")
    ]
    projected = RequestMiddleware(p, "researcher", "a").project(
        Request([HumanMessage(content="规则")], tools=tools)
    )
    assert [t.name for t in projected.tools] == ["read_file"]
    assert "预算" in str(projected.messages[-1].content)


def test_role_prompts_keep_native_envelope_and_rules_and_no_generic_coder(tmp_path):
    from dataclasses import replace

    from deerflow.sp.subagents import SPSubagentTask
    from deerflow.subagents.builtins.sp_specialists import RESEARCHER_CONFIG

    p = profile(tmp_path)
    task = SPSubagentTask(
        action_id="a", subagent_type="researcher", task="查规则", description="test"
    )
    p.prepare_task(task)
    cfg = p.configure_subagent(task, replace(RESEARCHER_CONFIG))
    assert (
        "artifact_content" in cfg.system_prompt
        and "completion_status" in cfg.system_prompt
    )
    assert "web_fetch" not in cfg.system_prompt
    assert "完整原规则不得删" in task.context_refs["tender_audit_requirements"]
    assert task.allowed_tools == ["local_search_tool"]
    assert RESEARCHER_CONFIG.system_prompt != cfg.system_prompt
    assert "coder" not in p.central_prompt.lower()


def test_local_policy_is_unbound_after_context_and_rejects_other_roles(tmp_path):
    from deerflow.sp.actions import ActionType, SPAction
    from deerflow.sp.actions.run_policy import active_run_policy

    p = profile(tmp_path)
    assert active_run_policy.get() is None
    with p.bind():
        action = SPAction.create(
            ActionType.DELEGATE, target_agent="coder", task="核验", reason="test"
        )
        assert active_run_policy.get().before_delegate(action, SimpleNamespace())
    assert active_run_policy.get() is None


def test_empty_retrieval_does_not_force_fabricated_evidence(tmp_path):
    from deerflow.sp.actions import ActionType, SPAction
    from deerflow.sp.actions.run_policy import active_run_policy

    p = profile(tmp_path)
    p.control.calls = 1
    with p.bind():
        action = SPAction.create(
            ActionType.DELEGATE,
            target_agent="reporter",
            task="交付不确定性",
            reason="检索为空",
        )
        assert (
            active_run_policy.get().before_delegate(action, SimpleNamespace()) is None
        )


@pytest.mark.parametrize(
    "status,run_id,previous_role,expected",
    [
        ("complete", "run", "reporter", True),
        ("partial", "run", "reporter", False),
        ("blocked", "run", "reporter", False),
        ("complete", "old-run", "reporter", False),
        ("complete", "run", "researcher", False),
    ],
)
def test_native_finalization_requires_current_accepted_report(
    tmp_path, status, run_id, previous_role, expected
):
    from deerflow.sp.agent_tools import (
        SPFinishAvailabilityMiddleware,
        build_sp_control_tools,
    )

    state = {
        "sp_loop_run_id": "run",
        "sp_task_contract": {"delivery_mode": "artifact"},
        "sp_last_handler_result": {
            "action_type": "DELEGATE",
            "target_agent": previous_role,
            "action_id": "action",
        },
        "sp_current_artifact_refs": {
            "report": {
                "type": "report",
                "artifact_id": "report-ref",
                "run_id": run_id,
                "metadata": {
                    "delegate_action_id": "action",
                    "completion_status": status,
                },
            }
        },
    }
    native = SPFinishAvailabilityMiddleware(
        enable_post_read_verification=False, monotonic_post_read_fallback=False
    )
    assert (
        native._completed_report_from_previous_delegate(state) is not None
    ) is expected
    if expected:
        p = profile(tmp_path)
        filtered = native._filter_request(
            Request(
                [HumanMessage(content="交付报告")],
                tools=build_sp_control_tools(),
                state=state,
            )
        )
        projected = RequestMiddleware(p, "central", "a").project(filtered)
        assert [t.name for t in projected.tools] == ["sp_finish"]


def test_central_tool_schema_narrows_roles_without_mutating_native_tools(tmp_path):
    from deerflow.sp.agent_tools import build_sp_control_tools

    original = build_sp_control_tools()
    delegate = next(t for t in original if t.name == "sp_delegate")
    before = delegate.args_schema.model_json_schema()
    request = Request([HumanMessage(content="按规则审核")], tools=original)
    projected = RequestMiddleware(profile(tmp_path), "central", "a").project(request)
    narrowed = next(t for t in projected.tools if t.name == "sp_delegate")
    assert narrowed.args_schema.model_json_schema()["properties"]["target_agent"][
        "enum"
    ] == ["researcher", "reporter"]
    assert delegate.args_schema.model_json_schema() == before
    assert "coder" in before["properties"]["target_agent"]["enum"]


def test_specialist_native_graph_step_limit_is_not_replaced_by_model_budget(tmp_path):
    from dataclasses import replace
    from deerflow.subagents.builtins.sp_specialists import RESEARCHER_CONFIG
    from deerflow.sp.subagents import SPSubagentTask

    p = profile(tmp_path)
    task = SPSubagentTask(
        action_id="a", subagent_type="researcher", task="搜证", description="test"
    )
    config = replace(RESEARCHER_CONFIG, max_turns=480)
    assert p.configure_subagent(task, config).max_turns == 480
    assert p.control.max_model_generations == 24


def test_recovered_research_reads_saved_sources_without_rag(tmp_path):
    p = profile(tmp_path)
    chunks = [{"id": str(i), "content": f"条款正文 {i}。"} for i in range(78)]
    p.ledger.add(chunks, query="synthetic")
    p.control.calls = 16
    request = Request(
        [HumanMessage(content="上轮返回 DSML 伪工具调用，重新核对")],
        tools=[SimpleNamespace(name="local_search_tool")],
    )
    projected = RequestMiddleware(p, "researcher", "recovery").project(request)
    assert not projected.tools
    text = projected.messages
    packet = next(m.content for m in text if m.name == "tender_recovered_evidence")
    assert all(row["content"] in packet for row in chunks)
    assert p.control.calls == 16


def test_inferred_delegate_is_rejected_and_nonnative_reporter_cannot_finish(tmp_path):
    from deerflow.sp.actions import ActionType, SPAction
    from deerflow.sp.actions.run_policy import active_run_policy

    p = profile(tmp_path)
    with p.bind():
        policy = active_run_policy.get()
        action = SPAction.create(
            ActionType.DELEGATE,
            target_agent="researcher",
            task="写报告",
            reason="test",
            metadata={"target_agent_inferred": True},
        )
        assert policy.before_delegate(action, SimpleNamespace())
        with pytest.raises(ValueError):
            policy.check_finish(
                {"metadata": {"target_agent": "researcher"}}, SimpleNamespace()
            )


def test_token_capped_research_gets_one_read_only_handoff(tmp_path):
    from deerflow.sp.subagents import SPSubagentTask

    p = profile(tmp_path)

    def task(name):
        return SPSubagentTask(
            action_id=name, subagent_type="researcher", task="研究", description="测试"
        )

    p.ledger.add([{"id": "A", "content": "完整原文"}], query="q")
    p.prepare_result(
        task("old"), SimpleNamespace(stop_reason="token_capped", artifact_metadata={})
    )
    recovery = task("recovery")
    p.prepare_task(recovery)
    assert recovery.allowed_tools == ["read_evidence"]
    assert "截断" in recovery.context_refs["tender_handoff_recovery"]
    more = task("new-gap")
    p.prepare_task(more)
    assert "local_search_tool" in more.allowed_tools


def test_research_contract_is_bound_before_native_acceptance(tmp_path):
    from deerflow.sp.actions import ActionType, SPAction
    from deerflow.sp.actions.run_policy import active_run_policy
    from tender_audit import prompts

    p = profile(tmp_path)
    action = SPAction.create(
        ActionType.DELEGATE,
        target_agent="researcher",
        task="按完整规则比较付款，交付全部命中和所有检索式",
        expected_output="检索式清单 + 全部付款相关证据",
        reason="审核付款",
        metadata={
            "skill_names": ["tender-audit"],
            "acceptance_criteria": ["重列全部命中"],
        },
    )
    with p.bind():
        assert (
            active_run_policy.get().before_delegate(action, SimpleNamespace()) is None
        )
    assert "所有检索式" not in action.task
    assert action.expected_output == prompts.RESEARCH_HANDOFF
    assert not action.metadata.get("acceptance_criteria")
    assert action.metadata["skill_names"] == ["tender-audit"]
    assert prompts.RESEARCH_HANDOFF in p.central_prompt
    assert prompts.RESEARCH_HANDOFF in prompts.RESEARCHER


def test_research_contract_preserves_followup_focus_and_reporter_contract(tmp_path):
    from deerflow.sp.actions import ActionType, SPAction
    from deerflow.sp.actions.run_policy import active_run_policy

    p = profile(tmp_path)
    p.control.calls = 1
    with p.bind():
        for role in ("researcher", "reporter"):
            action = SPAction.create(
                ActionType.DELEGATE,
                target_agent=role,
                task="补核例外条款的适用条件",
                input_refs=["artifact-previous"],
                expected_output="原生报告字段",
                reason="缺例外依据",
                metadata={"acceptance_criteria": ["指定报告名称"]},
            )
            assert (
                active_run_policy.get().before_delegate(action, SimpleNamespace())
                is None
            )
            assert "补核例外条款的适用条件" in action.task
            assert action.input_refs == ["artifact-previous"]
            if role == "reporter":
                assert action.expected_output == "原生报告字段"
                assert action.metadata["acceptance_criteria"] == ["指定报告名称"]
