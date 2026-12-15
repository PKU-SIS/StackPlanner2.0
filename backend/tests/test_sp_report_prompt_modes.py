"""Report prompt selection must use a verified binding, never chat turn count."""

from types import SimpleNamespace

import pytest
from langchain.agents.middleware.types import ModelRequest
from langchain_core.messages import HumanMessage, SystemMessage
from test_sp_report_turns import accepted, followup

from deerflow.sp.report.context import SPReportContextMiddleware, _contains_report_prompt, _replace_report_prompt
from deerflow.sp.report.ledger import ReportValidationError
from deerflow.sp.report.prompts import REPORT_CENTRAL_PROMPT
from deerflow.sp.report.turns.adapter import skill


def request(state):
    return ModelRequest(
        model=None,
        messages=state["messages"],
        state=state,
        runtime=SimpleNamespace(context={"thread_id": "t1"}),
        system_message=SystemMessage(content="GENERAL\n" + REPORT_CENTRAL_PROMPT + "\nTAIL"),
    )


def test_bound_followup_replaces_first_report_system_prompt(tmp_path):
    ctx, _ = accepted(tmp_path)
    followup(ctx)
    original = request(ctx.state)
    projected = SPReportContextMiddleware()._augment_request(original)
    assert REPORT_CENTRAL_PROMPT not in projected.system_message.text
    assert skill("report-dialogue-routing") in projected.system_message.text
    assert projected.system_message.text.startswith("GENERAL\n")
    assert projected.system_message.text.endswith("\nTAIL")
    assert REPORT_CENTRAL_PROMPT in original.system_message.text
    assert "report-dialogue-routing" not in original.system_message.text


def test_unbound_followup_keeps_initial_prompt_even_after_delivery(tmp_path):
    ctx, _ = accepted(tmp_path)
    ctx.state["messages"].append(HumanMessage(content="A new ordinary question", id="ordinary"))
    original = request(ctx.state)
    projected = SPReportContextMiddleware()._augment_request(original)
    assert projected.system_message == original.system_message


def test_bound_followup_replaces_text_blocks_without_mutating_other_blocks(tmp_path):
    ctx, _ = accepted(tmp_path)
    followup(ctx)
    original = request(ctx.state).override(
        system_message=SystemMessage(
            content=[
                {"type": "text", "text": "GENERAL\n" + REPORT_CENTRAL_PROMPT},
                {"type": "text", "text": "TAIL"},
            ]
        )
    )
    projected = SPReportContextMiddleware()._augment_request(original)
    assert REPORT_CENTRAL_PROMPT not in projected.system_message.text
    assert skill("report-dialogue-routing") in projected.system_message.text
    assert projected.system_message.content[1] == original.system_message.content[1]
    assert REPORT_CENTRAL_PROMPT in original.system_message.text


def test_binding_without_accepted_baseline_fails_closed_instead_of_using_first_report_prompt(tmp_path):
    from test_sp_report_p3 import _seed

    ctx, _ = _seed(tmp_path)
    followup(ctx)
    original = request(ctx.state)
    with pytest.raises(ReportValidationError, match="explicit report follow-up binding could not be verified"):
        SPReportContextMiddleware()._augment_request(original)


def test_followup_binding_from_runtime_projected_human_message_switches_prompt(tmp_path):
    """Gateway may append run metadata and normalize the bound HumanMessage ID."""
    from deerflow.sp.report.hooks import REPORT_CONTEXT_MESSAGE_NAME

    ctx, _ = accepted(tmp_path)
    followup(ctx)
    message = ctx.state["messages"][-1]
    message.additional_kwargs.update({"run_id": "run-2", "timestamp": "2026-12-10T00:00:00Z"})
    message.id = "t1-followup__user"
    original = request(ctx.state)
    projected = SPReportContextMiddleware()._augment_request(original)
    assert REPORT_CENTRAL_PROMPT not in projected.system_message.text
    assert "<report-followup-mode>" in projected.system_message.text
    assert REPORT_CONTEXT_MESSAGE_NAME not in original.system_message.text


def test_prompt_replacement_handles_nested_content_blocks():
    content = [{"type": "text", "text": ["prefix ", REPORT_CENTRAL_PROMPT]}, {"nested": {"value": REPORT_CENTRAL_PROMPT}}]
    replaced = _replace_report_prompt(content, REPORT_CENTRAL_PROMPT, "<report-followup-mode>")
    assert not _contains_report_prompt(replaced, REPORT_CENTRAL_PROMPT)
    assert _contains_report_prompt(replaced, "<report-followup-mode>")
