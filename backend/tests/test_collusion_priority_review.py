from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def vendor(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "vendor/bid_audit_tools"))


LINE = (
    "开展分组培训，细化流程，按月提交进度报告，检查本期课程执行情况。每名学员分配独立账号，记录设备使用、实操考核与异常情况。考核结束后，归档实操任务完成情况及教师签字，定期汇总、报送改进建议。课程安排调整时按组通知全体学员并确认收到通知。"
)


def test_aggregate_and_compound():
    from bid_audit.priority_passages import align

    a = LINE.replace("按月", "按月:,")
    spans = list(align(a, a, set()))
    assert spans and spans[0][0] == a and spans[0][1] == a
    assert not list(align(a, a, {a[i : i + 14] for i in range(len(a) - 13)}))
    assert not list(align(a[:32], a[:32], set()))
    b = LINE + "增加实际操作环节并设立考评小组，及时完成各项考核和反馈。" + LINE
    assert any("反馈" in left for left, right, _ in align(b, b.replace("实际操作", "课程操作"), set()))


def test_image_reference():
    from bid_audit.public_image import near_source

    base = {"width": 400, "height": 200, "dhash": "0101010101010101", "gray_grid": "55" * 576, "evidence": {"document_id": "ref", "page": 4}}
    assert near_source(dict(base, dhash="0101010101010100"), [base])["page"] == 4
    assert not near_source(dict(base, gray_grid="bb" * 576), [base])
    assert not near_source(dict(base, width=200), [base])


def test_uncommitted_note_cannot_exclude():
    from types import SimpleNamespace

    from app.experiments.collusion_audit.priority_review import retain

    ledger = [{"id": "P1", "state": "待核", "sources": [{"quote": "原文证据"}]}]
    e = SimpleNamespace(result='{"summary":"P1 已排除"', artifact_metadata={}, completion_status="partial")
    assert not retain(ledger, e) and ledger[0]["state"] == "待核"
    e = SimpleNamespace(result="P1 待核：需要核对标题", artifact_metadata={}, completion_status="completed")
    assert retain(ledger, e) and "原文证据" in str(ledger) and "核对标题" in str(ledger)


def test_sources_not_overwritten_by_opinion():
    from types import SimpleNamespace

    from app.experiments.collusion_audit.priority_review import priority_rows, retain

    sources = [dict(document_id=k, pages=[5], quote="末端交代:,风险") for k in ["a", "b"]]
    ex = dict(focus=["交代", "末端"], evidence_refs=["a", "b"])
    evidence = {k: dict(document_id=k, page=5, quote="交代") for k in ("a", "b")}
    cols = dict(priority_passages=[dict(sources=sources)], findings=[dict(document_ids=["a", "b"], examples=[ex])])
    rows = priority_rows(cols, evidence)
    assert rows[0]["核读用词"] == ["交代"]
    evidence["b"]["page"] = 8
    assert "核读用词" not in priority_rows(cols, evidence)[0]
    assert not retain(rows, SimpleNamespace(completion_status="complete", result='{"summary":"P1 排除 只是假说"'))
    assert retain(rows, SimpleNamespace(completion_status="complete", result="P1 线索 两处用语相同"))
    assert rows[0]["sources"] == sources and "stage_opinion" in rows[0]


def test_projection_and_selection():
    from types import SimpleNamespace

    from bid_audit.priority_passages import select_passages

    from app.experiments.collusion_audit.fact_context import CurrentCodeFactsMiddleware

    def row(channel, text, mark):
        return dict(sources=[dict(document_id=k, channel=channel, quote=text) for k in ("a", "b")], matched=len(text), punctuation=mark, continuous=True, similarity=1.0)

    native = row("original_text", LINE, [])
    flattened = row("ocr", "记录；；" * 100, ["；；"])
    assert select_passages([flattened, native], "M07") == [native]
    assert select_passages([flattened, native], "M08") == []
    index = dict(audit_run_id="a", rule_id="M07", metrics=dict(engine="text_focus_v1"), priority_review=[dict(native, id="P1")])
    obj = SimpleNamespace(fact_indexes={"a": index})
    for control in [True, False]:
        req = SimpleNamespace(messages=[], override=lambda messages: messages)
        result = CurrentCodeFactsMiddleware(obj, compact_control_navigation=control).project(req)
        assert LINE in result[-1].content and "逐句校读" in result[-1].content


def test_public_match_needs_two_distinct_parties():
    from bid_audit.public_image import public_images

    def rec(name):
        return dict(page=4, round=1, lot=1, image_name="x", bidder=name, pixel_sha256=name, width=800, height=600, dhash="aa", gray_grid="54" * 576, evidence=dict(document_id=name, page=4, image_name="x"))

    records = [rec("a"), rec("b")]
    src = {(1, 1): [rec("baseline")]}
    findings = [dict(kind="identical_decoded_pixels", evidence=[x["evidence"] for x in records])]
    assert public_images(records, src, findings)[0]["offset"] == 0
    records[1]["bidder"] = "a"
    assert not public_images(records, src, findings)
    assert len(findings) == 1
