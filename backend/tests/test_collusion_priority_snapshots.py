"""Pressure drops backed old previews, never current evidence, rules or counterevidence."""

import json
from types import SimpleNamespace

from langchain_core.messages import HumanMessage, ToolMessage

from app.experiments.collusion_audit.priority_snapshots import prioritize_preloaded_snapshots


def req(messages):
    return SimpleNamespace(messages=messages, override=lambda **kw: req(kw["messages"]))


def example(backing=True):
    def scope(kind):
        d = {"count": 965, "records": [{"quote": "旧的完整预览" * 1000}], "shown": 1, "source_observation_index": [{"page": 11}], "source_observation_index_complete": True}
        if backing:
            d["full_collection_path"] = "/mnt/user-data/outputs/bid_audit/run/" + kind + ".jsonl"
        return d

    facts = {"rule_id": "M01", "warnings": ["OCR缺页"], "source_quality_navigation": {k: scope(k) for k in ["shared_semantic_review_contexts", "common_reference_differences", "reference_source_observations", "material_scope_observations"]}}
    frame = {
        "action_id": "a",
        "task": "本轮受托取证",
        "context_refs": {
            "audit_task_context": {"full_rule": "完整规则和判断标准" * 50},
            "artifact_bodies": ["上轮新增事实和反证"],
            "audit_calculation_runs": [
                {
                    "audit_run_id": "run",
                    "fact_index_path": "/mnt/user-data/outputs/bid_audit/run/facts-index.json",
                    "code_facts": facts,
                    "m01_navigation": {"shared_sentence_collection_path": "/mnt/user-data/outputs/bid_audit/run/shared.jsonl", "shared_sentence_overview": {"sentences": ["较早的总览句" * 3000]}},
                }
            ],
        },
    }
    h = HumanMessage("<sp-subagent-task>\n" + json.dumps(frame, ensure_ascii=False) + "\n</sp-subagent-task>")
    note = HumanMessage("[实际工具事实]\n" + json.dumps([{"code_facts": facts, "source_receipts": {"actual_images": [1, 2]}}], ensure_ascii=False), name="current_code_facts")
    tool = ToolMessage(json.dumps({"fresh_quote": "本次实际读到的新证据正文" * 3000}, ensure_ascii=False), name="audit_read_complete", tool_call_id="actual")
    return frame, req([h, tool, note])


def test_old_previews_backed_by_files_are_omitted_with_truthful_counts_and_paths():
    old, r = example()
    out, stats = prioritize_preloaded_snapshots(r, "a")
    frame = json.JSONDecoder().raw_decode(out.messages[0].content.split("<sp-subagent-task>", 1)[1].lstrip())[0]
    assert frame["context_refs"]["audit_task_context"] == old["context_refs"]["audit_task_context"]
    assert frame["context_refs"]["artifact_bodies"] == old["context_refs"]["artifact_bodies"] and frame["task"] == old["task"]
    facts = frame["context_refs"]["audit_calculation_runs"][0]["code_facts"]
    for name in ["shared_semantic_review_contexts", "common_reference_differences"]:
        s = facts["source_quality_navigation"][name]
        assert s["count"] == 965 and s["records"] == [] and s["shown"] == 0 and s["context_preview_omitted"] and s["full_collection_path"]
    for name in ["reference_source_observations", "material_scope_observations"]:
        assert facts["source_quality_navigation"][name]["records"] == old["context_refs"]["audit_calculation_runs"][0]["code_facts"]["source_quality_navigation"][name]["records"]
    assert out.messages[1] is r.messages[1] and out.messages[1].content == r.messages[1].content
    assert facts["warnings"] == ["OCR缺页"] and stats["old_previews_omitted"] > 0
    note = json.loads(out.messages[2].content.split("\n", 1)[1])
    assert note[0]["source_receipts"] == {"actual_images": [1, 2]}
    assert "context_preview_omitted" not in r.messages[0].content


def test_no_backing_path_preserves_original_evidence():
    old, r = example(False)
    out, _ = prioritize_preloaded_snapshots(r, "a")
    frame = json.JSONDecoder().raw_decode(out.messages[0].content.split("<sp-subagent-task>", 1)[1].lstrip())[0]
    assert frame["context_refs"]["audit_calculation_runs"][0]["code_facts"] == old["context_refs"]["audit_calculation_runs"][0]["code_facts"]


def test_other_action_is_never_changed():
    _, r = example()
    out, stats = prioritize_preloaded_snapshots(r, "other")
    assert out is r and not stats


def test_existing_input_references_skip_instead_of_dangling():
    _, r = example()
    r.messages[2] = HumanMessage("[facts]\n" + json.dumps({"x": {"$sp_input_ref": ["task", "/x"]}}), name="current_code_facts")
    out, stats = prioritize_preloaded_snapshots(r, "a")
    assert out is r and not stats


def test_feature_is_default_off_and_lossless_projection_is_attempted_first():
    from app.experiments.collusion_audit.prompt_references import LosslessFactsNoteMiddleware

    _, r = example()
    baseline = LosslessFactsNoteMiddleware(enabled=True, action_id="a").project(r)
    out = LosslessFactsNoteMiddleware(enabled=True, action_id="a", prioritize_scoped_snapshots=True).project(r)
    assert [m.content for m in out.messages] == [m.content for m in baseline.messages]  # no pressure fallback


def test_pressure_preserves_every_current_tool_body_and_rule():
    from app.experiments.collusion_audit.prompt_references import LosslessFactsNoteMiddleware

    old, r = example()
    r.messages[1] = ToolMessage(json.dumps({"fresh_quote": "新证据正文不可删" * 60000}, ensure_ascii=False), name="audit_read_complete", tool_call_id="actual")
    out = LosslessFactsNoteMiddleware(enabled=True, action_id="a", prioritize_scoped_snapshots=True).project(r)
    assert out.messages[1] is r.messages[1]
    assert "context_preview_omitted" in out.messages[0].content and "完整规则和判断标准" in out.messages[0].content
