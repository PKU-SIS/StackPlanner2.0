import json
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def vendor(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "vendor/bid_audit_tools"))


def row(doc, text, response=None, item="3", **extra):
    return {
        "document_id": doc,
        "bidder": doc,
        "round": "1",
        "lot": "1",
        "section": "商务条件",
        "table_family": "business",
        "item_no": item,
        "requirement": text,
        "response": response or text,
        "evidence": [{"document_id": doc, "quote": response or text, "page": 2}],
        **extra,
    }


def test_header_columns_take_precedence_over_a_response_equal_to_deviation_word():
    from bid_audit.enhanced_tables import parse_grid

    rows, _ = parse_grid([["序号", "采购文件规定", "投标文件响应", "偏离说明"], ["1", "服务人员不少于十二名", "满足", "无偏离"]])
    assert rows[0]["requirement"] == "服务人员不少于十二名"
    assert rows[0]["response"] == "满足"
    assert rows[0]["declared_deviation"] == "无偏离"
    assert rows[0]["column_inference"] == "header"


def test_body_mentions_of_both_column_names_are_not_new_headers():
    from bid_audit.enhanced_tables import parse_grid

    text = "采购文件规定和投标文件响应应当逐项进行真实的履约核实"
    rows, _ = parse_grid([["序号", "采购文件规定", "投标文件响应", "偏离说明"], ["1", text, "逐项进行真实的履约核实", "无偏离"]])
    assert len(rows) == 1 and rows[0]["requirement"] == text


def test_one_sided_field_label_stays_in_original_review_pair():
    from bid_audit.enhanced_tables import review_alignment_pairs

    a = row("a", "付款要求：合同验收并审核发票后按约定支付全部服务费用。")
    b = row("b", "合同验收并审核发票后按约定支付全部服务费用。")
    pairs = review_alignment_pairs([a, b])
    assert len(pairs) == 1
    assert pairs[0]["requirement_a"] == a["requirement"]
    assert pairs[0]["requirement_b"] == b["requirement"]
    assert pairs[0]["alignment_confirmed"] is False and pairs[0]["risk_verdict"] is None
    assert len(pairs[0]["evidence"]) == 2
    assert pairs[0]["response_a"] == a["response"]


@pytest.mark.parametrize("change", [{"round": "2"}, {"lot": "2"}, {"bidder": "a"}, {"section": "另一设备"}, {"table_family": "technical"}])
def test_review_pairs_keep_scope_boundaries(change):
    from bid_audit.enhanced_tables import review_alignment_pairs

    a = row("a", "付款要求：合同验收并审核发票后按约定支付全部服务费用。")
    b = row("b", "合同验收并审核发票后按约定支付全部服务费用。", **change)
    assert review_alignment_pairs([a, b]) == []


def test_short_common_responses_and_matching_ordinals_do_not_establish_pair():
    from bid_audit.enhanced_tables import review_alignment_pairs

    assert not review_alignment_pairs([row("a", "验收要求：详见附件"), row("b", "详见附件")])
    assert not review_alignment_pairs([row("a", "设备维护每月一次并详细记录所有设备运行状态。"), row("b", "园区安保每日巡查并及时记录发现的各类消防隐患。")])


def test_numeric_change_is_a_disclosed_unconfirmed_pair_not_an_identity():
    from bid_audit.enhanced_tables import review_alignment_pairs

    a = row("a", "合同验收后至少十二个月内持续提供现场维护及备件更换服务。")
    b = row("b", "合同验收后至少二十四个月内持续提供现场维护及备件更换服务。")
    pair = review_alignment_pairs([a, b])[0]
    assert not pair["alignment_confirmed"]
    assert pair["requirement_a"] != pair["requirement_b"]
    assert pair["risk_verdict"] is None


def test_already_exact_pairs_are_not_duplicated_in_review_collection():
    from bid_audit.enhanced_tables import review_alignment_pairs

    t = "合同验收并审核发票后按约定支付全部服务费用。"
    assert review_alignment_pairs([row("a", t), row("b", t)]) == []


def test_literal_newline_artifact_is_only_an_alignment_aid():
    from bid_audit.enhanced_tables import review_alignment_pairs

    a = row("a", "付款要求：合同验收并审核发票后\\n按约定支付全部服务费用。")
    b = row("b", "合同验收并审核发票后按约定支付全部服务费用。")
    p = review_alignment_pairs([a, b])[0]
    assert "\\n" in p["requirement_a"] and not p["alignment_confirmed"]


def test_secondary_ocr_failure_is_visible_only_in_quality_context(tmp_path):
    from app.experiments.collusion_audit.knowledge import KnowledgeStore

    state = {"ready": True, "documents": {"a": {"dataset_id": "only-a", "progress_msg": "[MinerU] Parsed 10 blocks.\n[MinerU] PaddleOCR-VL table enhance skipped: Read timed out. (read timeout=1800)"}}}
    (tmp_path / "index.json").write_text(json.dumps(state))
    current = KnowledgeStore(tmp_path, general_quality=True).context(logical_ids_only=True)["documents"]["a"]
    assert current["parser_notices"][0]["kind"] == "supplemental_table_ocr_incomplete"
    assert "progress_msg" not in current
    assert "parser_notices" not in KnowledgeStore(tmp_path).context()["documents"]["a"]


def test_no_secondary_ocr_work_is_not_an_enhancement_failure(tmp_path):
    from app.experiments.collusion_audit.knowledge import KnowledgeStore

    (tmp_path / "index.json").write_text(json.dumps({"ready": True, "documents": {"a": {"dataset_id": "only-a", "progress_msg": "Router: no pages need Paddle, skipping"}}}))
    assert "parser_notices" not in KnowledgeStore(tmp_path, general_quality=True).context()["documents"]["a"]


def test_column_cautions_retain_suspicious_supplier_voice_without_changing_text():
    from app.experiments.collusion_audit.review_quality import response_column_cautions

    source = row("a", "我司承诺完全响应本项目的履约要求", response="不收取")
    observed = response_column_cautions([source])
    assert len(observed) == 1
    assert observed[0]["requirement"] == source["requirement"]
    assert observed[0]["response"] == source["response"]
    assert observed[0]["risk_verdict"] is None
    assert "alignment_warnings" not in source


def test_geometry_nonordinal_item_is_reviewed_not_silently_treated_as_a_clause():
    from app.experiments.collusion_audit.review_quality import response_column_cautions

    noisy = row("a", "为服务对象提供更优质的服务", item="为您", column_inference="original_pdf_header_geometry")
    ordinary = row("b", "按约定履行全部服务义务并保存真实履约记录", item="3")
    observed = response_column_cautions([noisy, ordinary])
    assert len(observed) == 1 and observed[0]["response_inventory_offset"] == 0
    assert observed[0]["risk_verdict"] is None
