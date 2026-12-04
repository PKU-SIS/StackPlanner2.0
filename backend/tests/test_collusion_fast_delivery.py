"""Explicit run-local fast delivery retains native decisions and real HTML files."""

import json
from unittest.mock import Mock

import pytest
from test_collusion_audit import scoped_profile as scoped_profile


def test_html_format_only_accepts_internal_ids_without_business_checks():
    from app.experiments.collusion_audit.fast_delivery import html_format_errors

    text = '<!doctype html><html><head><meta charset="utf-8"></head><body><h1>M06 d001</h1><p>code_status=partial；证据不足。</p></body></html>'
    assert html_format_errors(text) == []
    assert html_format_errors(text.replace("</body></html>", ""))
    assert html_format_errors("<!doctype html><html><head><title>x</title></head><body></body></html>")


def test_empty_memory_result_never_invokes_adapter_and_other_roles_still_do():
    from deerflow.sp.runtime import _ProgressReportingExecutor
    from deerflow.sp.subagents import SPSubagentResult, SPSubagentStatus, SPSubagentTask

    adapter = Mock()
    result = SPSubagentResult(status=SPSubagentStatus.COMPLETED, result='{"summary":"没有找到长期记忆","items":[]}', completion_status="complete")
    fallback = SPSubagentResult(status=SPSubagentStatus.COMPLETED, result="other")
    adapter.execute.return_value = fallback

    def override(task):
        return result if task.subagent_type == "memory_recaller" else None

    events = []
    executor = _ProgressReportingExecutor(adapter, writer=events.append, result_override=override)
    task = SPSubagentTask("memory", "memory_recaller", "recall", "reason")
    assert executor.execute(task) is result
    adapter.execute.assert_not_called()
    assert events[0]["type"] == "task_started" and events[-1]["type"] == "task_completed"
    assert executor.execute(SPSubagentTask("coder", "coder", "calculate", "reason")) is fallback
    adapter.execute.assert_called_once()


def test_default_extensions_and_contract_unchanged():
    from deerflow.sp.extensions import SPExecutionExtensions
    from deerflow.sp.subagents.adapter import SPReportReferenceContract

    assert SPExecutionExtensions().subagent_result_override is None
    assert not SPReportReferenceContract().format_only
    with pytest.raises(ValueError):
        SPReportReferenceContract(format_only="true")


def test_profile_skip_memory_and_all_role_thinking_are_explicit(scoped_profile):
    from deerflow.sp.subagents import SPSubagentTask
    from deerflow.subagents.config import SubagentConfig

    p = scoped_profile
    assert p.extensions().subagent_result_override is None
    p.empty_memory_recall = True
    p.all_no_thinking = True
    for role in ["coder", "researcher", "reporter", "perception", "outline", "memory_recaller"]:
        t = SPSubagentTask(role, role, "review", "reason")
        t.context_refs["audit_report_contract"] = {"path": "/mnt/user-data/outputs/test.html"}
        assert p.configure_subagent(t, SubagentConfig(role, "description")).model_thinking_enabled is False
        got = p.extensions().subagent_result_override(t)
        if role == "memory_recaller":
            assert json.loads(got.result)["items"] == []
            assert got.token_usage_records == []
        else:
            assert got is None


def test_format_only_profile_skips_fact_checks_and_accepts_minimal_html(scoped_profile):
    from deerflow.sp.subagents import SPSubagentResult, SPSubagentStatus, SPSubagentTask

    p = scoped_profile
    p.html_format_only = True
    p.report_format = "html"
    p.quality_controls = True
    t = SPSubagentTask("current", "reporter", "write", "reason", run_id="run")
    t.context_refs["audit_task_context"] = {"domain_guidance": "完整规则"}
    t.context_refs["audit_report_contract"] = {}
    p.prepare_reader_report(t)
    assert t.report_reference_contract.format_only
    assert t.report_reference_contract.required_literals == ()
    path = t.context_refs["audit_report_contract"]["path"]
    p.output_path(path).write_text("<!doctype html><html><head></head><body><p>M01 d001 code_status=partial</p></body></html>")
    result = SPSubagentResult(status=SPSubagentStatus.COMPLETED, result="created", artifact_type="report", artifact_metadata={"created_paths": [path], "completion_status": "complete"})
    p.validate_report_facts = Mock(side_effect=AssertionError("fact gate must not run"))
    p.observe_result(t, result)
    assert result.artifact_metadata["reader_report_checks"]["passed"]
    assert result.artifact_metadata["reader_report_checks"]["scope"] == "html_format_only"
    p.validate_report_facts.assert_not_called()


