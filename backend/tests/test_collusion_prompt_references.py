"""Complete current-source values may be referenced; differing evidence survives."""

import copy
import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import HumanMessage, ToolMessage


def task(frame):
    return HumanMessage(content="<sp-subagent-task>\n" + json.dumps(frame, ensure_ascii=False) + "\n</sp-subagent-task>")


def functions():
    from app.experiments.collusion_audit.prompt_references import deduplicate_note, expand_references

    return deduplicate_note, expand_references


def test_changed_record_kept_while_unchanged_nested_records_reuse_actual_frame():
    compact, expand = functions()
    body = "完整双端原文和来源，不删改关键标点；" * 100
    frame = {"action_id": "a", "records": [{"document": "甲", "quote": body}, {"document": "乙", "quote": "旧版内容" * 100}]}
    note = {"records": [{"document": "甲", "quote": body}, {"document": "乙", "quote": "新增不同内容与反证" * 100}], "rule": "完整规则保持"}
    before = copy.deepcopy((frame, note))
    result, stats = compact(note, [task(frame)], "a")
    assert stats["lossless_roundtrip"] and stats["reused_values"] > 0
    assert expand(result, {"task": frame, "note": result}) == note and (frame, note) == before
    assert "新增不同内容与反证" in json.dumps(result, ensure_ascii=False)


def test_note_and_tool_duplicates_roundtrip_with_document_identity_intact():
    compact, expand = functions()
    body = "同一段实际原文。" * 200
    tool = {"text": body, "page": 3}
    note = [{"source": "甲", "quote": body}, {"source": "乙", "quote": body}, {"source": "丙", "quote": "独立原文" * 100}, {"source": "丁", "quote": "独立原文" * 100}]
    result, stats = compact(note, [ToolMessage(content=json.dumps(tool, ensure_ascii=False), tool_call_id="t")], "a")
    assert expand(result, {"tool:t": tool, "note": result}) == note and stats["reused_values"] >= 3
    assert [row["source"] for row in result] == ["甲", "乙", "丙", "丁"]


@pytest.mark.parametrize("malformed", [False, True])
def test_other_action_or_unparseable_source_cannot_elide_unique_evidence(malformed):
    compact, _ = functions()
    body = "只在当前事实中的完整唯一原文" * 100
    frame = {"action_id": "other", "quote": body}
    messages = [HumanMessage(content="<sp-subagent-task>\n{" if malformed else task(frame).content), ToolMessage(content='{"quote":', tool_call_id="bad")]
    note = {"text": body}
    result, stats = compact(note, messages, "a")
    assert result == note and not stats["reused_values"]


def test_original_reference_shaped_data_never_treated_as_new_transport():
    compact, _ = functions()
    note = {"$sp_input_ref": ["data", "not_a_transport"], "text": "完整原文" * 100}
    result, stats = compact(note, [], "a")
    assert result is note and stats["reused_values"] == 0


@pytest.mark.parametrize("enabled", [False, True])
def test_middleware_default_off_and_original_messages_unchanged(enabled):
    from app.experiments.collusion_audit.prompt_references import LosslessFactsNoteMiddleware, expand_references

    body = "完整来源正文" * 100
    frame = {"action_id": "a", "body": body}
    note = {"full_body": body}
    message = HumanMessage(content="[当前运行代码事实]\n" + json.dumps(note, ensure_ascii=False), name="current_code_facts")
    messages = [task(frame), message]
    req = SimpleNamespace(messages=messages, override=lambda **kw: SimpleNamespace(**kw))
    got = LosslessFactsNoteMiddleware(enabled=enabled, action_id="a").project(req)
    if enabled:
        payload = json.loads(got.messages[-1].content.split("\n", 1)[1])
        assert expand_references(payload, {"task": frame, "note": payload}) == note
    else:
        assert got is req
    assert req.messages == messages and message.content.endswith(json.dumps(note, ensure_ascii=False))


def test_json_pointer_keys_and_unicode_remain_exact():
    compact, expand = functions()
    body = "真实反证：甲与乙不同。" * 100
    frame = {"action_id": "a", "x/y~z": body}
    note = {"body": body}
    result, _ = compact(note, [task(frame)], "a")
    assert expand(result, {"task": frame, "note": result}) == note


def test_reference_indexes_use_post_reporter_compaction_actual_literals():
    from app.experiments.collusion_audit.reporter_delivery import compact_frame

    compact, expand = functions()
    body = "原句包含双句号。。和编号1.、" * 100
    frame = compact_frame({"action_id": "a", "one": {"quote": body}, "two": {"quote": body}})
    note = {"actual_quote": body}
    result, _ = compact(note, [task(frame)], "a")
    assert expand(result, {"task": frame, "note": result}) == note
