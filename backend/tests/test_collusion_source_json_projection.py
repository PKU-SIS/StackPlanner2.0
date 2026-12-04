"""Whole JSON source transport is byte-reversible, scoped and input-only."""

import json

import pytest
from langchain_core.messages import ToolMessage

from app.experiments.collusion_audit.delegation_transport import expand_tool_strings, project_tool_values
from app.experiments.collusion_audit.prompt_references import expand_references
from app.experiments.collusion_audit.source_text_projection import decode_json_text, encode_json_text, project_calculation_source_text


@pytest.mark.parametrize("ascii_mode", [False, True])
@pytest.mark.parametrize("indent", [None, 2, 4])
@pytest.mark.parametrize("suffix", ["", "\n", "\r\n"])
def test_complete_json_byte_roundtrip(ascii_mode, indent, suffix):
    v = {"b": [{"quote": "。），1.、与双端证据", "page": 42}], "a": True}
    text = "  " + json.dumps(v, ensure_ascii=ascii_mode, indent=indent) + suffix
    assert decode_json_text(encode_json_text(text)) == text


@pytest.mark.parametrize("text", ['{"a":1,"a":2}', '{ "a" : 1 }', '{"a":1e2}', '{"a":NaN}', '{"a":true} trailing', '{"a":'])
def test_noncanonical_or_duplicate_sources_are_not_repaired(text):
    with pytest.raises((ValueError, TypeError)):
        encode_json_text(text)


def packet(text, **extra):
    return {
        "source": "verified_current_calculation_source",
        "audit_run_id": "M11_test",
        "file_path": "/mnt/user-data/outputs/bid_audit/M11_test/facts-index.json",
        "text": text,
        "offset": 0,
        "next_offset": None,
        "total_chars": len(text),
        **extra,
    }


def test_complete_json_uses_full_original_values_and_exact_internal_refs():
    quote = "完整双端原文以及。），1.、不能修改。" * 1000
    text = json.dumps({"first": {"quote": quote, "document": "甲"}, "second": {"quote": quote, "document": "乙"}}, ensure_ascii=False, indent=2) + "\n"
    source = packet(text)
    out, stats = project_calculation_source_text(source, [], "native", "read-now")
    assert stats["source_text_roundtrip"] and stats["source_format"] == "json"
    view = out["text"]["$sp_json_text"]
    expanded = expand_references(view, {"tool:read-now": out})
    assert decode_json_text(expanded) == text and source["text"] == text
    assert all(out[k] == source[k] for k in ["source", "source_sha256"] if k in source)
    assert out["next_offset"] is None and out["total_chars"] == len(text)


@pytest.mark.parametrize("extra", [{"offset": 1}, {"next_offset": 200}, {"total_chars": 123}, {"file_path": "/mnt/user-data/outputs/bid_audit/other/facts-index.json"}])
def test_partial_or_unbound_whole_json_is_unchanged(extra):
    text = json.dumps({"text": "中文证据" * 1000}, ensure_ascii=False, indent=2)
    source = packet(text, **extra)
    assert project_calculation_source_text(source, [], None, "read-now") == (source, {})


def test_large_complete_json_can_remove_escaping_without_prior_repetition():
    text = json.dumps({"rows": [{"item": i, "quote": "原始证据" + str(i), "page": i + 1} for i in range(500)]}, ensure_ascii=False, indent=2)
    source = packet(text)
    out, stats = project_calculation_source_text(source, [], None, "read-now")
    assert stats["source_text_roundtrip"]
    assert decode_json_text(out["text"]["$sp_json_text"]) == text
    assert len(json.dumps(out)) < len(json.dumps(source))


def test_cross_tool_full_value_references_roundtrip_and_preserve_order():
    a = {"rows": [{"value": i, "source": "甲文件", "quote": "各项原文" + str(i)} for i in range(100)]}
    b = {"full": a, "new": {"quote": "新证据不能删除", "page": 42}}
    ms = [ToolMessage(json.dumps(a, ensure_ascii=False), tool_call_id="a"), ToolMessage(json.dumps(b, ensure_ascii=False), tool_call_id="b")]
    out, stats = project_tool_values(ms)
    assert stats["reused_values"] and expand_tool_strings(out) == [a, b]
    assert json.loads(ms[1].content) == b
    twice, _ = project_tool_values(out)
    assert [m.content for m in twice] == [m.content for m in out]


def test_existing_pointer_into_subtree_remains_valid():
    from app.experiments.collusion_audit.delegation_transport import expand_value

    a = {"rows": [{"value": i, "quote": "完整证据" + str(i)} for i in range(100)]}
    b = {"full": a}
    c = {"already": {"$sp_input_ref": ["tool:b", "/full/rows/0/quote"]}}
    ms = [ToolMessage(json.dumps(v, ensure_ascii=False), tool_call_id=k) for k, v in [("a", a), ("b", b), ("c", c)]]
    out, _ = project_tool_values(ms)
    roots = {"tool:" + m.tool_call_id: json.loads(m.content) for m in out}
    assert expand_value(json.loads(out[-1].content), roots) == {"already": "完整证据0"}


def test_no_duplicate_id_malformed_or_marker_source_repair():
    long = json.dumps({"text": "完整原文" * 1000}, ensure_ascii=False)
    ms = [ToolMessage(long, tool_call_id="same"), ToolMessage(long, tool_call_id="same"), ToolMessage("{bad", tool_call_id="bad")]
    out, stats = project_tool_values(ms)
    assert [m.content for m in ms] == [m.content for m in out] and not stats["reused_values"]
