"""Passage-level source provenance must survive ordinary M01 previews."""

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def vendor(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "vendor/bid_audit_tools"))


def b(text, page):
    return {"text": text, "raw": text, "page": page, "physical_pages": [page], "source_channel": "original_text"}


def party(client, supplier):
    return f"<table><tr><td>甲方</td><td>{client}</td><td>乙方</td><td>{supplier}</td></tr></table>"


def data(client_b="共同客户"):
    candidate = {"document_a": "a", "document_b": "b", "text_a": "双方验收后依合同支付。", "text_b": "双方验收后依合同支付。", "evidence": [{"document_id": "a", "page": 9}, {"document_id": "b", "page": 17}]}
    sources = {"a": [b(party("共同客户", "供应商甲"), 3), b("双方验收后依合同支付。", 9)], "b": [b(party(client_b, "供应商乙"), 12), b("双方验收后依合同支付。", 17)]}
    return candidate, sources


def test_common_customer_is_bound_to_contract_body_without_private_origin_verdict():
    from bid_audit.quality_signals import source_identity_contexts

    candidate, sources = data()
    rows, relation = source_identity_contexts(candidate, sources)
    assert [r["anchor_physical_page"] for r in rows] == [3, 12]
    assert rows[0]["literal_contract_party_cells"] == {"甲方": "共同客户", "乙方": "供应商甲"}
    assert relation["same_contract_customer_observed"] is True and relation["risk_verdict"] is None
    assert all(r["current_procurement_scope_verified"] is False for r in rows)


def test_different_or_unknown_customer_is_not_turned_into_shared_customer():
    from bid_audit.quality_signals import source_identity_contexts

    candidate, sources = data("不同客户")
    assert source_identity_contexts(candidate, sources)[1]["same_contract_customer_observed"] is False
    sources["b"] = [b("正文尚未定位合同身份。", 17)]
    assert source_identity_contexts(candidate, sources)[1]["same_contract_customer_observed"] is None


def test_response_boundary_does_not_inherit_previous_contract_parties():
    from bid_audit.quality_signals import source_identity_contexts

    candidate, sources = data()
    sources["a"].insert(1, b("十七、《商务条件响应表》（无偏离）", 8))
    row = source_identity_contexts(candidate, sources)[0][0]
    assert row["material_role"] == "current_response_heading"
    assert not row["literal_contract_party_cells"]


def test_source_identity_is_in_the_bounded_m01_evidence_preview():
    from app.experiments.collusion_audit.m01_delivery import evidence_preview

    identity = [{"document_id": "a", "material_role": "contract_attachment_identity", "anchor_physical_page": 3, "literal_contract_party_cells": {"甲方": "共同客户", "乙方": "供应商甲"}}]
    preview = evidence_preview({"text_a": "完整原句甲", "text_b": "完整原句乙", "source_identity_contexts": identity, "source_identity_relation": {"same_contract_customer_observed": True, "risk_verdict": None}}, {})
    assert preview["source_identity_contexts"] == identity
    assert preview["source_identity_relation"]["risk_verdict"] is None
    assert preview["text_a"] == "完整原句甲"


def test_control_facts_preview_keeps_source_identity():
    from app.experiments.collusion_audit.fact_index import compact_facts

    identity = [{"document_id": "a", "material_role": "contract_attachment_identity", "anchor_physical_page": 3}]
    result = compact_facts({"rule_id": "M01", "findings": [{"offset": 0, "source_identity_contexts": identity, "source_identity_relation": {"same_contract_customer_observed": True}}]})
    assert result["m01_evidence_previews"][0]["source_identity_contexts"] == identity


def test_statistics_prompt_distinguishes_gcd_from_lcm_and_equal_spacing():
    from app.experiments.collusion_audit.quality_guidance import guidance

    text = guidance("M13")
    assert "最大公约数" in text and "最小公倍数" in text and "相邻价差全部相等" in text
