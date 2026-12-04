"""General provenance, literal anomaly and deterministic arithmetic regressions."""

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def vendor(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "vendor/bid_audit_tools"))


def block(text, page):
    return {"text": text, "raw": text, "page": page, "physical_pages": [page], "chunk_ids": [], "source_channel": "original_text"}


def test_contract_cover_is_traced_beyond_same_page_and_stops_at_new_response():
    from bid_audit.quality_signals import material_lineage

    rows = [block("历史业绩\n物业服务采购合同\n合同编号：OLD-2024-019\n甲方：甲医院\n乙方：乙服务有限公司", 2), block("本合同经委托人盖章即生效。", 9), block("第十部分 技术和服务要求响应表\n我司完全响应。", 12)]
    got = material_lineage(rows, {"page": 9})
    assert got["anchor_page"] == 2 and "甲医院" in got["anchor_quote"]
    assert got["current_procurement_scope_verified"] is False
    assert material_lineage(rows, {"page": 12})["material_role"] == "current_response_heading"


def test_shared_syntactic_word_boundaries_are_not_typing_errors():
    from bid_audit.quality_signals import repeated_literal

    assert not repeated_literal("消防大检查，检查设备。", "检查检查")
    assert not repeated_literal("进行一次检查。检查班组。", "检查检查")
    assert repeated_literal("完成施肥施肥穴处理。", "施肥施肥")


def test_project_local_aliases_and_ambiguous_brands():
    from bid_audit.quality_signals import bidder_aliases

    rows = [{"id": "a", "bidder": "广州市松柏物业管理有限公司"}, {"id": "b", "bidder": "深圳市瑞和物业服务有限公司"}]
    aliases = bidder_aliases(rows)
    assert aliases["松柏物业"] == ["广州市松柏物业管理有限公司"]
    assert "管理" not in aliases
    rows.append({"id": "c", "bidder": "佛山市松柏物业有限公司"})
    assert len(bidder_aliases(rows)["松柏物业"]) == 2


def test_competitor_actions_and_former_employment_are_distinguished():
    from bid_audit.quality_signals import name_residuals

    docs = [{"id": "a", "bidder": "广州市松柏物业管理有限公司", "round": "1", "lot": "1"}, {"id": "b", "bidder": "深圳市瑞和物业服务有限公司", "round": "1", "lot": "1"}]
    bs = {"a": [block("我司按规定提供服务。", 1)], "b": [block("松柏物业将使用专业设备提供服务。", 5), block("个人工作履历：曾于2020年在松柏物业任职。", 9)]}
    out = name_residuals(docs, bs)
    assert {x["context_role"] for x in out} == {"other_bidder_as_execution_subject", "past_employment_or_relationship"}
    assert all(x["risk_verdict"] is None for x in out)
    assert out[0]["evidence"][0]["page"] == 5


def test_ambiguous_alias_and_other_lot_do_not_become_confirmed_competitor():
    from bid_audit.quality_signals import name_residuals

    docs = [{"id": "a", "bidder": "甲市松柏物业有限公司", "round": "1", "lot": "1"}, {"id": "b", "bidder": "乙市松柏物业有限公司", "round": "1", "lot": "1"}, {"id": "c", "bidder": "丙市瑞和物业有限公司", "round": "1", "lot": "2"}]
    assert not name_residuals(docs, {"a": [], "b": [], "c": [block("松柏物业将使用设备。", 1)]})


def test_decimal_budget_gap_has_unit_and_formula_no_float_drift():
    from bid_audit.quality_signals import price_calculations

    out = price_calculations([{"bidder": "甲", "total_yuan": "9661680.00"}, {"bidder": "乙", "total_yuan": "9691200.00"}], [{"amount_yuan": "9720000.00", "kind": "budget", "document_id": "t", "physical_pages": [2]}])
    assert out["pairwise"][0]["gap_yuan"] == "29520.00"
    a = next(x for x in out["budget_comparisons"] if x["bidder"] == "甲")
    assert a["difference_yuan"] == "58320.00" and a["gap_percent"] == "0.600000"
    assert out["report_table_html"].startswith("<table")


def test_budget_scalar_requires_explicit_total_and_currency_not_item_cap():
    from bid_audit.quality_signals import total_budget_sources

    rows = [block("采购包预算金额：9,720,000.00元", 2), block("单价最高限价4250元/人月", 6), block("合同编号2026-003，报价不得超过预算", 8)]
    out = total_budget_sources(rows, "t")
    assert len(out) == 1 and out[0]["amount_yuan"] == "9720000.00"


def test_semantic_review_keeps_identical_mistakes_without_verdict_or_dictionary():
    from bid_audit.quality_signals import semantic_focus

    shared = [
        {
            "text_a": "设备维护方案需要联系前后段落进行语义核查，不可只检查字符替换。",
            "text_b": "设备维护方案需要联系前后段落进行语义核查，不可只检查字符替换。",
            "evidence": [{"document_id": "a", "quote": "完整原句", "physical_pages": [3]}, {"document_id": "b", "quote": "完整原句", "physical_pages": [8]}],
        }
    ]
    out = semantic_focus(shared)
    assert out["total_groups"] == 1 and out["groups"][0]["text_a"] == shared[0]["text_a"]
    assert out["model_semantic_review_completed"] is False
    assert out["groups"][0]["risk_verdict"] is None


