"""Offline unit tests verifying Mod-1, Mod-2, and Mod-3 on StackPlanner 2.0 without any LLM call."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

REPO = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/data/pkuiti/qiuzh/harness-sft/repo/StackPlanner2.0")
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "backend/packages/harness"))

from langchain_core.messages import AIMessage, HumanMessage

from dcc_harness.evaluation.benchmark_runner import Settings, effective_app
from deerflow.sp.agent_tools import SPFinishAvailabilityMiddleware, build_sp_control_tools
from deerflow.sp.central import CENTRAL_AGENT_ACTION_PROMPT, build_central_action_prompt
from deerflow.sp.memory import StackMemoryEntry, TaskMemoryStack
from deerflow.sp.subagents.adapter import SPSubagentTask
from deerflow.sp.subagents.dr2_adapter import render_sp_subagent_prompt


class DummyRequest:
    def __init__(self, tools, messages, state):
        self.tools = tools
        self.messages = messages
        self.state = state

    def override(self, *, tools=None, messages=None):
        return DummyRequest(
            self.tools if tools is None else tools,
            self.messages if messages is None else messages,
            self.state,
        )


def test_mod2_skip_empty_memory_preflight():
    default_p = build_central_action_prompt(skip_empty_memory_preflight=False)
    assert default_p == CENTRAL_AGENT_ACTION_PROMPT
    assert "first CentralAgent decision must be exactly one `sp_recall_memory` preflight" in default_p

    clean_p = build_central_action_prompt(skip_empty_memory_preflight=True)
    assert "first CentralAgent decision must be exactly one `sp_recall_memory` preflight" not in clean_p
    assert "You are the StackPlanner 2.0 CentralAgent." in clean_p
    print("[PASS] Mod-2: build_central_action_prompt toggles preflight rule cleanly.")


def test_mod3_dedup_duplicate_query_and_role_models():
    long_q = "Scenario details: " + ("Player salary $20,000,000. " * 40)
    assert len(long_q) > 500
    task_native = SPSubagentTask(
        action_id="act-1",
        subagent_type="researcher",
        description="Audit scenario",
        task="Check rules",
        context_refs={"original_query": long_q, "latest_user_input": long_q},
        metadata={},
    )
    rendered_native = render_sp_subagent_prompt(task_native)
    assert rendered_native.count("Player salary $20,000,000.") == 80

    task_dedup = SPSubagentTask(
        action_id="act-2",
        subagent_type="researcher",
        description="Audit scenario",
        task="Check rules",
        context_refs={"original_query": long_q, "latest_user_input": long_q},
        metadata={"_sp_dedup_duplicate_query": True},
    )
    rendered_dedup = render_sp_subagent_prompt(task_dedup)
    assert rendered_dedup.count("Player salary $20,000,000.") == 40
    assert "identical to context_refs.latest_user_input" in rendered_dedup
    # Original task.context_refs remains intact in memory
    assert task_dedup.context_refs["original_query"] == long_q

    # Role model overrides in effective_app
    s = Settings(
        config=str(REPO / "configs/stackplanner_benchmarks.yaml"),
        base_url="http://127.0.0.1:8000/v1",
        model="Qwen3-32B",
        researcher_model="qwen-4b-researcher-lora",
        coder_model="qwen-4b-coder-lora",
        coder_base_url="http://127.0.0.1:8001/v1",
        enable_post_read_verification=True,
        skip_empty_memory_preflight=True,
        dedup_duplicate_query=True,
    )
    app = effective_app(s, "clause")
    model_map = {m.name: (m.model, m.base_url) for m in app.models}
    assert model_map["benchmark-model"] == ("Qwen3-32B", "http://127.0.0.1:8000/v1")
    assert model_map["researcher-benchmark-model"] == ("qwen-4b-researcher-lora", "http://127.0.0.1:8000/v1")
    assert model_map["coder-benchmark-model"] == ("qwen-4b-coder-lora", "http://127.0.0.1:8001/v1")
    assert app.subagents.agents["sp-researcher"].model == "researcher-benchmark-model"
    assert app.subagents.agents["sp-coder"].model == "coder-benchmark-model"
    print("[PASS] Mod-3: query deduplication and multi-LoRA role model routing verified.")


def test_mod1_post_read_verification_inline_and_artifact():
    tools = [t for t in build_sp_control_tools() if t.name != "sp_ask_human"]
    stack = TaskMemoryStack()
    stack.append(StackMemoryEntry(run_id="r1", actor="central", action="delegate", content="delegate researcher", metadata={"target_agent": "researcher"}))
    stack.append(StackMemoryEntry(run_id="r1", actor="researcher", action="observe", content="done", metadata={"completion_status": "complete", "target_agent": "researcher"}))

    inline_state = {
        "messages": [HumanMessage(content="Audit this NBA trade")],
        "sp_loop_run_id": "r1",
        "sp_non_interactive": True,
        "sp_task_memory": stack.to_dict(),
        "sp_task_contract": {
            "delivery_mode": "inline",
            "source_requirements": {"audit_agent": "researcher", "files": []},
        },
    }

    mw_open = SPFinishAvailabilityMiddleware(enable_post_read_verification=False)
    res_open = mw_open.wrap_model_call(DummyRequest(tools, inline_state["messages"], inline_state), lambda req: req)
    assert [t.name for t in res_open.tools] == [], f"Expected 0 tools in native open-loop, got {[t.name for t in res_open.tools]}"

    mw_closed = SPFinishAvailabilityMiddleware(enable_post_read_verification=True, max_post_read_verifications=1)
    res_closed = mw_closed.wrap_model_call(DummyRequest(tools, inline_state["messages"], inline_state), lambda req: req)
    assert {t.name for t in res_closed.tools} == {"sp_delegate"}

    # Artifact mode (e.g., CLAUSE): native locks to {sp_finish}, closed-loop unlocks {sp_finish, sp_delegate}
    artifact_state = {
        "messages": [HumanMessage(content="Review contract")],
        "sp_loop_run_id": "r1",
        "sp_non_interactive": True,
        "sp_task_memory": stack.to_dict(),
        "sp_last_handler_result": {"action_type": "DELEGATE", "target_agent": "researcher", "action_id": "act-1"},
        "sp_current_artifact_refs": {
            "art-1": {
                "artifact_id": "art-1",
                "virtual_path": "/mnt/user-data/outputs/findings.json",
                "type": "generated_file",
                "run_id": "r1",
                "created_by": "researcher",
                "is_current": True,
                "metadata": {"completion_status": "complete", "delegate_action_id": "act-1"},
            }
        },
        "sp_task_contract": {"delivery_mode": "artifact"},
    }
    art_open = mw_open.wrap_model_call(DummyRequest(tools, artifact_state["messages"], artifact_state), lambda req: req)
    assert [t.name for t in art_open.tools] == ["sp_finish"]
    art_closed = mw_closed.wrap_model_call(DummyRequest(tools, artifact_state["messages"], artifact_state), lambda req: req)
    assert {t.name for t in art_closed.tools} == {"sp_finish", "sp_delegate"}

    # After 1 verification delegation, tools must strip cleanly so termination is guaranteed
    stack.append(StackMemoryEntry(run_id="r1", actor="central", action="delegate", content="verify math", metadata={"target_agent": "coder"}))
    stack.append(StackMemoryEntry(run_id="r1", actor="coder", action="observe", content="math checked", metadata={"completion_status": "complete", "target_agent": "coder"}))
    inline_state["sp_task_memory"] = stack.to_dict()
    artifact_state["sp_task_memory"] = stack.to_dict()
    res_after_cap = mw_closed.wrap_model_call(DummyRequest(tools, inline_state["messages"], inline_state), lambda req: req)
    assert [t.name for t in res_after_cap.tools] == []
    art_after_cap = mw_closed.wrap_model_call(DummyRequest(tools, artifact_state["messages"], artifact_state), lambda req: req)
    assert [t.name for t in art_after_cap.tools] == ["sp_finish"]
    print("[PASS] Mod-1: post-read verification gate unlocks bounded delegation (inline & artifact) and terminates cleanly.")

    # Mod-1b: Monotonic fallback when auxiliary post-read coder verification returns partial or does not overwrite artifact
    stack_partial = TaskMemoryStack()
    stack_partial.append(StackMemoryEntry(run_id="r2", actor="central", action="delegate", content="delegate researcher", metadata={"target_agent": "researcher"}))
    stack_partial.append(StackMemoryEntry(run_id="r2", actor="researcher", action="observe", content="done", metadata={"completion_status": "complete", "target_agent": "researcher"}))
    stack_partial.append(StackMemoryEntry(run_id="r2", actor="central", action="delegate", content="verify via coder", metadata={"target_agent": "coder"}))
    stack_partial.append(StackMemoryEntry(run_id="r2", actor="coder", action="observe", content="assertion caught mismatch", metadata={"completion_status": "partial", "target_agent": "coder", "evidence_gaps": ["Coder reported observable behavioral check failures"]}))

    nba_schema = {"type": "string", "pattern": r"^Answer: (False\.|True\. Illegal Operation: .+)$"}
    inline_mono_state = {
        "messages": [HumanMessage(content="Audit NBA"), AIMessage(id="ai-final", content="Answer: True. Illegal Operation: B. Problematic Team: A.")],
        "sp_loop_run_id": "r2",
        "sp_non_interactive": True,
        "sp_task_memory": stack_partial.to_dict(),
        "sp_task_contract": {
            "delivery_mode": "inline",
            "output_parse_mode": "text",
            "output_schema": nba_schema,
            "source_requirements": {"audit_agent": "researcher", "files": []},
        },
    }
    mw_mono = SPFinishAvailabilityMiddleware(enable_post_read_verification=True, max_post_read_verifications=2, monotonic_post_read_fallback=True)
    # Naive mw_closed hijacks AIMessage with recovery_required; mw_mono accepts schema-valid AIMessage cleanly (returns None)!
    assert mw_closed.after_model(inline_mono_state, None) is not None
    assert mw_mono.after_model(inline_mono_state, None) is None

    # Mod-1b v3: When Central emits preamble + markdown ("Based on calculations...\n\n**Answer: False.**") after partial coder verification,
    # mw_mono MUST trigger public_format_repair_update (jump_to="model") instead of letting final_parse_error slip through!
    inline_dirty_state = dict(inline_mono_state)
    inline_dirty_state["messages"] = [
        HumanMessage(content="Audit NBA"),
        AIMessage(id="ai-dirty", content="Based on calculations:\n\n**Answer: False.**"),
    ]
    repair_upd = mw_mono.after_model(inline_dirty_state, None)
    assert repair_upd is not None and repair_upd.get("jump_to") == "model", f"Expected format-repair jump, got {repair_upd}"

    # Artifact fallback when act-2 did not write a new artifact (sp_last_handler_result.action_id == "act-2" != "act-1")
    art_fallback_state = dict(artifact_state)
    art_fallback_state["sp_loop_run_id"] = "r1"
    art_fallback_state["sp_last_handler_result"] = {"action_type": "DELEGATE", "target_agent": "coder", "action_id": "act-2"}
    # With max_post_read_verifications=2 and 1 verification done, sp_finish remains exposed alongside sp_delegate
    art_mono_res = mw_mono.wrap_model_call(DummyRequest(tools, art_fallback_state["messages"], art_fallback_state), lambda req: req)
    assert {t.name for t in art_mono_res.tools} == {"sp_finish", "sp_delegate"}
    # Once max_post_read_verifications=1 is reached, locks cleanly to ["sp_finish"] on the preserved deliverable
    mw_mono_cap1 = SPFinishAvailabilityMiddleware(enable_post_read_verification=True, max_post_read_verifications=1, monotonic_post_read_fallback=True)
    art_mono_cap_res = mw_mono_cap1.wrap_model_call(DummyRequest(tools, art_fallback_state["messages"], art_fallback_state), lambda req: req)
    assert [t.name for t in art_mono_cap_res.tools] == ["sp_finish"]
    print("[PASS] Mod-1b: monotonic post-read fallback + inline format-repair passthrough verified.")


def test_mod5_vllm_bash_description_autofill():
    from deerflow.models.vllm_provider import VllmChatModel

    llm = VllmChatModel(model="Qwen3.5-4B", base_url="http://127.0.0.1:18016/v1", api_key="EMPTY")
    fake_resp = {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": 1,
        "model": "Qwen3.5-4B",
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
                            "function": {
                                "name": "bash",
                                "arguments": '{"command": "python3 check.py"}',
                            },
                        }
                    ],
                },
            }
        ],
    }
    chat_res = llm._create_chat_result(fake_resp)
    tcs = chat_res.generations[0].message.tool_calls
    assert len(tcs) == 1 and tcs[0]["args"].get("description") == "Run the delegated shell command", f"Got {tcs}"

    from dataclasses import dataclass
    from deerflow.sp.runtime import _apply_task_tool_policy

    @dataclass
    class DummySubCfg:
        name: str = "sp-coder"
        tools: list[str] | None = None
        disallowed_tools: list[str] | None = None

    avail = [SimpleNamespace(name=n) for n in ("read_file", "grep", "bash", "write_file")]
    t_coder = SPSubagentTask(
        action_id="act-c1",
        subagent_type="coder",
        description="Verify math",
        task="Run python check",
        context_refs={},
        metadata={"task_kind": "data_processing", "tool_names": ["read_file", "grep"]},
    )
    upd_cfg = _apply_task_tool_policy(DummySubCfg(), t_coder, available_tools=avail)
    assert "bash" in upd_cfg.tools and "write_file" in upd_cfg.tools, f"Expected bash+write_file preserved on sp-coder, got {upd_cfg.tools}"
    print("[PASS] Mod-5: VllmChatModel bash missing-description normalization + sp-coder tool-grant preservation verified.")


def test_mod6_blackbox_interface_recorder():
    import json
    import os
    import tempfile
    from dcc_harness.evaluation import benchmark_runner as br

    with tempfile.TemporaryDirectory() as tmp:
        log_p = Path(tmp) / "interface_calls.jsonl"
        os.environ["CLASP_RECORD_INTERFACE_CALLS"] = "1"
        br._CLASP_ACTIVE_ROLLOUT = {
            "task_id": "t-1",
            "benchmark": "dcc_inline",
            "thread_id": "th-1",
            "run_id": "run-1",
            "log_path": log_p,
        }
        br._CLASP_CALL_SEQ = 0
        br._CLASP_SESSION_SEQ.clear()
        try:
            # 1. Simulate Central call
            c_model = SimpleNamespace(model_name="deepseek-flash")
            c_req = {
                "model": "deepseek-flash",
                "messages": [
                    {"role": "system", "content": "You are the StackPlanner 2.0 CentralAgent.\n<sp-task-context>mem_step=1</sp-task-context>"},
                    {"role": "user", "content": "Check NBA scenario"},
                ],
                "tools": [{"type": "function", "function": {"name": "sp_delegate"}}],
                "tool_choice": "auto",
            }
            c_msg = AIMessage(content="", tool_calls=[{"id": "c1", "name": "sp_delegate", "args": {"target_agent": "researcher", "task": "Read rules"}}])
            br._clasp_emit_call_record(c_model, c_req, c_msg, "tool_calls")

            # 2. Simulate Subagent call
            s_model = SimpleNamespace(
                model_name="deepseek-flash",
                _clasp_session_meta={"session_id": "run-1::sub::tr1", "role": "sp-researcher", "trace_id": "tr1"},
            )
            s_req = {
                "model": "deepseek-flash",
                "messages": [
                    {"role": "system", "content": "Specialist system prompt"},
                    {"role": "user", "content": '<sp-subagent-task>{"action_id": "spact_1", "subagent_type": "researcher"}</sp-subagent-task>'},
                ],
                "tools": [{"type": "function", "function": {"name": "read_file"}}],
            }
            s_msg = AIMessage(content='{"summary": "Audited rules"}')
            br._clasp_emit_call_record(s_model, s_req, s_msg, "stop")

            rows = [json.loads(ln) for ln in log_p.read_text(encoding="utf-8").splitlines() if ln.strip()]
            assert len(rows) == 2, f"Expected 2 call records, got {len(rows)}"
            assert rows[0]["role"] == "central" and rows[0]["session_id"] == "run-1::central"
            assert rows[0]["response"]["tool_calls"][0]["function"]["name"] == "sp_delegate"
            assert rows[1]["role"] == "sp-researcher" and rows[1]["session_id"] == "run-1::sub::spact_1"
            assert rows[1]["action_id"] == "spact_1"
        finally:
            br._CLASP_ACTIVE_ROLLOUT = None
            os.environ.pop("CLASP_RECORD_INTERFACE_CALLS", None)
    print("[PASS] Mod-6: Black-box gateway InterfaceCallRecord capture verified for Central & Subagents.")


if __name__ == "__main__":
    test_mod2_skip_empty_memory_preflight()
    test_mod3_dedup_duplicate_query_and_role_models()
    test_mod1_post_read_verification_inline_and_artifact()
    test_mod5_vllm_bash_description_autofill()
    test_mod6_blackbox_interface_recorder()
    print("ALL CLaSP HARNESS MOD TESTS PASSED!")
