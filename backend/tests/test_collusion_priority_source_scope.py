import copy
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def vendor(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "vendor/bid_audit_tools"))


def test_contract_comparison_not_presented_as_current_tender_rewrite():
    from bid_audit.quality_signals import annotate_reference_scope

    row = {
        "kind": "shared_reference_change_for_review",
        "match_mode": "shared_reference_change",
        "text_a": "合同经双方代表盖章生效。",
        "text_b": "合同经双方代表盖章生效。",
        "selected_reference_comparison": {"quote": "本次合同应签字盖章。"},
        "endpoint_material_contexts": [
            {"document_id": "a", "section_lineage": {"material_role": "contract_attachment_identity", "anchor_page": 2, "anchor_quote": "甲方：南湖图书馆；项目：2023年服务合同", "current_procurement_scope_verified": False}}
        ],
    }
    original = copy.deepcopy(row)
    got = annotate_reference_scope(row)
    assert got["kind"] == "contract_clause_wording_observation"
    assert got["current_tender_rewrite_verified"] is False
    assert got["text_a"] == original["text_a"] and got["endpoint_material_contexts"] == original["endpoint_material_contexts"]
    assert row == original
    assert got["selected_reference_comparison"]["current_procurement_correspondence_verified"] is False


def test_unknown_or_current_response_heading_not_auto_historical_exclusion():
    from bid_audit.quality_signals import annotate_reference_scope

    for role in ["unresolved", "current_response_heading"]:
        row = {"kind": "shared_reference_change_for_review", "match_mode": "shared_reference_change", "endpoint_material_contexts": [{"section_lineage": {"material_role": role}}]}
        got = annotate_reference_scope(row)
        assert got["kind"] == row["kind"] and got["current_tender_rewrite_verified"] is False
        assert not got.get("automatically_excluded_from_cross_bid_review", False)


def test_shared_change_card_keeps_contract_identity_and_separates_different_scopes():
    from app.experiments.collusion_audit.review_quality import decision_source_card

    edits = [{"shared": "盖章", "reference": "签字盖章"}]
    rows = [
        {
            "offset": 0,
            "shared_reference_edits": edits,
            "document_ids": ["a", "b"],
            "scope_comparison_status": "contract_attachment_not_verified_as_current_response",
            "sources": [{"document_id": "a", "section_lineage": {"material_role": "contract_attachment_identity", "anchor_page": 2, "anchor_quote": "甲方：南湖图书馆；项目：2023年服务合同"}}],
        },
        {"offset": 1, "shared_reference_edits": edits, "document_ids": ["c", "d"], "scope_comparison_status": "scope_and_clause_correspondence_require_review"},
    ]
    card = decision_source_card({"common_reference_differences": {"source_observation_index": rows}})
    assert len(card) == 2
    history = next(r for r in card if r["scope_comparison_status"].startswith("contract"))
    assert "南湖图书馆" in str(history["endpoint_source_scopes"])
    assert "不能" in history["note"] and history["reference_correspondence_verified"] is False