def test_control_projection_does_not_remove_scoped_evidence_or_mutate_input():
    from app.experiments.collusion_audit.fact_context import bounded_control_facts

    facts = {
        "audit_run_id": "x",
        "general_quality_review": {"common_sentence_semantic_review": {"total_groups": 2, "groups": [{"text_a": "完整原句", "text_b": "完整原句"}]}, "competitor_names": [{"source_quotes": [{"quote": "另一主体将提供服务。"}]}]},
    }
    bounded = bounded_control_facts(facts)
    assert "groups" not in bounded["general_quality_review"]["common_sentence_semantic_review"]
    assert facts["general_quality_review"]["common_sentence_semantic_review"]["groups"][0]["text_a"] == "完整原句"
    assert bounded["general_quality_review"]["competitor_names"][0]["source_quotes"][0]["quote"] == "另一主体将提供服务。"


def test_catalogue_is_not_a_current_response_boundary_and_signed_cover_is_recognized():
    from bid_audit.quality_signals import material_lineage

    rows = [block("目录\n第十七部分 技术和服务要求响应表....249", 1), block("甲方：甲医院\n乙方：乙公司\n根据2023年项目采购结果，签订本合同，双方共同遵守。", 3), block("所有管理和服务人员须文明服务。", 11)]
    got = material_lineage(rows, {"page": 11})
    assert got["material_role"] == "contract_attachment_identity"
    assert got["anchor_page"] == 3


def test_semantic_source_projection_keeps_literal_text_and_every_document_page_without_repeated_ids():
    from app.experiments.collusion_audit.fact_index import compact_facts

    locations = [
        {"document_id": "a", "bidder": "甲公司", "page": 7, "physical_pages": [7], "evidence_id": "E1", "chunk_ids": ["c1"], "source_channel": "original_text"},
        {"document_id": "a", "bidder": "甲公司", "page": None, "physical_pages": [7, 8], "evidence_id": "E2", "chunk_ids": ["c2"], "source_channel": "ragflow_mineru"},
        {"document_id": "b", "bidder": "乙公司", "page": 11, "physical_pages": [11], "evidence_id": "E3", "chunk_ids": [], "source_channel": "original_text"},
    ]
    group = {"offset": 0, "text_a": "共同正文不裁剪。", "text_b": "共同正文不裁剪。", "source_locations": locations * 20}
    index = {"rule_id": "M07", "findings": [], "general_quality_review": {"common_sentence_semantic_review": {"groups": [group]}}}
    result = compact_facts(index)
    got = result["general_quality_review"]["common_sentence_semantic_review"]["groups"][0]
    assert got["text_a"] == group["text_a"] and got["text_b"] == group["text_b"]
    assert len(got["source_locations"]) == 2
    assert got["source_locations"][0]["physical_pages"] == [7, 8]
    assert got["source_locations"][1]["physical_pages"] == [11]
    assert got["source_locations"][0]["source_channels"] == ["original_text", "ragflow_mineru"]
    assert len(index["general_quality_review"]["common_sentence_semantic_review"]["groups"][0]["source_locations"]) == 60
    assert "source_navigation_scope" in result["general_quality_review"]["common_sentence_semantic_review"]


def test_repeated_medium_length_sources_are_shared_without_changing_a_single_character():
    from app.experiments.collusion_audit.fact_context import expand_repeated_source_text, pack_repeated_source_text

    text = "这是必须逐字保留的共同原句及其原始标点。" * 10
    packet = {"sources": [{"text_a": text, "text_b": text} for _ in range(15)]}
    packed = pack_repeated_source_text(packet)
    assert "_source_text_transport" in packed
    assert expand_repeated_source_text(packed) == packet


def test_general_quality_defers_navigation_previews_but_keeps_complete_core_sentences_and_paths():
    from app.experiments.collusion_audit.fact_context import simplify_local_navigation
    from app.experiments.collusion_audit.fact_index import compact_facts

    panel = {"version": "general-quality-v2", "common_sentence_semantic_review": {"groups": [{"text_a": "完整共同正文甲。", "text_b": "完整共同正文乙。", "source_locations": []}]}}
    nav = {
        "candidate_count": 80,
        "candidate_index_path": "/full/index.json",
        "candidate_previews": [{"text_a": "可按路径补读的预览"}],
        "preview_count": 1,
        "supplementary_collections": {"extra": {"count": 90, "full_collection_path": "/full/extra.jsonl", "records": [{"text": "额外预览"}], "shown": 1}},
    }
    source = {"shared_semantic_review_contexts": {"count": 20, "full_collection_path": "/full/shared.jsonl", "records": [{"text": "旧视图"}], "shown": 1}}
    index = {"rule_id": "M07", "findings": [], "general_quality_review": panel, "source_quality_navigation": source, "result_navigation": nav}
    facts = compact_facts(index)
    assert facts["general_quality_review"]["common_sentence_semantic_review"]["groups"][0]["text_a"] == "完整共同正文甲。"
    assert facts["source_quality_navigation"]["shared_semantic_review_contexts"]["full_collection_path"] == "/full/shared.jsonl"
    assert facts["source_quality_navigation"]["shared_semantic_review_contexts"]["shown"] == 0
    projected = simplify_local_navigation({"rule_id": "M07", "code_facts": facts, "result_navigation": nav})
    assert projected["result_navigation"]["candidate_previews"] == []
    assert projected["result_navigation"]["candidate_count"] == 80
    assert projected["result_navigation"]["supplementary_collections"]["extra"]["full_collection_path"] == "/full/extra.jsonl"
    assert projected["_deferred_navigation_previews"]["not_a_full_semantic_review"] is True
    assert len(index["result_navigation"]["candidate_previews"]) == 1
    assert index["source_quality_navigation"]["shared_semantic_review_contexts"]["shown"] == 1
