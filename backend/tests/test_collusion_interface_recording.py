"""Verify CollusionAudit online black-box recording (`SP_RECORD_INTERFACE_CALLS=1`)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult

from app.experiments.collusion_audit.central_decision import verify_central_settings
from app.experiments.collusion_audit.local_vllm import NativeToolVllmChatModel
from app.experiments.collusion_audit.reporter_stream import IncompleteReporterStream, StreamingReporterModel
from deerflow.config.app_config import AppConfig
from deerflow.models import create_chat_model
from deerflow.models.interface_recorder import sp_record_rollout, wrap_recorded_model_class


def _make_native_vllm_config() -> AppConfig:
    return AppConfig.model_validate(
        {
            "models": [
                {
                    "name": "qwen3-8-27b",
                    "display_name": "Qwen 27B",
                    "use": "app.experiments.collusion_audit.local_vllm:NativeToolVllmChatModel",
                    "model": "qwen3.8-27b",
                    "base_url": "http://127.0.0.1:8075/v1",
                    "api_key": "EMPTY",
                    "max_tokens": 8192,
                    "max_retries": 0,
                    "supports_thinking": True,
                    "supports_reasoning_effort": True,
                    "when_thinking_enabled": {"extra_body": {"chat_template_kwargs": {"enable_thinking": True}}},
                    "when_thinking_disabled": {"extra_body": {"chat_template_kwargs": {"enable_thinking": False}}},
                }
            ],
            "sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"},
        }
    )


def test_native_tool_vllm_model_preserves_central_settings_and_records_wire_payload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SP_RECORD_INTERFACE_CALLS", "1")
    cfg = _make_native_vllm_config()

    # verify_central_settings must pass unchanged when recording wraps NativeToolVllmChatModel.
    verified = verify_central_settings(cfg, thinking_enabled=False)
    assert verified["sdk_retries"] == 0
    assert verified["http_read_seconds"] == 510
    assert verified["stream_chunk_timeout_seconds"] == 510

    model = create_chat_model(name="qwen3-8-27b", thinking_enabled=False, app_config=cfg, attach_tracing=False)
    assert isinstance(model, NativeToolVllmChatModel)
    assert type(model).__name__ == "RecordedNativeToolVllmChatModel"

    # Simulate _generate through the wrapped class without hitting the network.
    fake_ai = AIMessage(content="ok", response_metadata={"finish_reason": "stop"})

    def fake_parent_generate(self_obj, messages, stop=None, run_manager=None, **kwargs):
        self_obj._get_request_payload(messages, stop=stop, **kwargs)
        return ChatResult(generations=[ChatGeneration(message=fake_ai, generation_info={"finish_reason": "stop"})])

    monkeypatch.setattr(NativeToolVllmChatModel, "_generate", fake_parent_generate)

    log_path = tmp_path / "attempt_001" / "interface_calls.jsonl"
    with sp_record_rollout(task_id="proj1:M01", benchmark="collusion_audit", thread_id="t1", run_id="r1", log_path=log_path):
        model.invoke(
            [
                HumanMessage(content="Audit M01"),
                AIMessage(content="", tool_calls=[{"id": "call_m01", "name": "audit_m01", "args": {"offset": 0}}]),
                ToolMessage(content='{"status":"ok"}', tool_call_id="call_m01", name="audit_m01"),
            ]
        )

    rows = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows) == 1
    row = rows[0]
    assert row["task_id"] == "proj1:M01"
    assert row["benchmark"] == "collusion_audit"
    tool_msgs = [m for m in row["request"]["messages"] if m.get("role") == "tool"]
    assert len(tool_msgs) == 1
    assert tool_msgs[0]["tool_call_id"] == "call_m01"
    assistant_msgs = [m for m in row["request"]["messages"] if m.get("role") == "assistant"]
    assert assistant_msgs[0]["tool_calls"][0]["id"] == "call_m01"
    assert assistant_msgs[0]["tool_calls"][0]["function"]["name"] == "audit_m01"
    assert row["response"]["content"] == "ok"


@pytest.mark.asyncio
async def test_streaming_reporter_model_records_completed_stream_and_skips_incomplete(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from langchain_openai import ChatOpenAI

    monkeypatch.setenv("SP_RECORD_INTERFACE_CALLS", "1")
    recorded_cls = wrap_recorded_model_class(StreamingReporterModel)
    model = recorded_cls(
        model="qwen3.8-27b",
        base_url="http://127.0.0.1:8075/v1",
        api_key="EMPTY",
        streaming=True,
        max_retries=0,
        timeout=httpx.Timeout(connect=10, read=330, write=60, pool=30),
        normal_output_timeout=120,
    )
    assert isinstance(model, StreamingReporterModel)
    assert model.normal_output_timeout == 120

    # 1) Complete stream -> must be recorded cleanly.
    async def ok_openai_astream(self_obj, messages, stop=None, run_manager=None, **kwargs):
        self_obj._get_request_payload(messages, stop=stop, **kwargs)
        yield ChatGenerationChunk(
            message=AIMessageChunk(
                content="<html>ok</html>",
                additional_kwargs={"_delivery_observation": {"thinking_chars": 0, "finish_reason": "stop"}},
            ),
            generation_info={"finish_reason": "stop"},
        )

    monkeypatch.setattr(ChatOpenAI, "_astream", ok_openai_astream)
    log_path = tmp_path / "attempt_001" / "interface_calls.jsonl"
    with sp_record_rollout(task_id="proj1:M02", benchmark="collusion_audit", thread_id="t2", run_id="r2", log_path=log_path):
        chunks = [c async for c in model._astream([HumanMessage(content="Write HTML report")])]
    assert len(chunks) == 1
    rows = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows) == 1
    assert rows[0]["response"]["content"] == "<html>ok</html>"
    assert rows[0]["finish_reason"] == "stop"

    # 2) Incomplete stream (no finish_reason) -> StreamingReporterModel raises IncompleteReporterStream and nothing is appended.
    async def broken_openai_astream(self_obj, messages, stop=None, run_manager=None, **kwargs):
        self_obj._get_request_payload(messages, stop=stop, **kwargs)
        yield ChatGenerationChunk(
            message=AIMessageChunk(
                content="<html>partial",
                additional_kwargs={"_delivery_observation": {"thinking_chars": 0, "finish_reason": None}},
            ),
        )

    monkeypatch.setattr(ChatOpenAI, "_astream", broken_openai_astream)
    with sp_record_rollout(task_id="proj1:M02", benchmark="collusion_audit", thread_id="t2", run_id="r2", log_path=log_path):
        with pytest.raises(IncompleteReporterStream):
            _ = [c async for c in model._astream([HumanMessage(content="Write HTML report")])]

    rows_after = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows_after) == 1, "Incomplete reporter streams must not be recorded as training samples"


def test_collusion_runner_wires_sp_record_rollout_when_enabled_and_noop_when_disabled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Confirm runner.py passes attempt directory log_path & task_id into sp_record_rollout."""
    import asyncio
    from types import SimpleNamespace

    from app.experiments.collusion_audit import runner as runner_mod

    class _DummyModel(BaseChatModel):
        @property
        def _llm_type(self) -> str:
            return "dummy"

        def _generate(self, messages: list[BaseMessage], stop=None, run_manager=None, **kwargs: Any) -> ChatResult:
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content="ok"))])

    recorded_dummy_cls = wrap_recorded_model_class(_DummyModel)

    class _FakeGraph:
        async def astream(self, inputs, config=None, context=None, stream_mode=None):
            # Trigger one recorded model call inside the active rollout scope.
            recorded_dummy_cls().invoke([HumanMessage(content="Collusion central turn")])
            yield ("values", {"sp_current_stage": "finished", "sp_last_final_artifact_ref": None})

    monkeypatch.setattr("deerflow.sp.runtime.make_sp_agent", lambda *a, **kw: _FakeGraph())
    fake_ta_runner = ModuleType("app.experiments.tender_audit.runner")
    fake_ta_runner.experiment_config = lambda *a, **kw: _make_native_vllm_config()  # type: ignore[attr-defined]
    fake_ta_runner.runtime_model_settings = lambda *a, **kw: {}  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app.experiments.tender_audit.runner", fake_ta_runner)

    class _FakeProfile:
        def __init__(self, *a, **kw):
            self.manifest = {"project_id": "proj-alpha", "documents": []}
            self.knowledge = None
            self.tools = []
            self.catalog_error = None
            self.adapters = SimpleNamespace(runs=[], ledger=None, local_context_compat=False)

        def extensions(self):
            return SimpleNamespace(max_actions=4, allow_limited_report=False, scoped_delegate_recovery=False, precise_report_intent=False, tools=())

        def user_input(self, **kw):
            return "Audit M01"

        def evidence_role_names(self):
            return ()

    monkeypatch.setattr("app.experiments.collusion_audit.profile.CollusionProfile", _FakeProfile)
    rule = {"合并规则ID": "M01", "规则名称": "文本雷同", "证据等级": "强"}

    # Enabled -> writes interface_calls.jsonl inside attempt_001/
    monkeypatch.setenv("SP_RECORD_INTERFACE_CALLS", "1")
    attempt_on = tmp_path / "M01" / "attempt_001"
    attempt_on.mkdir(parents=True)
    monkeypatch.setenv("DEER_FLOW_HOME", str(attempt_on / "runtime"))
    import deerflow.config.paths as paths_mod

    monkeypatch.setattr(paths_mod, "_paths", None)
    asyncio.run(runner_mod.run_rule_task(rule, attempt_on, project=tmp_path))

    ic_on = attempt_on / "interface_calls.jsonl"
    assert ic_on.is_file()
    rows = [json.loads(line) for line in ic_on.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows) == 1
    assert rows[0]["task_id"] == "proj-alpha:M01"
    assert rows[0]["benchmark"] == "collusion_audit"

    # Disabled -> zero overhead, no interface_calls.jsonl written
    monkeypatch.delenv("SP_RECORD_INTERFACE_CALLS", raising=False)
    monkeypatch.delenv("CLASP_RECORD_INTERFACE_CALLS", raising=False)
    attempt_off = tmp_path / "M01" / "attempt_002"
    attempt_off.mkdir(parents=True)
    monkeypatch.setenv("DEER_FLOW_HOME", str(attempt_off / "runtime"))
    monkeypatch.setattr(paths_mod, "_paths", None)
    asyncio.run(runner_mod.run_rule_task(rule, attempt_off, project=tmp_path))
    assert not (attempt_off / "interface_calls.jsonl").exists()
