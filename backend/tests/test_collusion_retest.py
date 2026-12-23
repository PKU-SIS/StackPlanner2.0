"""Offline contracts for large evidence, original-source coverage and control actions."""

import asyncio
import json
import re

import pytest
from langchain.agents.middleware import ModelRequest, ModelResponse
from langchain_core.messages import AIMessage
from test_collusion_audit import scoped_profile as scoped_profile

from app.experiments.collusion_audit import failures, general_delivery, operator
from app.experiments.collusion_audit.control_retry import AuditControlMiddleware
from app.experiments.collusion_audit.identifier_provenance import evidence_reference_catalogs
from deerflow.sp.subagents.adapter import SPReportReferenceContract, SPSubagentTask


def test_default_and_opt_out(tmp_path, monkeypatch):
    monkeypatch.delenv("COLLUSION_TEXT_FOCUS", raising=False)
    cfg = tmp_path / "config"
    path = tmp_path / "env"
    path.write_text("DCC_MODEL_BASE_URL=http://localhost\nDCC_MODEL_API_KEY=test\n")
    assert operator.child_environment(cfg, path)["COLLUSION_TEXT_FOCUS"] == "1"
    with path.open("a") as f:
        f.write("COLLUSION_TEXT_FOCUS=0\n")
    assert operator.child_environment(cfg, path)["COLLUSION_TEXT_FOCUS"] == "0"


def test_large_preview_preserves_exact_file_and_all_parties(tmp_path):
    refs = ["E000001"] * 35000 + ["E000002"]
    original = dict(kind="shared_font_name_or_prefix", evidence_refs=refs, value="SimSun")
    ev = [dict(document_id=f"d{i}", evidence_id=f"E{i:06d}", page=i, quote="证据") for i in (1, 2)]
    nav = general_delivery.materialize(tmp_path, "/virtual", {"summary": {"run_id": "r"}}, [original], ev)
    preview = nav["candidate_previews"][0]
    detail = json.loads((tmp_path / "candidates/C000001.json").read_text())
    assert detail["candidate"]["evidence_refs"] == refs and len(detail["evidence"]) == len(refs)
    assert len(json.dumps(nav, ensure_ascii=False)) < 10000
    assert preview["reference_summary"]["unique"] == 2
    assert preview["reference_summary"]["total"] == len(refs)
    assert {e["document_id"] for e in preview["evidence"]} == {"d1", "d2"}


def test_html_skips_only_unused_catalog(scoped_profile, monkeypatch):
    p = scoped_profile
    p.report_format = "html"
    p.html_format_only = True
    p.rule_id = "M06"
    p.adapters.runs = [{"run_id": "r"}]
    monkeypatch.setattr(p.adapters, "result_root", lambda *_: pytest.fail("unused catalog read"))
    task = SPSubagentTask("x", "reporter", "report", "test")
    task.context_refs["latest_user_input"] = p.user_input()
    p.explicit_report_contract(task, [{"audit_run_id": "r"}])
    assert task.report_reference_contract.catalogs == ()
    assert "audit_visual_scope" in task.context_refs


def test_sparse_long_ids_do_not_authorize_gaps():
    ids = ["E000001", "E1000000", "E1000009"]
    cats = evidence_reference_catalogs(ids)
    SPReportReferenceContract(catalogs=cats)
    for token in ids + ["E1000001", "E01000000", "E999999", "E٠١٢٣٤٥"]:
        hits = [allowed for pattern, allowed in cats if re.fullmatch(pattern, token)]
        assert len(hits) == 1 and (token in hits[0]) == (token in ids)


def test_contiguous_catalog_large_domain():
    cats = evidence_reference_catalogs(f"E{i:06d}" for i in range(1, 600003))
    SPReportReferenceContract(catalogs=cats)
    for token in ["E000001", "E599999", "E600002"]:
        assert not any(re.search(p, token) and token not in values for p, values in cats)
    for token in ["E000000", "E600003", "E1000000", "E٠١٢٣٤٥"]:
        assert any(re.search(p, token) and token not in values for p, values in cats)


def test_actual_tool_names(scoped_profile, monkeypatch):
    monkeypatch.setenv("COLLUSION_TEXT_FOCUS", "1")
    p = scoped_profile
    p.rule_level_review = p.quality_controls = p.general_quality = True
    p.report_format = "html"
    for central in (True, False):
        text = p.user_input(central=central)
        assert "audit_m01(" in text and "audit_mXX" not in text and "audit_m01_index" not in text
        assert "priority_passages" in text and "不能相减" not in text


