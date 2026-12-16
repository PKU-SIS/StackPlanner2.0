"""Split-PDF provenance, rule routing and transactional staging contracts."""

import hashlib
import json

import pytest
from pypdf import PdfReader, PdfWriter

from app.experiments.collusion_audit.split_bids import prepare_split_bids, rule_manifest_path, source_locations, validate_split_project


def make_pdf(path, widths, title):
    writer = PdfWriter()
    for width in widths:
        writer.add_blank_page(width=width, height=200)
    writer.add_metadata({"/Title": title, "/Producer": "original-producer"})
    with path.open("wb") as stream:
        writer.write(stream)
    return path


def setup_spec(tmp_path):
    sources = tmp_path / "sources"
    sources.mkdir()
    a = make_pdf(sources / "business.pdf", [101, 102], "business")
    b = make_pdf(sources / "technical.pdf", [103], "technical")
    c = make_pdf(sources / "single.pdf", [104], "single")
    tender = make_pdf(sources / "tender.pdf", [105], "tender")
    rows = [
        {"id": "d001", "role": "tender", "source": str(tender), "round": "1", "lot": "1"},
        {"id": "d002", "role": "bid", "bidder": "甲公司", "round": "1", "lot": "1", "parts": [{"source": str(a), "label": "商务分册"}, {"source": str(b), "label": "技术分册"}]},
        {"id": "d003", "role": "bid", "source": str(c), "bidder": "乙公司", "round": "1", "lot": "1"},
    ]
    spec = tmp_path / "inputs.json"
    spec.write_text(json.dumps({"project_id": "test_split", "project_name": "测试", "documents": rows}))
    return spec, a, b, c


def test_merge_order_page_map_and_original_rule_routing(tmp_path):
    spec, a, b, c = setup_spec(tmp_path)
    before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in [a, b, c]}
    workspace = tmp_path / "workspace"
    manifest = prepare_split_bids(spec, workspace)
    project = workspace / "project_complete"
    assert len(manifest["documents"]) == 3
    merged = next(d for d in manifest["documents"] if d["id"] == "d002")
    reader = PdfReader(project / merged["path"])
    assert [float(p.mediabox.width) for p in reader.pages] == [101, 102, 103]
    assert source_locations(merged, 2)[0]["page"] == 2
    assert source_locations(merged, 3)[0]["page"] == 1
    assert source_locations(merged, 3)[0]["document_id"] == "d002_v02"
    assert source_locations(merged, 4) == []
    for rule in ["M01", "M02", "M06", "M13"]:
        assert rule_manifest_path(project, rule) == project / "manifest.json"
    for rule in ["M10", "M11", "M12"]:
        forensic = json.loads(rule_manifest_path(project, rule).read_text())
        bids = [d for d in forensic["documents"] if d["role"] == "bid"]
        assert len(bids) == 3
        assert sum(d["bidder"] == "甲公司" for d in bids) == 2
        assert all(not d.get("derived") for d in bids)
        for d in bids:
            assert PdfReader(project / d["path"]).metadata.producer == "original-producer"
    assert all(hashlib.sha256(p.read_bytes()).hexdigest() == sha for p, sha in before.items())
    assert validate_split_project(project)["merged_bidders"] == 1
    original = next(d for d in forensic["documents"] if d["id"] == "d002_v01")
    (project / original["path"]).write_bytes(b"tampered")
    with pytest.raises(ValueError, match="hash|SHA"):
        validate_split_project(project)


def test_invalid_or_duplicate_parts_leave_no_workspace(tmp_path):
    spec, a, b, c = setup_spec(tmp_path)
    data = json.loads(spec.read_text())
    data["documents"][1]["parts"][1]["source"] = str(a)
    spec.write_text(json.dumps(data))
    workspace = tmp_path / "workspace"
    with pytest.raises(ValueError):
        prepare_split_bids(spec, workspace)
    assert not workspace.exists()


