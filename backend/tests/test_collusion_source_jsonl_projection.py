"""Read-back calculation JSONL retains exact evidence, whitespace and partial tails."""

import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import HumanMessage, ToolMessage

from app.experiments.collusion_audit.prompt_references import LosslessFactsNoteMiddleware, expand_references
from app.experiments.collusion_audit.source_text_projection import decode_jsonl_text, encode_jsonl_text


def request(messages):
    return SimpleNamespace(messages=messages, override=lambda **kw: SimpleNamespace(**kw))


def source_message(text, path=None, source="verified_current_calculation_source"):
    return ToolMessage(
        json.dumps(
            {
                "source": source,
                "source_sha256": "a" * 64,
                "audit_run_id": "M01_test",
                "file_path": path or "/mnt/user-data/outputs/bid_audit/M01_test/candidates.jsonl",
                "text": text,
                "offset": 0,
                "next_offset": len(text),
                "total_chars": 99999,
            },
            ensure_ascii=False,
        ),
        name="read_file",
        tool_call_id="read-now",
    )


@pytest.mark.parametrize("ensure_ascii", [False, True])
@pytest.mark.parametrize("separators", [(", ", ": "), (",", ":")])
def test_exact_jsonl_encoding_preserves_source_syntax_and_partial_tail(ensure_ascii, separators):
    rows = [{"quote": "。），1.、与完整原文", "source": {"doc": "甲", "page": 1}}, {"quote": "另一端原文", "page": 2}]
    text = "  " + json.dumps(rows[0], ensure_ascii=ensure_ascii, separators=separators) + " \r\n\n" + json.dumps(rows[1], ensure_ascii=ensure_ascii, separators=separators) + "\n{未读完"
    view = encode_jsonl_text(text)
    assert decode_jsonl_text(view) == text


def test_unknown_spacing_or_non_json_lines_are_retained_as_literals():
    text = '{ "quote" : "保留" }\nnot JSON\n{"a": 1}\n'
    assert decode_jsonl_text(encode_jsonl_text(text)) == text


def sample():
    quote = "完整双端引文，含。。1.、和。），不得改动。" * 150
    frame = {"action_id": "a", "rules": {"full": "完整审核规则与判断标准" * 50}, "known": {"quote": quote, "document": "甲", "page": 42}}
    task = HumanMessage("<sp-subagent-task>\n" + json.dumps(frame, ensure_ascii=False) + "\n</sp-subagent-task>")
    raw = json.dumps({"quote": quote, "document": "乙", "page": 84}, ensure_ascii=False) + "\n"
    return frame, task, raw


def test_source_projection_reuses_exact_prior_value_not_source_identity():
    frame, task, raw = sample()
    m = source_message(raw)
    r = request([task, m])
    out = LosslessFactsNoteMiddleware(enabled=True, action_id="a", compact_source_json_text=True).project(r)
    value = json.loads(out.messages[1].content)
    view = value["text"]["$sp_jsonl_text"]
    expanded = expand_references(view, {"task": frame, "note": view})
    assert decode_jsonl_text(expanded) == raw
    assert expanded["parts"][0]["value"]["document"] == "乙"
    assert len(out.messages[1].content) < len(m.content)
    assert m.content == source_message(raw).content and out.messages[1].tool_call_id == "read-now"
    assert value["offset"] == 0 and value["next_offset"] == len(raw) and value["source_sha256"] == "a" * 64


@pytest.mark.parametrize("enabled,flag", [(False, True), (True, False)])
def test_default_off(enabled, flag):
    _, task, raw = sample()
    r = request([task, source_message(raw)])
    assert LosslessFactsNoteMiddleware(enabled=enabled, action_id="a", compact_source_json_text=flag).project(r) is r


@pytest.mark.parametrize(
    "source,path",
    [
        ("other", None),
        ("verified_current_calculation_source", "/mnt/user-data/outputs/report.html"),
        ("verified_current_calculation_source", "/mnt/user-data/outputs/bid_audit/other/candidates.jsonl"),
        ("verified_current_calculation_source", "/mnt/user-data/outputs/bid_audit/M01_test/../candidates.jsonl"),
    ],
)
def test_unknown_or_unbound_sources_are_not_projected(source, path):
    _, task, raw = sample()
    r = request([task, source_message(raw, path, source)])
    assert LosslessFactsNoteMiddleware(enabled=True, action_id="a", compact_source_json_text=True).project(r) is r


def test_malformed_noncanonical_or_small_source_does_not_change():
    _, task, _ = sample()
    for text in ["broken JSON", '{ "x" : 1 }', '{"x":1}']:
        r = request([task, source_message(text)])
        assert LosslessFactsNoteMiddleware(enabled=True, action_id="a", compact_source_json_text=True).project(r) is r


def test_no_future_tool_reference_or_cross_source_alias():
    _, task, raw = sample()
    first = source_message(raw)
    later = ToolMessage(json.dumps({"same": raw}), tool_call_id="later", name="read_file")
    out = LosslessFactsNoteMiddleware(enabled=True, action_id="a", compact_source_json_text=True).project(request([task, first, later]))
    assert "tool:later" not in out.messages[1].content


def test_source_internal_references_use_actual_tool_anchor_not_fact_note():
    _, task, _ = sample()
    quote = "该证据首次出现在文件里，不属于委派或事实注释。" * 500
    raw = "\n".join(json.dumps({"quote": quote, "document": d}, ensure_ascii=False) for d in ["甲", "乙"]) + "\n"
    out = LosslessFactsNoteMiddleware(enabled=True, action_id="a", compact_source_json_text=True).project(request([task, source_message(raw)]))
    value = json.loads(out.messages[1].content)
    view = value["text"]["$sp_jsonl_text"]
    assert '"note"' not in json.dumps(view, ensure_ascii=False)
    assert decode_jsonl_text(expand_references(view, {"tool:read-now": value})) == raw


def test_jsonl_preserves_mapping_order_when_prior_equal_dict_uses_other_order():
    quote = "完整引文与标点。），不可改变。" * 500
    prior = {"b": 2, "a": 1, "quote": quote}
    frame = {"action_id": "a", "same_semantics_other_order": prior}
    task = HumanMessage("<sp-subagent-task>\n" + json.dumps(frame, ensure_ascii=False) + "\n</sp-subagent-task>")
    raw = json.dumps({"a": 1, "b": 2, "quote": quote}, ensure_ascii=False) + "\n"
    out = LosslessFactsNoteMiddleware(enabled=True, action_id="a", compact_source_json_text=True).project(request([task, source_message(raw)]))
    value = json.loads(out.messages[1].content)
    view = value["text"]["$sp_jsonl_text"]
    expanded = expand_references(view, {"task": frame, "tool:read-now": value})
    assert decode_jsonl_text(expanded) == raw