@pytest.mark.parametrize("offset,extra,expected", [(0, 0, 0), (1, 1, 1), (3, 0, 3), (2, None, 2)])
def test_priority_read_is_flat(scoped_profile, monkeypatch, offset, extra, expected):
    monkeypatch.setenv("COLLUSION_TEXT_FOCUS", "1")
    a = scoped_profile.adapters
    a.quality_controls = a.rule_level_review = True
    a.runs = [{"run_id": "M01_20261223T010203_0123456789"}]
    root = a.outputs / "bid_audit" / "M01_20261223T010203_0123456789"
    root.mkdir(parents=True)
    (root / "result.json").write_text(json.dumps({"run_id": "M01_20261223T010203_0123456789", "collections": {"priority_passages": {"file": "priority_passages.jsonl", "count": 6}}}))
    (root / "priority_passages.jsonl").write_text("".join(json.dumps({"n": i}) + "\n" for i in range(6)))
    tool = next(t for t in a.build() if t.name == "audit_read_result")
    raw = asyncio.run(tool.ainvoke(dict(run_id="M01_20261223T010203_0123456789", collection="priority_passages", offset=offset, example_offset=extra, limit=1)))
    assert json.loads(raw)["items"] == [{"n": expected}]
    bad = json.loads(asyncio.run(tool.ainvoke(dict(run_id="M01_20261223T010203_0123456789", collection="priority_passages", offset=1, example_offset=3))))
    assert bad["status"] == "error" and "example_offset" in bad["error"]


def test_repeat_control_keeps_native_choices(scoped_profile):
    trace = scoped_profile.trace
    mw = AuditControlMiddleware(trace)
    tools = [{"name": x} for x in ("sp_think", "sp_delegate", "sp_recall_memory", "sp_finish")]
    seen = []

    async def send(request):
        seen.append([x["name"] for x in request.tools])
        return ModelResponse(result=[AIMessage("", tool_calls=[dict(name="sp_think" if len(seen) < 3 else "sp_delegate", args={}, id=str(len(seen)))])])

    for _ in range(4):
        asyncio.run(mw.awrap_model_call(ModelRequest(model=None, messages=[], tools=tools), send))
    assert seen == [[t["name"] for t in tools]] * 4


def test_reason_retains_first_actionable_error():
    from app.experiments.collusion_audit.failures import diagnostics

    errors = diagnostics([{"agent": "coder", "error": "Error 400: maximum context length is 262144 tokens. However, your prompt contains 440420 input tokens"}])
    assert errors["first_context_error"]["input_tokens"] == 440420
    assert failures.diagnose(errors, {"sp_pending_human_interaction": True})["failure_code"] == "context_length"
    assert failures.diagnose(dict(error="Evidence catalogs require canonical observed E IDs"), {})["failure_code"] == "evidence_catalog"
    assert failures.diagnose(dict(status="completed", **errors), {}) == {}


def test_real_vllm_lower_bound_is_not_an_exact_measurement():
    stats = failures.diagnostics([{"agent": "coder", "error": "maximum context length is 262144 tokens. Your prompt contains at least 245761 input tokens"}])
    assert stats["first_context_error"] == dict(role="coder", input_tokens=None, input_tokens_lower_bound=245761)


def test_overflow_blocks_only_identical_retry():
    from app.experiments.collusion_audit.request_budget import PayloadBudget

    b = PayloadBudget()
    p = {"model": "m", "messages": [{"role": "user", "content": "long source"}], "max_tokens": 4096}
    b.check(p)
    b.reject(p, ValueError("maximum context length is 262144 tokens"))
    with pytest.raises(ValueError, match="context"):
        b.check(p)
    b.check({**p, "messages": [{"role": "user", "content": "new"}]})


def test_image_group_supports_explicit_pairs_without_marking_group_complete():
    from app.experiments.collusion_audit.fact_index import select_image_endpoints

    rows = [dict(document_id=d, bidder=b, page=i, evidence_id=f"E{i:06d}") for i, (d, b) in enumerate([("a", "A"), ("b", "A"), ("c", "B")], 1)]
    assert select_image_endpoints(rows, None) == [0, 2]
    assert select_image_endpoints(rows, [1, 2]) == [1, 2]
    for invalid in ([0, 0], [0, 3], [-1, 0], [0]):
        with pytest.raises(ValueError):
            select_image_endpoints(rows, invalid)
    with pytest.raises(ValueError):
        select_image_endpoints(rows[:1], None)


def test_token_budget_estimate_is_not_permission_to_drop_input(scoped_profile):
    from app.experiments.collusion_audit.request_budget import PayloadBudget

    b = PayloadBudget(scoped_profile.trace, limit=1000)
    payload = {"messages": [{"role": "user", "content": "必须保留原文" * 900}], "tools": [{"name": "audit_m01"}], "max_tokens": 90}
    copy = json.dumps(payload)
    b.check(payload)
    assert json.dumps(payload) == copy and b.pressure_events == 1
    b.reject(payload, ValueError("bad parameter"))
    assert b.check(payload)


