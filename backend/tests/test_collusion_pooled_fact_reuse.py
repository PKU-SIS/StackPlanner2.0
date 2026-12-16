"""Repeated facts must be compared after their existing source pool is expanded."""

import json
from copy import deepcopy

from langchain_core.messages import ToolMessage

from app.experiments.collusion_audit.fact_context import pack_repeated_source_text
from app.experiments.collusion_audit.prompt_references import (
    REF,
    deduplicate_note,
    expand_references,
)


def packet(text):
    return {
        "code_facts": {
            "pairs": [
                {"text_a": text, "text_b": text, "discount_percent": "70.00"},
                {"text_a": text, "text_b": text, "discount_percent": "70.00"},
            ]
        },
        "source": "current_calculation",
    }


def test_complete_current_facts_reuse_existing_pooled_tool_body():
    raw = packet("原件中需要完整保留的独立证据。" * 60)
    pooled = pack_repeated_source_text(raw)
    assert "_source_text_transport" in pooled
    msg = ToolMessage(content=json.dumps(pooled, ensure_ascii=False), tool_call_id="t")
    note = [{"code_facts": deepcopy(raw["code_facts"])}]
    compact, stats = deduplicate_note(note, [msg])
    assert compact[0]["code_facts"] == {REF: ["tool:t", "/code_facts"]}
    assert expand_references(compact, {"tool:t": pooled, "note": compact}) == note
    assert stats["lossless_roundtrip"]


def test_new_punctuation_and_price_values_survive_pooled_fact_reuse():
    raw = packet("共同异常标点。），与原件句读须核验。" * 60)
    pooled = pack_repeated_source_text(raw)
    changed = deepcopy(raw["code_facts"])
    changed["pairs"][0]["text_b"] = "不同的必要证据。" * 60
    changed["pairs"][0]["discount_percent"] = "7.00"
    note = [{"code_facts": changed}]
    msg = ToolMessage(content=json.dumps(pooled, ensure_ascii=False), tool_call_id="t")
    compact, _ = deduplicate_note(note, [msg])
    assert expand_references(compact, {"tool:t": pooled, "note": compact}) == note
    assert "不同的必要证据" in json.dumps(compact, ensure_ascii=False)


def test_legacy_pointer_into_original_text_pool_still_resolves():
    raw = packet("旧路径引用的完整证据。" * 60)
    pooled = pack_repeated_source_text(raw)
    key = next(iter(pooled["_source_text_transport"]["texts"]))
    pointer = {REF: ["tool:t", "/_source_text_transport/texts/" + key]}
    assert expand_references(pointer, {"tool:t": pooled}) == pooled["_source_text_transport"]["texts"][key]


def test_two_tools_with_local_T0_ids_do_not_mix_evidence():
    first = packet("第一家独有完整原句。" * 60)
    second = packet("第二家独有完整原句。" * 60)
    a, b = pack_repeated_source_text(first), pack_repeated_source_text(second)
    tools = [ToolMessage(content=json.dumps(v, ensure_ascii=False), tool_call_id=k) for k, v in [("a", a), ("b", b)]]
    note = [first["code_facts"], second["code_facts"]]
    compact, _ = deduplicate_note(note, tools)
    assert expand_references(compact, {"tool:a": a, "tool:b": b, "note": compact}) == note


def test_incomplete_source_pool_is_never_guessed_or_repaired():
    malformed = {
        "value": {"_source_text_ref": "missing"},
        "_source_text_transport": {"encoding": "shared_source_text_v1", "texts": {}},
    }
    note = {"quote": "应完整保留且不能由缺失的池猜测。" * 60}
    compact, _ = deduplicate_note(note, [ToolMessage(content=json.dumps(malformed), tool_call_id="bad")])
    assert compact == note


