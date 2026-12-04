"""Scoped tasks reuse exact input values, preserving full rules and evidence."""

import copy
import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import HumanMessage

from app.experiments.collusion_audit.reporter_delivery import compact_frame, expand_frame


def req(messages):
    return SimpleNamespace(messages=messages, override=lambda **kw: SimpleNamespace(**kw))


def message(frame):
    return HumanMessage("PREFIX\n<sp-subagent-task>\n" + json.dumps(frame, ensure_ascii=False) + "\n</sp-subagent-task>\nSUFFIX")


def frame_of(m):
    return json.JSONDecoder().raw_decode(m.content.split("<sp-subagent-task>", 1)[1].lstrip())[0]


def test_scoped_projection_preserves_every_rule_quote_and_source_identity():
    from app.experiments.collusion_audit.prompt_references import LosslessFactsNoteMiddleware

    quote = "完整原文。标点1.、与。），不得改动。" * 100
    frame = {"action_id": "a", "rule": {"full_rule": "完整规则内容" * 100}, "x": {"source": "甲", "quote": quote}, "y": {"source": "乙", "quote": quote}, "again": quote}
    old = copy.deepcopy(frame)
    original = message(frame)
    out = LosslessFactsNoteMiddleware(enabled=True, action_id="a", compact_task_frame=True).project(req([original]))
    assert expand_frame(frame_of(out.messages[0])) == frame == old
    assert len(out.messages[0].content) < len(original.content)
    assert "SUFFIX" in out.messages[0].content and original.content == message(old).content


@pytest.mark.parametrize("enabled,compact", [(False, True), (True, False)])
def test_scoped_projection_default_off(enabled, compact):
    from app.experiments.collusion_audit.prompt_references import LosslessFactsNoteMiddleware

    frame = {"action_id": "a", "one": "原文" * 300, "two": "原文" * 300}
    r = req([message(frame)])
    assert LosslessFactsNoteMiddleware(enabled=enabled, action_id="a", compact_task_frame=compact).project(r) is r


@pytest.mark.parametrize("kind", ["other_action", "malformed", "already_compact"])
def test_skip_other_actions_bad_json_and_existing_transport(kind):
    from app.experiments.collusion_audit.prompt_references import LosslessFactsNoteMiddleware

    frame = {"action_id": "other" if kind == "other_action" else "a", "one": "原文" * 300, "two": "原文" * 300}
    m = message(compact_frame(frame) if kind == "already_compact" else frame)
    if kind == "malformed":
        m = HumanMessage("<sp-subagent-task>\n{")
    r = req([m])
    assert LosslessFactsNoteMiddleware(enabled=True, action_id="a", compact_task_frame=True).project(r) is r


def test_fact_note_references_target_the_actual_compacted_request():
    from app.experiments.collusion_audit.prompt_references import LosslessFactsNoteMiddleware, expand_references

    quote = "独立引文完整保留。" * 200
    frame = {"action_id": "a", "first": {"quote": quote}, "second": {"quote": quote}}
    facts = {"actual_quote": quote, "different_quote": "另一份确实不同的原文" * 100}
    original_note = HumanMessage("[本轮事实]\n" + json.dumps(facts, ensure_ascii=False), name="current_code_facts")
    out = LosslessFactsNoteMiddleware(enabled=True, action_id="a", compact_task_frame=True).project(req([message(frame), original_note]))
    actual = frame_of(out.messages[0])
    note = json.loads(out.messages[1].content.split("\n", 1)[1])
    assert expand_frame(actual) == frame
    assert expand_references(note, {"task": actual, "note": note}) == facts