def test_real_payload_all_thinking_disabled_even_if_caller_requests_it(tmp_path):
    from langchain_core.messages import HumanMessage

    from app.experiments.collusion_audit.fast_delivery import disable_model_thinking
    from deerflow.config.app_config import AppConfig
    from deerflow.models import create_chat_model

    config = AppConfig.model_validate(
        {
            "sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"},
            "models": [
                {
                    "name": "local",
                    "display_name": "local",
                    "use": "app.experiments.collusion_audit.local_vllm:NativeToolVllmChatModel",
                    "model": "qwen3.8-27b",
                    "base_url": "http://127.0.0.1:8075/v1",
                    "api_key": "EMPTY",
                    "supports_thinking": True,
                    "when_thinking_enabled": {"extra_body": {"chat_template_kwargs": {"enable_thinking": True}}},
                    "when_thinking_disabled": {"extra_body": {"chat_template_kwargs": {"enable_thinking": False}}},
                }
            ],
        }
    )
    disable_model_thinking(config)
    for enabled in [False, True]:
        model = create_chat_model(name="local", thinking_enabled=enabled, app_config=config, attach_tracing=False)
        payload = model._get_request_payload([HumanMessage("payload only")])
        assert payload["extra_body"]["chat_template_kwargs"]["enable_thinking"] is False


def test_native_report_gate_honors_trusted_format_only_contract():
    from deerflow.sp.actions.handlers.delegate import _apply_report_acceptance_checks
    from deerflow.sp.subagents import SPSubagentResult, SPSubagentStatus, SPSubagentTask
    from deerflow.sp.subagents.adapter import SPReportReferenceContract

    task = SPSubagentTask("current", "reporter", "write", "reason")
    task.report_reference_contract = SPReportReferenceContract(content_type="text/html", format_only=True)
    task.context_refs["report_requirements"] = {"required_literal_tokens": ["should not block"]}
    result = SPSubagentResult(status=SPSubagentStatus.COMPLETED, artifact_metadata={"created_paths": ["/mnt/user-data/outputs/M01-report-current.html"], "completion_status": "complete"})
    _apply_report_acceptance_checks(result, task=task, context=None, artifact_adapter=None)
    assert result.artifact_metadata["completion_status"] == "complete"
    assert result.artifact_metadata["quality_checks"]["acceptance_scope"] == "html_format_only"
    assert "threshold_consistency" not in result.artifact_metadata["quality_checks"]


def test_format_only_reporter_does_not_require_extra_stage_json(scoped_profile):
    from deerflow.sp.subagents import SPSubagentTask

    p = scoped_profile
    p.html_format_only = True
    p.report_format = "html"
    p.quality_controls = True
    p.rule_level_review = True
    task = SPSubagentTask("current", "reporter", "write HTML", "reason")
    p.prepare_task(task)
    assert task.tool_execution_contract.require_result_protocol is False
    other = SPSubagentTask("coder", "coder", "calculate", "reason")
    p.prepare_task(other)
    assert other.tool_execution_contract.require_result_protocol is True


