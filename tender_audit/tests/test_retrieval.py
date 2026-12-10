import asyncio
import json

import httpx
import pytest

from tender_audit.observability import AuditTrace
from tender_audit.control import ResearchControl
from tender_audit.evidence import EvidenceLedger
from tender_audit.tools import RagTool


@pytest.mark.asyncio
async def test_three_requests_really_overlap_and_exact_repeat_uses_cache(tmp_path):
    active = 0
    maximum = 0
    requests = []

    async def respond(request):
        nonlocal active, maximum
        active += 1
        maximum = max(maximum, active)
        requests.append(json.loads(request.content))
        await asyncio.sleep(0.01)
        active -= 1
        return httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "chunks": [
                        {
                            "id": "A",
                            "content_with_weight": "完整证据",
                            "positions": [[1]],
                        }
                    ]
                },
            },
        )

    trace = AuditTrace(tmp_path / "trace")
    control = ResearchControl()
    ledger = EvidenceLedger("bound", tmp_path / "outputs")
    rag = RagTool(
        "https://rag.invalid/api/v1/retrieval",
        "test-key",
        "bound",
        trace,
        tmp_path / "outputs",
        control=control,
        ledger=ledger,
        transport=httpx.MockTransport(respond),
    )
    generation = control.begin_generation("research-1")
    a, b, c = await asyncio.gather(
        rag.search("前附表", generation=generation),
        rag.search("合同条款", generation=generation),
        rag.search("技术需求", generation=generation),
    )
    again = await rag.search("前附表", generation=generation)
    assert maximum == 3 and len(requests) == 3 and control.calls == 3
    assert a["chunks"] == b["chunks"] == c["chunks"] == again["chunks"]
    assert all(r["dataset_ids"] == ["bound"] and r["page_size"] == 15 for r in requests)
    assert rag.metrics()["cache_hits"] == 1
    assert (
        len((trace.directory / "tool_raw_results.jsonl").read_text().splitlines()) == 3
    )
    assert len(ledger.snapshot()) == 1


@pytest.mark.asyncio
async def test_atomic_budget_shared_across_delegations_and_failures_count(tmp_path):
    def respond(request):
        return httpx.Response(503)

    control = ResearchControl(soft_limit=2, hard_limit=3)
    trace = AuditTrace(tmp_path / "trace")
    rag = RagTool(
        "https://rag.invalid",
        "key",
        "bound",
        trace,
        tmp_path / "outputs",
        control=control,
        ledger=EvidenceLedger("bound", tmp_path / "outputs"),
        transport=httpx.MockTransport(respond),
    )
    first = control.begin_generation("first")
    await asyncio.gather(
        rag.search("1", generation=first),
        rag.search("2", generation=first),
        return_exceptions=True,
    )
    second = control.begin_generation("new-delegation")
    results = await asyncio.gather(
        rag.search("3", generation=second), rag.search("4", generation=second)
    )
    assert control.calls == 3
    assert any(r.get("status") == "retrieval_budget_exhausted" for r in results)
    assert rag.metrics()["http_attempts"] == 3


def test_low_gain_is_feedback_and_never_a_business_verdict():
    control = ResearchControl()
    for i in range(2):
        generation = control.begin_generation("same")
        assert control.reserve(generation) is None
        control.complete(generation, {"raw_hits": 15, "new_sources": 0})
    hint = control.guidance()
    assert hint["low_yield"]
    assert not any(key in hint for key in ("pass", "evidence_sufficient", "conclusion"))


def test_model_budget_is_case_wide_and_reserves_last_generation_for_final():
    from tender_audit.control import ModelGenerationLimit

    control = ResearchControl(max_model_generations=3)
    first = control.begin_generation("first-delegate")
    assert control.reserve(first) is None
    control.begin_generation("new-delegate")
    last = control.begin_generation("third-delegate")
    assert control.guidance()["final_model_generation"]
    assert control.reserve(last)["status"] == "retrieval_budget_exhausted"
    with pytest.raises(ModelGenerationLimit):
        control.begin_generation("cannot-reset")


def test_gap_is_shared_across_actions_but_other_dimensions_are_independent():
    c = ResearchControl()
    a = c.begin_generation("a")
    for _ in range(3):
        assert c.reserve(a, "付款期限") is None
    b = c.begin_generation("b")
    assert c.reserve(b, "付款期限") is None
    assert c.reserve(b, "付款期限")["status"] == "gap_followup_used"
    d = c.begin_generation("b")
    assert c.reserve(d, " 付款期限 ")["status"] == "gap_followup_used"
    assert c.reserve(d, "适用标段") is None
    assert c.calls == 5
