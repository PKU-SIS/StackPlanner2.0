"""Local self-reference transitions must be source-addressed, not guessed identities."""

from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture(autouse=True)
def vendor(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "vendor/bid_audit_tools"))


def examine(monkeypatch, texts, tender=None, rounds=None):
    from bid_audit import subject_drift

    docs = [{"id": str(i), "bidder": str(i), "round": (rounds or ["1"] * len(texts))[i], "lot": "1"} for i in range(len(texts))]
    refs = [{"id": "t", "bidder": "public", "round": "1", "lot": "1"}] if tender else []
    source = {str(i): text for i, text in enumerate(texts)}
    if tender:
        source["t"] = tender

    def blocks(ctx, doc):
        parts = source[doc["id"]] if isinstance(source[doc["id"]], list) else [source[doc["id"]]]
        for page, part in enumerate(parts, 1):
            for channel in ["original_text", "ragflow_mineru"]:
                yield {"text": part, "raw": part, "page": page, "physical_pages": [page], "chunk_ids": ["chunk-" + str(page)] if channel != "original_text" else [], "positions": [], "source_channel": channel}

    monkeypatch.setattr(subject_drift, "blocks", blocks)
    ctx = SimpleNamespace(documents=lambda *roles: docs if roles == ("bid",) else refs, evidence=lambda doc, page, quote, **kw: {"document_id": doc["id"], "page": page, "quote": quote, **kw})
    return subject_drift.audit(ctx)


BASE = "1.我司确认材料真实。\n2.本公司承诺按约完成交付；\n3.我司承担相应责任。"


def test_subject_and_terminal_joint_drift_is_shared_with_full_local_context(monkeypatch):
    result = examine(monkeypatch, [BASE, BASE])
    assert len(result["subject_drift_findings"]) == 1
    f = result["subject_drift_findings"][0]
    assert f["bidder_count"] == 2 and f["risk_verdict"] is None
    assert len(result["subject_drift_observations"]) == 2
    row = result["subject_drift_observations"][0]
    assert row["subject_transition"] == ["我司", "本公司", "我司"]
    assert row["terminal_transition"] == ["。", "；", "。"]
    assert len(row["evidence"]) == 6
    assert row["reference_status"] == "no_matching_local_reference"


def test_consistent_style_and_normal_actor_objects_are_not_drift(monkeypatch):
    text = "1.我司负责安装。\n2.我司为本单位工作人员投保。\n3.我司负责维护。"
    assert examine(monkeypatch, [text, text])["subject_drift_observations"] == []


def test_single_bidder_and_different_rounds_are_not_shared(monkeypatch):
    assert examine(monkeypatch, [BASE])["subject_drift_findings"] == []
    assert len(examine(monkeypatch, [BASE])["subject_drift_observations"]) == 1
    assert examine(monkeypatch, [BASE, BASE], rounds=["1", "2"])["subject_drift_findings"] == []


def test_real_local_template_transition_is_retained_with_source_not_private_origin(monkeypatch):
    result = examine(monkeypatch, [BASE, BASE], tender=BASE)
    assert result["subject_drift_findings"][0]["source_origin_status"] == "matched_local_reference"
    assert all(r["reference_matches"][0]["evidence"] for r in result["subject_drift_observations"])


def test_same_words_elsewhere_do_not_exclude_this_local_pattern(monkeypatch):
    tender = "1.本公司承诺按约完成交付。\n2.本公司提供服务。\n3.本公司接受监督。"
    row = examine(monkeypatch, [BASE, BASE], tender=tender)["subject_drift_observations"][0]
    assert row["reference_status"] == "no_matching_local_reference"


def test_cross_page_return_to_original_subject_is_located(monkeypatch):
    split = ["1.我司确认材料真实。\n2.本公司承诺按约完成交付；\n平台页脚 2026-01-02", "平台页眉\n3.我司承担相应责任。"]
    row = examine(monkeypatch, [split, split])["subject_drift_observations"][0]
    assert {e["page"] for e in row["evidence"]} == {1, 2}
    assert "平台页脚" not in row["focal_clause"]


def test_separate_lists_and_non_equivalent_obligations_are_not_conflated(monkeypatch):
    a = BASE
    b = BASE.replace("承诺按约完成交付", "拒绝所有产品交付义务")
    assert examine(monkeypatch, [a, b])["subject_drift_findings"] == []
    reset = "1.我司确认材料真实。\n2.本公司承诺按约完成交付；\n1.我司承担相应责任。"
    assert examine(monkeypatch, [reset, reset])["subject_drift_observations"] == []


def test_inline_html_does_not_destroy_numbering_or_create_extra_punctuation(monkeypatch):
    text = "<p>1.我司确认材料真实。</p><p>2.<b>本公司</b>承诺按约完成交付；</p><p>3.我司承担相应责任。</p>"
    row = examine(monkeypatch, [text, text])["subject_drift_observations"][0]
    assert row["subject_transition"] == ["我司", "本公司", "我司"]
    assert row["terminal_transition"] == ["。", "；", "。"]
