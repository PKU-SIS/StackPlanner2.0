import json
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def vendor(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "vendor/bid_audit_tools"))


def row(text, span):
    return {
        "kind": "non_template_shared_passage",
        "document_a": "a",
        "document_b": "b",
        "round": "1",
        "lot": "1",
        "text_a": text,
        "text_b": text,
        "non_template_shared_chars": len(text),
        "character_sequence_similarity": 1,
        "differences": [],
        "evidence": [{"document_id": d, "source_channel": "original_text", "page": p, "physical_pages": [p], "chunk_ids": [], "normalized_span": span, "quote": text} for d, p in [("a", 3), ("b", 8)]],
    }


def test_collapse_retains_all_members_with_both_real_quotes():
    from bid_audit.m01_recall import collapse_windows

    source = [row("这里是第一处需要独立核对的共同原文，保留两个完整来源。", [0, 100]), row("这里有另外一处措辞疑点，不能因为更短就从交付结果消失。", [40, 140])]
    result = collapse_windows(source, preserve_members=True)
    assert len(result) == 1 and result[0]["member_offsets"] == [0, 1]
    assert "member_offsets" not in source[0]
    assert "member_offsets" not in collapse_windows(source)[0]


def test_full_compare_exports_members_without_hardcoded_error_terms():
    from bid_audit.m01_recall import compare_documents

    text = "技术员应在每次维护后记录传感器读数并将原始签字清单留存备查。施工现场的安全检查必须保留当日真实记录，未经批准不得删除。"
    docs = [{"id": d, "role": "bid", "bidder": d, "round": "1", "lot": "1", "blocks": [{"text": text, "page": p}]} for d, p in [("a", 3), ("b", 8)]]
    result = compare_documents(docs, [], preserve_members=True)
    assert result["shared_passage_members"]
    assert all(len(r["evidence"]) == 2 for r in result["shared_passage_members"])
    assert all("member_offsets" in r for r in result["findings"])
    assert "shared_passage_members" not in compare_documents(docs, [])


def test_shared_sentence_view_includes_unchanged_prose_and_no_verdict():
    from bid_audit.shared_semantics import shared_sentence_contexts

    text = "各操作岗位应在当日交接前将设备运行记录统一归档，缺少签字的记录不得作为验收依据。"
    rows = shared_sentence_contexts([row(text, [0, 100])])
    assert len(rows) == 1 and rows[0]["error_verdict"] is None
    assert rows[0]["document_a"] == "a" and rows[0]["document_b"] == "b"
    assert rows[0]["evidence"][0]["quote"] == text
    assert rows[0]["evidence"][1]["page"] == 8
    assert rows[0]["text_a"] == text and "member_offsets" in rows[0]


def test_sentence_view_deduplicates_windows_not_source_endpoints():
    from bid_audit.shared_semantics import shared_sentence_contexts

    text = "技术服务负责人应在现场工作结束后填写当日工作记录，并核验设备状态与签收信息。"
    rows = shared_sentence_contexts([row(text, [0, 100]), row(text, [20, 120])])
    assert len(rows) == 1 and rows[0]["member_offsets"] == [0, 1]
    assert {e["document_id"] for e in rows[0]["evidence"]} == {"a", "b"}


def test_sentence_view_never_labels_public_or_normal_shared_text_as_error():
    from bid_audit.shared_semantics import shared_sentence_contexts

    text = "所有供应商应当遵守采购文件明确规定的履约条件，并且按照要求提交必要的证明资料。"
    rows = shared_sentence_contexts([row(text, [0, 100])])
    assert rows and all(r["error_verdict"] is None and r["source_origin_status"] == "not_verified" for r in rows)


@pytest.mark.parametrize("rid", ["M01", "M07"])
def test_opt_in_runner_keeps_sentence_sources_and_member_navigation(tmp_path, rid):
    from bid_audit.core import digest
    from bid_audit.runner import run_rule
    from bid_audit.source_quality import VERSION

    from app.experiments.collusion_audit.full_results import pack_complete_result, unpack_complete_result
    from app.experiments.collusion_audit.m01_delivery import materialize_candidates

    root = tmp_path / "project"
    root.mkdir()
    docs = []
    for i, text in enumerate(["技术服务负责人应在现场工作结束后填写当日工作记录，并核验设备状态与签收信息。"] * 2 + ["采购人只要求提供独立编写的实施方案。"]):
        p = root / (str(i) + ".txt")
        p.write_text(text)
        docs.append({"id": str(i), "role": "bid" if i < 2 else "tender", "bidder": str(i), "path": p.name, "round": "1", "lot": "1", "expected_sha256": digest(p.read_bytes())})
    (root / "manifest.json").write_text(json.dumps({"schema_version": "1.0", "project_id": "test", "documents": docs}))
    derived = {d["id"]: {"source_sha256": d["expected_sha256"], "source_view_version": VERSION, "chunks": []} for d in docs}
    result = run_rule(rid, root / "manifest.json", tmp_path / "out", permitted_root=root, parsed_texts=derived)
    assert result["status"] != "error", result
    folder = Path(result["result_directory"])
    packet = pack_complete_result(folder)
    cols = unpack_complete_result(packet)["collections"]
    assert cols["shared_semantic_review_contexts"]
    assert all(len(r["evidence_refs"]) >= 2 and r["error_verdict"] is None for r in cols["shared_semantic_review_contexts"])
    if rid == "M01":
        assert cols["shared_passage_members"]
        nav = materialize_candidates(folder, "/v", packet, cols["findings"], cols["evidence"])
        assert nav["member_count"] == len(cols["shared_passage_members"])
        first = json.loads((folder / "m01_members/000000.json").read_text())
        assert len(first["evidence"]) == 2 and nav["shared_sentence_overview"]["complete_collection_in_message"]