def test_deferred_navigation_actually_defers_large_examples_without_touching_core():
    from app.experiments.collusion_audit.fact_index import deferred_rule_navigation

    source = {
        "candidate_index_path": "/outputs/candidates.jsonl",
        "supplementary_collections": {
            "replacement_contexts": {
                "full_collection_path": "/outputs/replacements.jsonl",
                "examples": [{"text_a": "长原文。" * 1000, "text_b": "长原文。" * 1000}],
                "records": [{"x": 1}],
                "total": 900,
                "shown": 1,
            }
        },
    }
    before = deepcopy(source)
    view = deferred_rule_navigation(source)
    entry = view["supplementary_collections"]["replacement_contexts"]
    assert entry["examples"] == [] and entry["records"] == [] and entry["shown"] == 0
    assert entry["total"] == 900 and entry["full_collection_path"] == "/outputs/replacements.jsonl"
    assert source == before and entry["preview_deferred_to_complete_file"] is True


def test_unbacked_navigation_examples_are_not_removed():
    from app.experiments.collusion_audit.fact_index import deferred_rule_navigation

    source = {"supplementary_collections": {"only_evidence": {"examples": [{"quote": "不能丢掉的原文"}], "shown": 1}}}
    assert deferred_rule_navigation(source)["supplementary_collections"] == source["supplementary_collections"]


def test_existing_tool_parent_reference_remains_a_reusable_source():
    import json

    from langchain_core.messages import ToolMessage

    from app.experiments.collusion_audit.prompt_references import deduplicate_note, expand_references

    text = "完整双端证据不能因已有传输引用而再次膨胀。" * 80
    source = {"nested": {"quote": text, "page": 17, "bidder": "任意投标人"}}
    first = ToolMessage(content=json.dumps({"facts": source}, ensure_ascii=False), tool_call_id="first")
    second_body = {"items": [{"$sp_input_ref": ["tool:first", "/facts"]}]}
    second = ToolMessage(content=json.dumps(second_body), tool_call_id="second")
    note = [{"repeated": source["nested"], "literal": "新增数值和不同证据仍须保留"}]
    packed, stats = deduplicate_note(note, [first, second])
    assert stats["reused_values"]
    # A later-source-only note also works when that source reuses an earlier value.
    expected = [{"second_item": {"items": [source]}}]
    packed, stats = deduplicate_note(expected, [first, second])
    assert stats["reused_values"]
    roots = {"tool:first": json.loads(first.content), "tool:second": second_body, "note": packed}
    assert expand_references(packed, roots) == expected
    assert first.content == json.dumps({"facts": source}, ensure_ascii=False)


def test_pointer_descends_through_a_valid_existing_parent_reference():
    from app.experiments.collusion_audit.prompt_references import expand_references

    quote = "同一请求已有的真实原文"
    roots = {"tool:a": {"facts": {"literal": quote}}, "tool:b": {"copy": {"$sp_input_ref": ["tool:a", "/facts"]}}}
    value = {"$sp_input_ref": ["tool:b", "/copy/literal"]}
    assert expand_references(value, roots) == quote


def test_unresolved_or_cyclic_tool_reference_is_not_indexed():
    import json

    from langchain_core.messages import ToolMessage

    from app.experiments.collusion_audit.prompt_references import deduplicate_note

    note = [{"literal": "新事实" * 100}]
    bad = ToolMessage(content=json.dumps({"x": {"$sp_input_ref": ["tool:missing", "/x"]}}), tool_call_id="broken")
    assert deduplicate_note(note, [bad])[0] == note


def test_encoded_tool_source_with_its_own_text_pool_has_exact_scope():
    import json

    from langchain_core.messages import ToolMessage

    from app.experiments.collusion_audit.fact_context import pack_repeated_source_text
    from app.experiments.collusion_audit.prompt_references import expand_references

    quote = "必须保留该工具自己绑定的完整原文而非另一工具同名文本池。" * 70
    raw = {"a": quote, "b": quote}
    packet = pack_repeated_source_text(raw)
    first = ToolMessage(content=json.dumps(packet, ensure_ascii=False), tool_call_id="pool")
    second_packet = {"facts": {"$sp_input_ref": ["tool:pool", ""]}, "extra": "工具的独立新字段"}
    second = ToolMessage(content=json.dumps(second_packet, ensure_ascii=False), tool_call_id="later")
    # Existing encoded roots can be traversed without omitting literal source fields.
    value = {"$sp_input_ref": ["tool:later", "/facts/a"]}
    assert expand_references(value, {"tool:pool": json.loads(first.content), "tool:later": json.loads(second.content)}) == quote
