import asyncio
import copy
import json

import pytest
from langchain_core.messages import AIMessageChunk, HumanMessage
from langchain_core.outputs import ChatGenerationChunk
from langchain_openai import ChatOpenAI

from app.experiments.collusion_audit.aliyun_probe import require_reporter_stream
from app.experiments.collusion_audit.fact_context import simplify_local_navigation
from app.experiments.collusion_audit.local_vllm import NativeToolVllmChatModel


def test_native_vllm_stream_does_not_take_the_legacy_nonstream_tool_fallback(monkeypatch):
    called = []

    async def stream(self, messages, **kwargs):
        called.append(kwargs)
        yield ChatGenerationChunk(message=AIMessageChunk(content="native"))

    async def forbidden(*args, **kwargs):
        raise AssertionError("legacy nonstream fallback called")

    monkeypatch.setattr(ChatOpenAI, "_astream", stream)
    monkeypatch.setattr(NativeToolVllmChatModel, "_agenerate", forbidden)
    model = NativeToolVllmChatModel(model="synthetic", api_key="EMPTY", streaming=True)

    async def run():
        return [c async for c in model._astream([HumanMessage("synthetic")], tools=[{"type": "function"}])]

    assert asyncio.run(run())[0].text == "native"
    assert called[0]["tools"] == [{"type": "function"}]


def test_navigation_omits_only_recoverable_metadata_and_keeps_evidence():
    overview = {"complete_sentence_pairs": [{"text_a": "共同原句；。），", "text_b": "共同原句；。），", "pages": [7, 9]}]}
    metrics = {"input_channel_coverage": [{"document_id": "d002", "mineru_physical_pages": list(range(1, 1001)), "pdf_pages_without_mineru_chunk_position": [4]}], "actual_count": 12}
    records = [{"quote": "完整证据原文", "physical_pages": [7, 9]}]
    raw = {
        "metrics": metrics,
        "code_facts": {
            "metrics": copy.deepcopy(metrics),
            "source_quality_navigation": {
                "shared_semantic_review_contexts": {
                    "sentence_overview": copy.deepcopy(overview),
                    "source_observation_index": [{"offset": i} for i in range(300)],
                    "full_collection_path": "/mnt/user-data/outputs/contexts.jsonl",
                    "records": records,
                }
            },
        },
        "m01_navigation": {"shared_sentence_overview": overview},
    }
    old = copy.deepcopy(raw)
    out = simplify_local_navigation(raw)
    assert raw == old
    assert out["m01_navigation"]["shared_sentence_overview"] == overview
    scope = out["code_facts"]["source_quality_navigation"]["shared_semantic_review_contexts"]
    assert scope["records"] == records and scope["source_observation_index"] == []
    assert not scope["source_observation_index_complete"]
    assert scope["full_collection_path"].endswith("contexts.jsonl")
    assert scope["sentence_overview"] == {"same_packet_field": "m01_navigation.shared_sentence_overview"}
    cov = out["metrics"]["input_channel_coverage"][0]
    assert "mineru_physical_pages" not in cov and cov["mineru_physical_page_count"] == 1000
    assert cov["pdf_pages_without_mineru_chunk_position"] == [4]
    assert out["metrics"]["actual_count"] == 12


def test_unrecoverable_index_and_nonduplicate_sentence_evidence_are_kept():
    raw = {"code_facts": {"source_quality_navigation": {"x": {"source_observation_index": [{"quote": "原文"}], "sentence_overview": {"quote": "独立原文"}}}}}
    assert simplify_local_navigation(raw) == raw


def test_stream_probe_rejects_a_nonstream_html_success(tmp_path):
    (tmp_path / "probe-report.html").write_text("<!doctype html><html>synthetic</html>")
    with pytest.raises(AssertionError):
        require_reporter_stream(tmp_path)
    root = tmp_path / "reporter-streams/synthetic"
    root.mkdir(parents=True)
    (root / "one.status.json").write_text(json.dumps({"status": "completed", "normal_chars": 100, "thinking_chars": 0, "finish_reason": "tool_calls"}))
    assert require_reporter_stream(tmp_path)[0]["normal_chars"] == 100


def test_index_containing_reference_text_or_business_differences_is_not_metadata():
    row = {"offset": 0, "selected_reference": {"quote": "招标原句必须保留"}, "shared_reference_edits": [{"shared": "我单位", "reference": "投标人"}], "source_excerpt": "投标人的共同异常原文"}
    raw = {
        "code_facts": {
            "source_quality_navigation": {"common_reference_differences": {"source_observation_index": [row], "source_observation_index_complete": True, "full_collection_path": "/mnt/user-data/outputs/full.jsonl", "records": []}}
        }
    }
    out = simplify_local_navigation(raw)
    assert out["code_facts"]["source_quality_navigation"]["common_reference_differences"]["source_observation_index"] == [row]
