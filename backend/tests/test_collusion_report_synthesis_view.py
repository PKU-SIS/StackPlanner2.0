"""Report synthesis must retain decided evidence without replaying raw triage bodies."""

import json
from copy import deepcopy
from types import SimpleNamespace

import pytest
from langchain_core.messages import HumanMessage

from app.experiments.collusion_audit import report_synthesis_view as mod
from app.experiments.collusion_audit.fact_context import CurrentCodeFactsMiddleware


def facts():
    return {
        "rule_id": "M01",
        "audit_run_id": "M01_synthetic_123",
        "metrics": {"candidate_count": 50},
        "general_quality_review": {
            "risk_verdict": None,
            "common_sentence_semantic_review": {
                "total_groups": 50,
                "groups": [
                    {
                        "text_a": "各方均须依法履约。" + str(i),
                        "text_b": "各方均须依法履约。" + str(i),
                        "source_locations": [
                            {"document_id": "d002", "page": 17},
                            {"document_id": "d005", "page": 22},
                        ],
                    }
                    for i in range(12)
                ],
                "model_semantic_review_completed": False,
                "omitted_offsets": [31, 32],
            },
            "competitor_names": [{"quote": "另一企业将提供服务", "page": 18}],
            "reference_scope_review": [{"is_historical_contract": True, "quote": "历史项目采用公开采购"}],
            "common_lexical_review": {
                "observations": [
                    {
                        "observed_form": "心须",
                        "text_a": "心须充分考虑",
                        "text_b": "心须充分考虑",
                        "source_locations": [{"page": 38}, {"page": 40}],
                    }
                ]
            },
        },
        "m01_evidence_previews": [{"text_a": "异常标点。），", "text_b": "异常标点。），"}],
        "warnings": ["未核验部分仍有局限"],
    }


def test_report_view_defers_only_large_unreviewed_body_with_valid_backing(tmp_path):
    f = facts()
    before = deepcopy(f)
    root = tmp_path / "M01_synthetic_123"
    root.mkdir()
    (root / "facts-index.json").write_text(json.dumps(f, ensure_ascii=False))
    (root / "shared_semantic_review_contexts.jsonl").write_text("{}\n")
    v = mod.report_synthesis_facts(f, root, min_chars=1)
    assert f == before
    panel = v["general_quality_review"]
    original = f["general_quality_review"]
    deferred = panel.pop("common_sentence_semantic_review")
    assert panel == {k: val for k, val in original.items() if k != "common_sentence_semantic_review"}
    assert deferred["total_groups"] == 50 and deferred["model_semantic_review_completed"] is False
    assert deferred["groups"]["deferred_record_count"] == 12
    assert deferred["groups"]["source_file"].endswith("/facts-index.json")
    assert deferred["groups"]["not_a_semantic_review"] is True
    assert deferred["omitted_offsets"] == [31, 32]
    assert v["m01_evidence_previews"] == f["m01_evidence_previews"]
    assert v["metrics"] == f["metrics"] and v["warnings"] == f["warnings"]


@pytest.mark.parametrize("missing", ["facts-index.json", "shared_semantic_review_contexts.jsonl"])
def test_no_deferred_body_without_both_real_source_files(tmp_path, missing):
    f = facts()
    root = tmp_path / f["audit_run_id"]
    root.mkdir()
    (root / "facts-index.json").write_text(json.dumps(f, ensure_ascii=False))
    (root / "shared_semantic_review_contexts.jsonl").write_text("{}")
    (root / missing).unlink()
    assert mod.report_synthesis_facts(f, root, min_chars=1) == f


def test_small_source_view_unchanged(tmp_path):
    f = facts()
    root = tmp_path / f["audit_run_id"]
    root.mkdir()
    (root / "facts-index.json").write_text(json.dumps(f, ensure_ascii=False))
    (root / "shared_semantic_review_contexts.jsonl").write_text("{}")
    assert mod.report_synthesis_facts(f, root, min_chars=100000) == f


def test_nonsemantic_price_and_identity_facts_unchanged(tmp_path):
    f = {
        "rule_id": "M13",
        "discount_quotes": [{"discount_percent": "70.00", "reference_amount_is_bid": False}],
        "comparison_scope": {"lots": ["1"]},
    }
    assert mod.report_synthesis_facts(f, tmp_path, min_chars=1) == f


def test_wrong_backing_run_or_changed_source_cannot_be_deferred(tmp_path):
    f = facts()
    root = tmp_path / f["audit_run_id"]
    root.mkdir()
    (root / "shared_semantic_review_contexts.jsonl").write_text("{}")
    altered = deepcopy(f)
    altered["general_quality_review"]["common_sentence_semantic_review"]["groups"][0]["text_a"] = "另一份事实"
    (root / "facts-index.json").write_text(json.dumps(altered, ensure_ascii=False))
    assert mod.report_synthesis_facts(f, root, min_chars=1) == f


def test_unrelated_result_root_cannot_replace_source(tmp_path):
    f = facts()
    (tmp_path / "facts-index.json").write_text(json.dumps(f, ensure_ascii=False))
    (tmp_path / "shared_semantic_review_contexts.jsonl").write_text("{}")
    assert mod.report_synthesis_facts(f, tmp_path, min_chars=1) == f


@pytest.mark.parametrize("enabled, protected", [(False, False), (True, False), (True, True)])
def test_actual_middleware_is_opt_in_and_keeps_prior_stage_evidence(tmp_path, enabled, protected):
    f = facts()
    f["findings"] = []
    for group in f["general_quality_review"]["common_sentence_semantic_review"]["groups"]:
        group["text_a"] = "完整候选原文。" * 1000
        group["text_b"] = "完整候选原文。" * 1000
    root = tmp_path / f["audit_run_id"]
    root.mkdir()
    (root / "facts-index.json").write_text(json.dumps(f, ensure_ascii=False))
    (root / "shared_semantic_review_contexts.jsonl").write_text("{}")
    original = deepcopy(f)
    adapter = SimpleNamespace(
        fact_indexes={f["audit_run_id"]: f},
        general_quality=False,
        ocr_receipts=None,
        trace=None,
        result_root=lambda rid: root,
    )
    messages = [HumanMessage(content="完整审核规则与上一阶段已核验的共同错字证据和反证，不得删减。")]
    if protected:
        messages.append(HumanMessage(content='{"$sp_input_ref":["note","/0/code_facts/general_quality_review/common_sentence_semantic_review/groups/0/text_a"]}'))
    req = SimpleNamespace(messages=messages, override=lambda **kw: SimpleNamespace(**kw))
    args = {"report_synthesis_view": True} if enabled else {}
    out = CurrentCodeFactsMiddleware(adapter, **args).project(req)
    assert out.messages[0] is messages[0] and len(out.messages) == len(messages) + 1
    content = json.loads(out.messages[-1].content.split("\n", 1)[1])
    result = next(x["code_facts"] for x in content if "code_facts" in x)
    groups = result["general_quality_review"]["common_sentence_semantic_review"]["groups"]
    assert isinstance(groups, dict if enabled and not protected else list)
    assert result["general_quality_review"]["common_lexical_review"] == f["general_quality_review"]["common_lexical_review"]
    assert result["general_quality_review"]["reference_scope_review"] == f["general_quality_review"]["reference_scope_review"]
    assert f == original
