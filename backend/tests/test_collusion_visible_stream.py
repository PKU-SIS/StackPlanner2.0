"""Opt-in visible response snapshots survive cancellation; private fields stay excluded."""

import json
from uuid import uuid4

from langchain_core.messages import AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk

from app.experiments.tender_audit.observability import AuditTrace


def test_visible_stream_snapshot_survives_timeout_and_redacts_whole_accumulated_text(tmp_path):
    trace = AuditTrace(tmp_path, secrets=("sample-secret-value",), capture_visible_stream=True)
    rid = uuid4()
    trace.on_chat_model_start({}, [[]], run_id=rid, tags=["subagent:sp-coder"])
    for text in ["已核对原文。sample-secret-", "value"]:
        chunk = ChatGenerationChunk(message=AIMessageChunk(content=text, additional_kwargs={"reasoning_content": "private-value-must-not-be-saved"}))
        trace.on_llm_new_token(text, run_id=rid, chunk=chunk)
    trace.on_llm_error(TimeoutError("deadline"), run_id=rid)
    call = json.loads((tmp_path / "model_calls.jsonl").read_text())
    snap = json.loads((tmp_path / call["visible_stream_path"]).read_text())
    assert snap["status"] == "failed" and snap["agent"] == "coder"
    assert "已核对原文" in snap["content"] and "<REDACTED>" in snap["content"]
    assert "sample-secret-value" not in json.dumps(snap) and "private-value" not in json.dumps(snap)
    assert call["usage"] is None


def test_native_tool_argument_deltas_are_retained_without_interpreting_or_repairing_json(tmp_path):
    trace = AuditTrace(tmp_path, capture_visible_stream=True)
    rid = uuid4()
    trace.on_chat_model_start({}, [[]], run_id=rid)
    chunk = ChatGenerationChunk(message=AIMessageChunk(content="", tool_call_chunks=[{"name": "write_file", "args": '{"contents":"<html>', "id": "tool1", "index": 0}]))
    trace.on_llm_new_token("", run_id=rid, chunk=chunk)
    trace.close_pending("stopped")
    call = json.loads((tmp_path / "model_calls.jsonl").read_text())
    snap = json.loads((tmp_path / call["visible_stream_path"]).read_text())
    assert snap["tool_calls"]["0"]["arguments"] == '{"contents":"<html>'
    assert snap["tool_calls"]["0"]["name"] == "write_file"


def test_other_trace_users_keep_stream_capture_disabled_by_default(tmp_path):
    trace = AuditTrace(tmp_path)
    rid = uuid4()
    trace.on_chat_model_start({}, [[]], run_id=rid)
    trace.on_llm_new_token("visible", run_id=rid)
    trace.close_pending("stopped")
    assert not (tmp_path / "model-streams").exists()