@pytest.mark.parametrize("raw_text", ["{}", "", None])
def test_native_receipt_delivery_accepts_empty_json_without_repair(raw_text):
    from types import SimpleNamespace

    from deerflow.sp.subagents import SPSubagentTask
    from deerflow.sp.subagents.adapter import SPReportReferenceContract, SPToolExecutionContract
    from deerflow.sp.subagents.dr2_adapter import normalize_dr2_subagent_result

    task = SPSubagentTask("current", "reporter", "write HTML", "reason")
    task.tool_execution_contract = SPToolExecutionContract(execution_tools=("write_file",), artifact_write_tools=("write_file",), require_result_protocol=False)
    task.report_reference_contract = SPReportReferenceContract(content_type="text/html", format_only=True)
    path = "/mnt/user-data/outputs/M01-report-current.html"
    messages = [
        {"type": "ai", "tool_calls": [{"id": "write", "name": "write_file", "args": {"path": path, "content": "<!doctype html><html><body>原文</body></html>"}}]},
        {"type": "tool", "name": "write_file", "tool_call_id": "write", "content": json.dumps({"status": "ok", "created": path})},
    ]
    raw = SimpleNamespace(status="completed", result=raw_text, ai_messages=messages, task_id="current", error=None, stop_reason=None, token_usage_records=[])
    out = normalize_dr2_subagent_result(raw, task=task)
    assert out.artifact_metadata["completion_status"] == "complete"
    assert out.artifact_metadata["created_paths"] == [path]
    assert raw.result == raw_text  # Never synthesize or repair the model JSON.
    if raw_text in (None, ""):
        task.report_reference_contract = SPReportReferenceContract(content_type="text/html")
        strict = normalize_dr2_subagent_result(raw, task=task)
        assert strict.artifact_metadata["completion_status"] == "partial"


def test_no_report_does_not_become_complete_when_text_is_absent():
    from types import SimpleNamespace

    from deerflow.sp.subagents import SPSubagentTask
    from deerflow.sp.subagents.adapter import SPReportReferenceContract
    from deerflow.sp.subagents.dr2_adapter import normalize_dr2_subagent_result

    task = SPSubagentTask("current", "reporter", "write HTML", "reason")
    task.report_reference_contract = SPReportReferenceContract(content_type="text/html", format_only=True)
    out = normalize_dr2_subagent_result(SimpleNamespace(status="completed", result=None, ai_messages=[], task_id="current", error=None, stop_reason=None, token_usage_records=[]), task=task)
    assert out.artifact_metadata["completion_status"] != "complete"


@pytest.mark.parametrize("role", ["coder", "researcher", "perception", "reporter"])
def test_format_mode_role_allowlist_keeps_html_editing_reporter_only(scoped_profile, role):
    from deerflow.sp.subagents import SPSubagentTask

    p = scoped_profile
    p.html_format_only = True
    p.literal_report_edits = True
    p.report_format = "html"
    p.quality_controls = True
    p.extensions()
    task = SPSubagentTask("scope", role, "review", "reason")
    task.allowed_tools = ["read_file", "revise_html", "write_file"]
    task.metadata["tool_names"] = list(task.allowed_tools)
    p.prepare_task(task)
    assert ("revise_html" in task.allowed_tools) == (role == "reporter")
    assert task.metadata["tool_names"] == task.allowed_tools
    assert "read_file" in task.allowed_tools
    assert ("write_file" in task.allowed_tools) == (role in {"coder", "reporter"})
    assert "revise_html" not in task.tool_execution_contract.read_only_tools
    assert ("revise_html" in task.tool_execution_contract.artifact_write_tools) == (role == "reporter")


def test_role_scope_projection_does_not_hide_unknown_requested_tools(scoped_profile):
    from deerflow.sp.subagents import SPSubagentTask

    p = scoped_profile
    p.html_format_only = True
    task = SPSubagentTask("scope", "coder", "review", "reason")
    task.allowed_tools = ["unknown_tool"]
    task.metadata["tool_names"] = ["unknown_tool"]
    p.prepare_task(task)
    assert task.allowed_tools == ["unknown_tool"]
    assert task.metadata["tool_names"] == ["unknown_tool"]
