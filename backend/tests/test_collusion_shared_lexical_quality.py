import copy
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def vendor(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "vendor/bid_audit_tools"))
    global lexical_hypotheses
    from bid_audit.shared_lexical_quality import lexical_hypotheses


VOCAB = {"遵守": 10000, "员工": 1000, "全体": 1000, "劳动": 1000, "纪律": 1000, "必须": 10000, "规定": 500, "清掏": 500, "水沟": 1000, "消防": 1000, "结合": 500, "防消": 1000}


def source(doc, text, page=1, channel="original_text"):
    return {"document_id": doc, "text": text, "physical_pages": [page], "page": page, "source_channel": channel}


def example(word="遵首"):
    text = "全体员工必须" + word + "劳动纪律。"
    row = {"document_a": "a", "document_b": "b", "round": "1", "lot": "1", "text_a": text, "text_b": text, "evidence": [source("a", text), source("b", text)]}
    blocks = {doc: [source(doc, "全体员工必须遵守劳动纪律。" * 70), source(doc, text)] for doc in ["a", "b"]}
    return row, blocks


def test_literal_shared_spelling_generates_question_not_risk_or_correction():
    row, blocks = example()
    old = copy.deepcopy(row)
    got = lexical_hypotheses([row], blocks, VOCAB)
    h = next(x for x in got if x["observed_form"] == "遵首" and x["comparison_form"] == "遵守")
    assert h["risk_verdict"] is None and h["visual_confirmation_required"]
    assert h["text_a"] == row["text_a"] and h["text_b"] == row["text_b"]
    assert {e["document_id"] for e in h["evidence"]} == {"a", "b"}
    assert row == old


def test_dictionary_known_normal_words_are_not_single_character_typo_hypotheses():
    row, blocks = example("遵守")
    assert not [x for x in lexical_hypotheses([row], blocks, VOCAB) if x["observed_form"] == "遵守"]


def test_duplicate_windows_not_independent_risk_count():
    row, blocks = example()
    got = [x for x in lexical_hypotheses([row, copy.deepcopy(row)], blocks, VOCAB) if x["observed_form"] == "遵首"]
    assert len(got) == 1 and got[0]["shared_context_offsets"] == [0, 1]


def test_other_text_channel_is_counterevidence_not_automatic_original_verdict():
    row, blocks = example()
    for doc in blocks:
        blocks[doc].append(source(doc, "全体员工必须遵守劳动纪律。", channel="ragflow_mineru"))
    h = next(x for x in lexical_hypotheses([row], blocks, VOCAB) if x["observed_form"] == "遵首")
    assert h["text_channel_counterevidence"]
    assert h["risk_verdict"] is None and h["visual_confirmation_required"]


def test_other_page_or_same_channel_does_not_claim_aligned_counterevidence():
    row, blocks = example()
    for doc in blocks:
        blocks[doc].append(source(doc, "全体员工必须遵守劳动纪律。", page=80, channel="ragflow_mineru"))
    h = next(x for x in lexical_hypotheses([row], blocks, VOCAB) if x["observed_form"] == "遵首")
    assert not h["text_channel_counterevidence"]


def test_no_cross_punctuation_join_and_no_one_document_claim():
    row, blocks = example()
    row["text_a"] = row["text_b"] = "员工遵，首要劳动纪律。"
    assert not [x for x in lexical_hypotheses([row], blocks, VOCAB) if x["observed_form"] == "遵首"]
    row, blocks = example()
    row["document_b"] = "a"
    assert lexical_hypotheses([row], blocks, VOCAB) == []


def test_observed_adjacent_transposition_does_not_need_curated_error_list():
    text = "应当维保护养机械设备。"
    row = {"document_a": "a", "document_b": "b", "text_a": text, "text_b": text, "evidence": [source("a", text), source("b", text)]}
    blocks = {doc: [source(doc, "应当维护保养机械设备。" * 70), source(doc, text)] for doc in ["a", "b"]}
    got = lexical_hypotheses([row], blocks, VOCAB)
    h = next(x for x in got if x["observed_form"] == "维保护养" and x["comparison_form"] == "维护保养")
    assert h["variant_mode"] == "adjacent_transposition" and h["risk_verdict"] is None


def test_unrelated_document_corpus_does_not_create_same_pair_support():
    row, blocks = example()
    blocks["a"] = [source("a", row["text_a"])]
    blocks["b"] = [source("b", row["text_b"])]
    blocks["unrelated"] = [source("unrelated", "全体员工必须遵守劳动纪律。" * 1000)]
    assert not [x for x in lexical_hypotheses([row], blocks, VOCAB) if x["observed_form"] == "遵首"]


def test_focus_keeps_explicit_endpoint_locations_through_result_externalization():
    from bid_audit.runner import _externalize
    from bid_audit.shared_lexical_quality import lexical_focus

    row, blocks = example()
    hypotheses = lexical_hypotheses([row], blocks, VOCAB)
    primary, panel = lexical_focus(hypotheses)
    data, evidence = _externalize({"focus": panel, "findings": primary})
    h = next(x for x in data["focus"]["observations"] if x["observed_form"] == "遵首")
    assert {x["document_id"] for x in h["source_locations"]} == {"a", "b"}
    assert all(x["physical_pages"] == [1] for x in h["source_locations"])
    assert h["hypothesis_offsets"] and data["findings"][0]["evidence_refs"]
    assert evidence
