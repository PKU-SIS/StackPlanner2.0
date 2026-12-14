"""Regression tests for DCCv2 default closed-loop verification, subagent guards, and trace recording."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from deerflow.config.app_config import AppConfig
from deerflow.models.vllm_provider import VllmChatModel
from deerflow.sp.agent_tools import (
    SPFinishAvailabilityMiddleware,
    build_sp_control_tools,
)
from deerflow.sp.central import CENTRAL_AGENT_ACTION_PROMPT, build_central_action_prompt
from deerflow.sp.memory import TaskMemoryStack
from deerflow.sp.runtime import (
    DR2SPExecutorProvider,
    _apply_task_tool_policy,
    _ensure_coder_execution_tools,
    make_sp_agent,
)
from deerflow.sp.subagents.adapter import SPSubagentTask
from deerflow.sp.subagents.dr2_adapter import render_sp_subagent_prompt
from deerflow.subagents.config import SubagentConfig
from langchain_core.messages import AIMessage, HumanMessage

from dcc_harness.evaluation.benchmark_runner import (
    BenchmarkVllmChatModel,
    Settings,
    _clasp_emit_call_record,
    effective_app,
)
from scripts.infer_sp_benchmarks import parser as build_infer_parser

ROOT = Path(__file__).resolve().parents[1]


def test_local_token_budget_counts_rendered_request(monkeypatch):
    from deerflow.sp import source_prefetch

    class Tokenizer:
        def apply_chat_template(self, messages, **kwargs):
            assert kwargs["add_generation_prompt"] and kwargs["enable_thinking"] is False
            assert kwargs["tools"][0]["function"]["name"] == "read_file"
            return {"input_ids": [1] * 1000}

    monkeypatch.setattr(source_prefetch, "_cached_tokenizer", lambda _: Tokenizer())
    monkeypatch.setenv("SP_VLLM_TOKENIZER", "local-tokenizer")
    model = BenchmarkVllmChatModel(model="test", api_key="EMPTY", base_url="http://localhost/v1", max_tokens=8192)
    tools = [{"type": "function", "function": {"name": "read_file", "parameters": {"type": "object"}}}]

    def request(window):
        monkeypatch.setenv("SP_VLLM_CONTEXT_WINDOW", str(window))
        body = model._get_request_payload(
            [HumanMessage(content="R" * 90000)], tools=tools, extra_body={"chat_template_kwargs": {"enable_thinking": False}}
        )
        return body.get("max_completion_tokens") or body.get("max_tokens")

    assert request(32768) == 8192
    assert request(1500) == 244
    with pytest.raises(ValueError, match="context"):
        request(1256)

    # A rough estimate can exceed the entire window for a valid prompt.
    monkeypatch.delenv("SP_VLLM_TOKENIZER")
    assert request(1500) == 8192


class _DummyRequest:
    def __init__(self, tools, messages, state):
        self.tools = tools
        self.messages = messages
        self.state = state

    def override(self, *, tools=None, messages=None):
        return _DummyRequest(
            self.tools if tools is None else tools,
            self.messages if messages is None else messages,
            self.state,
        )


def test_closed_loop_defaults_and_cli_opt_out():
    mw = SPFinishAvailabilityMiddleware()
    assert mw._enable_post_read_verification is True
    assert mw._monotonic_post_read_fallback is True
    assert mw._max_post_read_verifications == 2

    cli = build_infer_parser()
    default_args = cli.parse_args(["--config", str(ROOT / "configs/stackplanner_benchmarks.yaml"), "--benchmark", "dcc_inline"])
    assert default_args.enable_post_read_verification is True
    assert default_args.monotonic_post_read_fallback is True
    assert default_args.skip_empty_memory_preflight is True
    assert default_args.dedup_duplicate_query is True

    open_args = cli.parse_args(
        [
            "--config",
            str(ROOT / "configs/stackplanner_benchmarks.yaml"),
            "--benchmark",
            "dcc_inline",
            "--no-enable-post-read-verification",
            "--no-monotonic-post-read-fallback",
            "--no-skip-empty-memory-preflight",
            "--no-dedup-duplicate-query",
        ]
    )
    assert open_args.enable_post_read_verification is False
    assert open_args.monotonic_post_read_fallback is False
    assert open_args.skip_empty_memory_preflight is False
    assert open_args.dedup_duplicate_query is False


def test_default_closed_loop_inline_and_artifact_verification_and_monotonic_fallback():
    tools = [t for t in build_sp_control_tools() if t.name != "sp_ask_human"]
    stack = TaskMemoryStack()
    stack.append_delegate("Read rules", run_id="r1", stage="research", metadata={"target_agent": "researcher"})
    stack.append_observe("Initial audit done", actor="researcher", run_id="r1", stage="research", metadata={"completion_status": "complete"})

    inline_state = {
        "sp_loop_run_id": "r1",
        "sp_non_interactive": True,
        "sp_task_memory": stack.to_dict(),
        "sp_task_contract": {
            "delivery_mode": "inline",
            "output_parse_mode": "json",
            "output_schema": {"type": "array", "items": {"type": "string"}},
            "source_requirements": {"audit_agent": "researcher", "files": []},
        },
        "messages": [HumanMessage(content="Audit scenario")],
    }
    req = _DummyRequest(tools, inline_state["messages"], inline_state)

    # Open-loop explicit opt-out strips all control tools immediately
    res_open = SPFinishAvailabilityMiddleware(enable_post_read_verification=False)._filter_request(req)
    assert [t.name for t in res_open.tools] == []

    # Default closed-loop keeps sp_delegate bound (up to 2 verifications) and omits sp_think
    mw = SPFinishAvailabilityMiddleware()
    res_closed = mw._filter_request(req)
    assert {t.name for t in res_closed.tools} == {"sp_delegate"}
    assert "target_agent=\"coder\"" in res_closed.messages[-1].content

    # Simulate auxiliary coder returning partial: monotonic fallback preserves completed audit and still repairs format
    stack.append_delegate("Verify via Python", run_id="r1", stage="verification", metadata={"target_agent": "coder"})
    stack.append_observe(
        "Script ran; minor note",
        actor="coder",
        run_id="r1",
        stage="verification",
        metadata={"target_agent": "coder", "completion_status": "partial", "evidence_gaps": ["minor warning"]},
    )
    inline_state["sp_task_memory"] = stack.to_dict()
    inline_state["messages"] = [HumanMessage(content="Audit scenario"), AIMessage(content='Reasoning first:\n["us-gaap:Assets"]')]
    fmt_update = mw.after_model(inline_state, SimpleNamespace())
    assert fmt_update is not None
    assert fmt_update.get("jump_to") == "model"

    inline_state["messages"] = [HumanMessage(content="Audit scenario"), AIMessage(content='["us-gaap:Assets"]')]
    assert mw.after_model(inline_state, SimpleNamespace()) is None

    # Second post-read delegation exhausts the 2-verification cap and locks to final answer
    stack.append_delegate("Final check", run_id="r1", stage="verification", metadata={"target_agent": "coder"})
    stack.append_observe("Verified", actor="coder", run_id="r1", stage="verification", metadata={"completion_status": "complete"})
    inline_state["sp_task_memory"] = stack.to_dict()
    res_capped = mw._filter_request(_DummyRequest(tools, inline_state["messages"], inline_state))
    assert [t.name for t in res_capped.tools] == []

    # Consecutive THINK -> THINK spin guard
    think_state = {"sp_loop_run_id": "r2", "sp_non_interactive": True, "sp_last_handler_result": {"action_type": "THINK"}, "messages": [HumanMessage(content="Plan")]}
    res_after_think = mw._filter_request(_DummyRequest(tools, think_state["messages"], think_state))
    assert "sp_think" not in {t.name for t in res_after_think.tools}


def test_subagent_tool_compat_dedup_and_single_turn_constraints(monkeypatch, tmp_path):
    # 1. VllmChatModel bash description auto-backfill
    model = VllmChatModel(model="qwen-test", openai_api_key="EMPTY", openai_api_base="http://127.0.0.1:8000/v1")
    fake_resp = {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "created": 1,
        "model": "qwen-test",
        "choices": [
            {
                "index": 0,
                "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "bash", "arguments": '{"command": "python3 check.py"}'},
                        }
                    ],
                },
            }
        ],
    }
    chat_res = model._create_chat_result(fake_resp)
    assert chat_res.generations[0].message.tool_calls[0]["args"]["description"] == "Run the delegated shell command"

    # 2. sp-coder read-only tool deadlock prevention (while preserving verification_only)
    coder_cfg = SubagentConfig(name="sp-coder", description="coder", tools=None, disallowed_tools=["present_files"])
    avail = [SimpleNamespace(name="read_file"), SimpleNamespace(name="grep"), SimpleNamespace(name="bash"), SimpleNamespace(name="write_file")]
    task_data = SPSubagentTask(
        action_id="c1",
        subagent_type="coder",
        description="Verify math",
        task="Run python check",
        metadata={"task_kind": "data_processing", "tool_names": ["read_file", "grep"]},
    )
    repaired_cfg = _ensure_coder_execution_tools(
        _apply_task_tool_policy(coder_cfg, task_data, available_tools=avail),
        task_data,
        available_tools=avail,
    )
    assert "bash" in repaired_cfg.tools and "write_file" in repaired_cfg.tools

    task_verif_only = SPSubagentTask(
        action_id="c2",
        subagent_type="coder",
        description="Verify patch",
        task="Run tests only",
        metadata={"verification_only": True, "tool_names": ["read_file"]},
    )
    verif_cfg = _ensure_coder_execution_tools(
        _apply_task_tool_policy(coder_cfg, task_verif_only, available_tools=avail),
        task_verif_only,
        available_tools=avail,
    )
    assert "bash" in verif_cfg.tools and "write_file" not in verif_cfg.tools

    # 3. Default duplicate long query deduplication in DR2SPExecutorProvider + render_sp_subagent_prompt
    long_q = "NBA trade scenario: " + ("Player A earns $25,000,000. " * 30)
    sub_task = SPSubagentTask(
        action_id="r1",
        subagent_type="researcher",
        description="Audit",
        task="Check CBA",
        context_refs={"original_query": long_q, "latest_user_input": long_q},
        metadata={"_sp_dedup_duplicate_query": True},
    )
    rendered_default = render_sp_subagent_prompt(sub_task)
    assert "identical to context_refs.latest_user_input" in rendered_default
    assert sub_task.context_refs["original_query"] == long_q

    sub_task_no_dedup = SPSubagentTask(
        action_id="r2",
        subagent_type="researcher",
        description="Audit",
        task="Check CBA",
        context_refs={"original_query": long_q, "latest_user_input": long_q},
        metadata={"_sp_dedup_duplicate_query": False},
    )
    assert "identical to context_refs.latest_user_input" not in render_sp_subagent_prompt(sub_task_no_dedup)

    # 4. Benchmark YAML budgets + per-role single-turn max_tokens & repetition_penalty
    app = AppConfig.from_file(str(ROOT / "configs/stackplanner_benchmarks.yaml"))
    assert app.sandbox.read_file_output_max_chars == 262144
    assert app.subagents.max_turns == 480
    assert app.subagents.token_budget.max_tokens == 8_000_000
    assert app.subagents.get_max_tokens_per_step_for("sp-researcher") == 4096
    assert app.subagents.get_max_tokens_per_step_for("sp-coder") == 4096
    assert app.subagents.get_max_tokens_per_step_for("sp-reporter") == 8192
    assert app.subagents.get_repetition_penalty_for("sp-researcher") == 1.05
    assert app.subagents.get_repetition_penalty_for("sp-reporter") == 1.0

    # Verify DR2SPExecutorProvider forwards role max_tokens_per_step and repetition_penalty
    captured = {}

    class _FakeExec:
        def __init__(self, **kw):
            captured.update(kw)

        def execute(self, prompt):
            return SimpleNamespace(status="completed", result="ok", error=None, stop_reason=None, task_id="t1", token_usage_records=[])

    monkeypatch.setattr("deerflow.subagents.SubagentExecutor", _FakeExec)
    provider = DR2SPExecutorProvider(app_config=app, parent_model="benchmark-model", runnable_config={})
    provider._tools = []
    exec_inst = provider({}, SimpleNamespace(context={"thread_id": "t1", "run_id": "r1"}, stream_writer=None))
    exec_inst.execute(SPSubagentTask(action_id="a1", subagent_type="researcher", task="Read rules", description="Audit"))
    assert captured["max_tokens_per_step"] == 4096
    assert captured["repetition_penalty"] == 1.05

    exec_inst.execute(SPSubagentTask(action_id="a2", subagent_type="reporter", task="Write JSON", description="Deliver"))
    assert captured["max_tokens_per_step"] == 8192
    assert captured["repetition_penalty"] == 1.0

    # 5. Context-headroom clamping keeps max_tokens bounded on 98KB rule prompts
    s = Settings(
        config=str(ROOT / "configs/stackplanner_benchmarks.yaml"),
        base_url="http://127.0.0.1:8015/v1",
        model="Qwen3.5-4B",
        thinking="disabled",
        dataset_plugins=("dcc_harness.preprocessing.native:make_inline_plugin",),
    )
    eff = effective_app(s, "dcc_inline")
    assert eff.models[0].model_dump()["extra_body"]["chat_template_kwargs"] == {"enable_thinking": False}
    transport_model = BenchmarkVllmChatModel(model="Qwen3.5-4B", api_key="EMPTY", base_url="http://127.0.0.1:8015/v1", max_tokens=4096)
    payload_98k = transport_model._get_request_payload([HumanMessage(content="R" * 98_000)])
    assert (payload_98k.get("max_tokens") or payload_98k.get("max_completion_tokens")) == 4096
    monkeypatch.setenv("SP_VLLM_CONTEXT_WINDOW", "32768")
    payload_tight = transport_model._get_request_payload([HumanMessage(content="R" * 90_000)])
    clamped_val = payload_tight.get("max_tokens") or payload_tight.get("max_completion_tokens")
    assert isinstance(clamped_val, int) and 512 <= clamped_val < 4096
    monkeypatch.delenv("SP_VLLM_CONTEXT_WINDOW", raising=False)

    # 6. Build central prompt preflight toggle & make_sp_agent auto-skip on memory-disabled non-interactive runs
    assert build_central_action_prompt(skip_empty_memory_preflight=False) == CENTRAL_AGENT_ACTION_PROMPT
    assert "first CentralAgent decision must be exactly one `sp_recall_memory` preflight" not in build_central_action_prompt(skip_empty_memory_preflight=True)
    lead_captured = {}
    monkeypatch.setenv("DEER_FLOW_HOME", str(tmp_path / "df_home"))
    monkeypatch.setattr("deerflow.agents.lead_agent.agent._make_lead_agent", lambda cfg, **kw: lead_captured.update(kw) or SimpleNamespace())
    graph = make_sp_agent({"configurable": {"non_interactive": True}}, app_config=app)
    assert graph.metadata["sp_enable_post_read_verification"] is True
    assert graph.metadata["sp_skip_empty_memory_preflight"] is True
    assert "sp_recall_memory" not in {t.name for t in lead_captured["extra_tools"]}


def test_lossless_interface_call_recorder(monkeypatch, tmp_path):
    import dcc_harness.evaluation.benchmark_runner as br

    log_file = tmp_path / "interface_calls.jsonl"
    monkeypatch.setenv("SP_RECORD_INTERFACE_CALLS", "1")
    br._CLASP_ACTIVE_ROLLOUT = {
        "task_id": "nba-001",
        "benchmark": "dcc_inline",
        "thread_id": "th-1",
        "run_id": "run-1",
        "log_path": log_file,
    }
    br._CLASP_CALL_SEQ = 0
    br._CLASP_SESSION_SEQ.clear()
    try:
        dummy_model = SimpleNamespace(model_name="deepseek-chat")
        wire_req = {
            "model": "deepseek-chat",
            "messages": [{"role": "system", "content": "You are the StackPlanner 2.0 CentralAgent."}],
            "tools": [{"type": "function", "function": {"name": "sp_delegate"}}],
        }
        msg = AIMessage(content="", tool_calls=[{"id": "call_0", "name": "sp_delegate", "args": {"target_agent": "researcher", "task": "Read"}}])
        _clasp_emit_call_record(dummy_model, wire_req, msg, "tool_calls")
    finally:
        br._CLASP_ACTIVE_ROLLOUT = None

    rows = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    assert rows[0]["role"] == "central"
    assert rows[0]["session_id"] == "run-1::central"
    assert rows[0]["response"]["tool_calls"][0]["function"]["name"] == "sp_delegate"
