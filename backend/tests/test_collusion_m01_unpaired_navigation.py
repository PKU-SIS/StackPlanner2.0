"""M01 indexes retain single-source observations without inventing paired evidence."""

import asyncio
import json

from app.experiments.collusion_audit.m01_delivery import build_candidate_index_tool, materialize_candidates


class Adapter:
    def __init__(self, root):
        self.root = root

    def result_root(self, _):
        return self.root

    async def recorded(self, name, args, invoke):
        return invoke()


def fixture(root):
    findings = [
        {"kind": "competitor_name_residual", "document_id": "d005", "evidence_refs": ["E3"]},
        {"document_a": "d002", "document_b": "d005", "text_a": "完整共同段落", "text_b": "完整共同段落", "non_template_shared_chars": 100, "match_mode": "normalized_exact", "evidence_refs": ["E1", "E2"]},
    ]
    evidence = [{"evidence_id": eid, "document_id": doc, "physical_pages": [page], "quote": "原始引文"} for eid, doc, page in [("E1", "d002", 3), ("E2", "d005", 8), ("E3", "d005", 9)]]
    materialize_candidates(root, "/run", {"summary": {"run_id": "r"}}, findings, evidence)
    return root / "m01_candidates/index.json"


def query(root, **args):
    return asyncio.run(build_candidate_index_tool(Adapter(root)).ainvoke({"run_id": "r", **args}))


def test_new_single_source_candidate_is_not_a_null_or_fabricated_pair(tmp_path):
    path = fixture(tmp_path)
    rows = json.loads(path.read_text())["candidates"]
    single = next(x for x in rows if x["candidate_id"] == "C000001")
    assert single["document_pair"] == ["d005"]
    assert single["comparison_kind"] == "single_document_observation"
    result = query(tmp_path, sort_by="shared_chars")
    assert result["document_pair_count_all"] == 1
    assert result["single_document_observation_count"] == 1
    assert result["candidate_count_all"] == 2
    assert {r["candidate_id"] for r in result["candidates"]} == {"C000001", "C000002"}
    assert [r["candidate_id"] for r in query(tmp_path, document_pair="d002|d005")["candidates"]] == ["C000002"]


def test_legacy_null_participants_are_resolved_from_actual_source_without_rewriting_index(tmp_path):
    path = fixture(tmp_path)
    source = json.loads(path.read_text())
    next(x for x in source["candidates"] if x["candidate_id"] == "C000001")["document_pair"] = [None, None]
    path.write_text(json.dumps(source))
    before = path.read_bytes()
    result = query(tmp_path, sort_by="shared_chars")
    single = next(x for x in result["candidates"] if x["candidate_id"] == "C000001")
    assert single["document_pair"] == ["d005"]
    assert single["original_document_pair"] == [None, None]
    assert result["source_locations"]["C000001"] == [{"document_id": "d005", "physical_pages": [9]}]
    assert path.read_bytes() == before


def test_valid_directional_document_pair_keeps_declared_a_b_order(tmp_path):
    findings = [{"document_a": "z", "document_b": "a", "text_a": "甲端全文", "text_b": "乙端全文", "non_template_shared_chars": 4, "evidence_refs": []}]
    materialize_candidates(tmp_path, "/run", {"summary": {"run_id": "r"}}, findings, [])
    row = json.loads((tmp_path / "m01_candidates/index.json").read_text())["candidates"][0]
    assert row["document_pair"] == ["z", "a"]
