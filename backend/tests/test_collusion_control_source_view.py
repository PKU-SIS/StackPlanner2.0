import copy
import json
from types import SimpleNamespace

from langchain_core.messages import HumanMessage

from app.experiments.collusion_audit.fact_context import CurrentCodeFactsMiddleware, bounded_control_facts


def raw_facts():
    return {
        "audit_run_id": "r",
        "rule_id": "M07",
        "code_status": "partial",
        "metrics": {"actual_count": 341, "input_channel_coverage": [{"document_id": "d002", "mineru_physical_pages": list(range(1, 2000)), "pdf_pages_without_mineru_chunk_position": [5]}]},
        "collections": {},
        "findings": [],
        "source_quality_navigation": {
            "shared_semantic_review_contexts": {
                "count": 341,
                "shown": 285,
                "sentence_overview": {"complete_sentence_pairs": [{"text_a": "完整原句甲", "text_b": "完整原句乙"}] * 285},
                "source_observation_index": [{"offset": i} for i in range(341)],
                "records": [{"quote": "完整示例甲", "page": 7}, {"quote": "完整示例乙", "page": 9}],
                "full_collection_path": "/mnt/user-data/outputs/all.jsonl",
            }
        },
    }


def test_control_projection_keeps_counts_complete_examples_and_source_paths():
    raw = raw_facts()
    before = copy.deepcopy(raw)
    out = bounded_control_facts(raw)
    assert raw == before
    view = out["source_quality_navigation"]["shared_semantic_review_contexts"]
    assert view["count"] == 341 and view["records"] == before["source_quality_navigation"]["shared_semantic_review_contexts"]["records"]
    assert "sentence_overview" not in view and "source_observation_index" not in view
    assert view["full_collection_path"].endswith("all.jsonl")
    assert view["preview_is_not_complete_review"] is True
    assert out["metrics"]["actual_count"] == 341
    assert out["metrics"]["input_channel_coverage"][0]["pdf_pages_without_mineru_chunk_position"] == [5]
    assert len(json.dumps(out, ensure_ascii=False)) < len(json.dumps(raw, ensure_ascii=False)) / 2


def test_without_recoverable_source_path_the_source_body_is_not_omitted():
    raw = raw_facts()
    scope = raw["source_quality_navigation"]["shared_semantic_review_contexts"]
    scope.pop("full_collection_path")
    assert bounded_control_facts(raw)["source_quality_navigation"]["shared_semantic_review_contexts"] == scope


class Request:
    def __init__(self):
        self.messages = [HumanMessage("native task")]

    def override(self, **kw):
        return SimpleNamespace(**kw)


def test_analyst_receives_the_unchanged_full_source_view():
    index = raw_facts()
    before = copy.deepcopy(index)
    adapter = SimpleNamespace(fact_indexes={"r": index}, general_quality=True, ocr_receipts=None)
    analyst = CurrentCodeFactsMiddleware(adapter, reuse_tool_facts=True).project(Request())
    control = CurrentCodeFactsMiddleware(adapter, reuse_tool_facts=True, compact_control_navigation=True).project(Request())
    a = json.loads(analyst.messages[-1].content.split("\n", 1)[1])
    c = json.loads(control.messages[-1].content.split("\n", 1)[1])
    af = next(row["code_facts"] for row in a if "code_facts" in row)
    cf = next(row["code_facts"] for row in c if "code_facts" in row)
    assert af["source_quality_navigation"]["shared_semantic_review_contexts"]["sentence_overview"] == before["source_quality_navigation"]["shared_semantic_review_contexts"]["sentence_overview"]
    assert "sentence_overview" not in cf["source_quality_navigation"]["shared_semantic_review_contexts"]
    assert adapter.fact_indexes["r"] == before