def test_mixed_sparse_partitions():
    values = [f"E{i:06d}" for i in range(700000, 725001)] + ["E1038000"]
    catalogs = evidence_reference_catalogs(values)
    SPReportReferenceContract(catalogs=catalogs)
    for v in ["E700013", "E1038000", "E1038001", "E７０００１３"]:
        hits = [allowed for reg, allowed in catalogs if re.fullmatch(reg, v)]
        assert len(hits) == 1 and (v in hits[0]) == (v in values)


def test_no_forced_extra_entries_when_excerpt_budget_is_consumed(monkeypatch):
    from app.experiments.collusion_audit import focus_delivery as fd

    monkeypatch.setattr(fd, "excerpts", lambda *a: [(80, "x" * 100)])
    nav = fd.navigation([{"family": "common", "examples": [{}, {}]}, {"family": "unique"}], [], "/test", "M01", limit=0)
    assert not any(nav["first_review_locations"].values())
    assert not nav["last_example_offset_by_location"]


def test_offline_vllm_reject_same_overflow(scoped_profile, monkeypatch):
    from langchain_core.messages import HumanMessage
    from langchain_openai import ChatOpenAI

    from app.experiments.collusion_audit.local_vllm import NativeToolVllmChatModel
    from app.experiments.collusion_audit.request_budget import CURRENT_BUDGET, PayloadBudget

    sent = []

    async def mock(self, messages, **kwargs):
        sent.append(self._get_request_payload(messages))
        raise ValueError("maximum context length is 262144 tokens")
        yield

    monkeypatch.setattr(ChatOpenAI, "_astream", mock)
    model = NativeToolVllmChatModel(model="offline", base_url="http://localhost:1/v1", api_key="empty")

    async def go():
        token = CURRENT_BUDGET.set(PayloadBudget(scoped_profile.trace))
        try:
            for content in ["test", "test", "other"]:
                with pytest.raises(ValueError, match="context"):
                    async for _ in model._astream([HumanMessage(content)]):
                        pass
        finally:
            CURRENT_BUDGET.reset(token)

    asyncio.run(go())
    assert len(sent) == 2


def test_multisource_tool_reports_only_presented_subset(tmp_path, monkeypatch):
    import base64
    import hashlib

    from langchain_core.messages import HumanMessage
    from test_collusion_quality_v18 import packet

    from app.experiments.collusion_audit import fact_index, vision
    from app.experiments.collusion_audit.tools import AuditTools
    from app.experiments.tender_audit.observability import AuditTrace

    run = "M06_20261108T000000_0123456789"
    outputs = tmp_path / "out"
    root = outputs / "bid_audit" / run
    root.mkdir(parents=True)
    ev = [dict(evidence_id=f"E{i:06d}", document_id=f"d{i:03d}", page=i, image_name="/A") for i in range(1, 4)]
    packet(root, "M06", [dict(kind="perceptual_image_candidate", dhash_distance=0, evidence_refs=[e["evidence_id"] for e in ev])], ev)
    path = root / "result.json"
    path.write_text(json.dumps(dict(json.loads(path.read_text()), run_id=run)))
    adapter = AuditTools("M06", tmp_path, outputs, tmp_path / "cache", AuditTrace(tmp_path / "trace"), rule_level_review=True, quality_controls=True)
    adapter.runs.append({"run_id": run})
    from app.experiments.collusion_audit.full_results import pack_complete_result

    index = adapter.fact_indexes[run] = fact_index.build_fact_index(pack_complete_result(root))

    def render(a, doc, page, name):
        data = doc.encode()
        return dict(document_id=doc, physical_page=page, image_name=name, image_path=doc + ".png", display_png_sha256=hashlib.sha256(data).hexdigest()), base64.b64encode(data).decode()

    monkeypatch.setattr(vision, "render_original", render)
    cmd = asyncio.run(vision.build_pair_view_tool(adapter).ainvoke(dict(name="view_image_pair", args=dict(run_id=run, candidate_offset=0, endpoint_indices=[0, 2]), id="c", type="tool_call")))
    receipt = json.loads(cmd.update["messages"][0].content)
    assert receipt["subset"] and receipt["endpoint_indices"] == [0, 2] and receipt["group_size"] == 3
    assert index["image_comparison"]["unique_candidate_pages"] == 3
    assert not adapter.submitted_images
    images = [HumanMessage(content=[{"type": "image_url", "image_url": {"url": "data:image/png;base64," + x["base64"]}}]) for x in cmd.update["viewed_images"].values()]
    adapter.register_submitted_images(images)
    assert len(adapter.submitted_images) == 2 and not adapter.displayed_pairs()