def test_rule_route_rejects_escaping_manifest_and_legacy_unchanged(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    path = project / "manifest.json"
    path.write_text(json.dumps({"documents": []}))
    assert rule_manifest_path(project, "M10") == path
    path.write_text(json.dumps({"preprocessing": {"version": "split-bids-v1", "original_manifest": "../outside.json"}}))
    with pytest.raises(ValueError):
        rule_manifest_path(project, "M10")


def test_profile_tools_and_cached_calculation_use_original_view(tmp_path, monkeypatch):
    import asyncio

    from bid_audit.core import Context

    from app.experiments.collusion_audit.cache import calculate_cached
    from app.experiments.collusion_audit.data import allowed_rule_fields
    from app.experiments.collusion_audit.profile import CollusionProfile
    from app.experiments.tender_audit.observability import AuditTrace

    spec, _, _, _ = setup_spec(tmp_path)
    workspace = tmp_path / "workspace"
    prepare_split_bids(spec, workspace)
    project = workspace / "project_complete"
    rule = {key: "通用测试" for key in allowed_rule_fields}
    rule["合并规则ID"] = "M10"
    profile = CollusionProfile(rule, project, tmp_path / "outputs", tmp_path / "cache", AuditTrace(tmp_path / "trace"))
    assert {d["id"] for d in profile.manifest["documents"]} == {"d001", "d002_v01", "d002_v02", "d003"}
    assert profile.adapters.context().by_id["d002_v01"]["bidder"] == "甲公司"
    reader = next(tool for tool in profile.tools if tool.name == "read_file")
    result = json.loads(asyncio.run(reader.ainvoke({"file_path": "/project/manifest.json", "limit": 40000})))
    assert "d002_v01" in result["text"]
    captured = []

    def run(rule_id, path, output, **kwargs):
        captured.append(path)
        return {"run_id": "M10_20261211T000000_0123456789", "status": "error", "error": "intentional fake calculation"}

    monkeypatch.setattr("bid_audit.runner.run_rule", run)
    calculate_cached("M10", project, tmp_path / "outputs", tmp_path / "cache", tmp_path / "calc-cache")
    assert captured == [project / "originals-manifest.json"]
    ctx = Context(project / "manifest.json", tmp_path / "cache")
    ref = ctx.evidence(ctx.by_id["d002"], 3, "example")
    assert ref["original_locations"][0]["document_id"] == "d002_v02"
    assert ref["original_locations"][0]["page"] == 1


def test_forensic_profile_explains_original_to_merged_knowledge_links(tmp_path):
    from types import SimpleNamespace

    from app.experiments.collusion_audit.profile import CollusionProfile

    spec, _, _, _ = setup_spec(tmp_path)
    workspace = tmp_path / "workspace"
    prepare_split_bids(spec, workspace)
    profile = object.__new__(CollusionProfile)
    profile.project = workspace / "project_complete"
    profile.quality_controls = True
    profile.knowledge = SimpleNamespace(context=lambda **kwargs: {"documents": {"d001": {}, "d002": {}, "d003": {}}})
    context = profile.knowledge_context()
    assert context["original_document_links"]["d002_v02"]["knowledge_document_id"] == "d002"
    assert context["original_document_links"]["d002_v02"]["merged_page_start"] == 3
    assert context["documents"]["d002"]["bidder"] == "甲公司"
    assert "其内部重复不得计为跨投标人风险" in context["split_document_note"]


def test_split_preparation_requires_one_logical_bid_per_bidder(tmp_path):
    spec, _, _, c = setup_spec(tmp_path)
    value = json.loads(spec.read_text())
    value["documents"].append({"id": "d004", "role": "bid", "bidder": "甲公司", "source": str(c), "round": "1", "lot": "1"})
    spec.write_text(json.dumps(value))
    with pytest.raises(ValueError, match="logical bid"):
        prepare_split_bids(spec, tmp_path / "workspace")
