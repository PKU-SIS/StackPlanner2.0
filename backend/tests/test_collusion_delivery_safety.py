"""Collusion-only regressions for non-action replies and post-write recovery."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from langchain.agents.middleware import ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, HumanMessage
from test_collusion_postwrite_projection_v35 import setup_projection, written_messages

from app.experiments.collusion_audit.numeric_integrity import calculation_feedback
from app.experiments.tender_audit.observability import AuditTrace


def prices():
    return {
        "quote_calculations": [
            {
                "pairwise": [{"gap_yuan": "14160"}],
                "budget_comparisons": [
                    dict(bidder=name, budget_yuan="30500000", difference_yuan=amount, budget_ratio_percent=ratio, gap_percent=gap)
                    for name, amount, ratio, gap in [("甲公司", "134520", "99.56", "0.44"), ("乙公司", "120360", "99.61", "0.39")]
                ],
            }
        ]
    }


@pytest.mark.parametrize(
    "rows",
    [
        "<tr><th>指标</th><th>甲公司</th><th>乙公司</th></tr><tr><td>距预算</td><td>134,520 元</td><td>120,360 元</td></tr>",
        "<tr><th>公司</th><th>距预算（元）</th><th>占预算</th></tr><tr><td>甲公司</td><td>134,520</td><td>99.56%</td></tr><tr><td>乙公司</td><td>120,360</td><td>99.61%</td></tr>",
        "<tr><th rowspan='2'>指标</th><th colspan='2'>两家投标人</th></tr><tr><td>乙公司</td><td>甲公司</td></tr><tr><td>距预算</td><td>120,360元</td><td>134,520元</td></tr>",
    ],
)
def test_both_axes_and_columns(rows):
    report = "<table>" + rows + "</table>"
    assert not calculation_feedback(report, prices())
    for value, name in [("134,520", "甲公司"), ("120,360", "乙公司")]:
        errors = calculation_feedback(report.replace(value, "120,361"), prices())
        assert len(errors) == 1 and name in errors[0]


def test_bounds_are_not_equalities():
    prefix = "甲公司、乙公司两家均占预算"
    assert not calculation_feedback(prefix + "99.5%以上", prices())
    assert calculation_feedback(prefix + "99.61%以上", prices())
    assert not calculation_feedback(prefix + "99.50%至99.65%", prices())
    assert calculation_feedback(prefix + "99.5%至99.59%", prices())
    assert calculation_feedback("甲公司占预算超过99.56%", prices())
    assert not calculation_feedback("乙公司距预算不超过12.036万元", prices())
    assert not calculation_feedback("甲公司距预算134,520元，乙公司距预算120,360元", prices())
    assert not calculation_feedback("两家总价相差约1.4万元。", prices())
    assert calculation_feedback("两家总价相差超过2万元。", prices())


@pytest.mark.parametrize("s", ["甲公司占预算约99.5%", "甲公司、乙公司距预算134520元", "甲公司报价。距预算120360元", "<table><tr><th>甲公司</th><th>乙公司</th></tr><tr><td colspan='2'>距预算134520元</td></tr></table>"])
def test_uncertain_price_cannot_block(s):
    warnings = []
    assert not calculation_feedback(s, prices(), warnings=warnings)
    assert warnings


def call(name="sp_finish"):
    return AIMessage(content="", tool_calls=[dict(name=name, args={}, id="a")])


def central_request(names):
    return ModelRequest(model=SimpleNamespace(), tools=[{"type": "function", "function": {"name": n}} for n in names], messages=[HumanMessage("原始证据")], state={}, runtime=SimpleNamespace())


def test_retry_in_place_keeps_tools_and_state(tmp_path):
    from app.experiments.collusion_audit.control_retry import AuditControlMiddleware

    mid = AuditControlMiddleware(AuditTrace(tmp_path))
    req = central_request(["sp_delegate", "sp_think"])
    responses = [AIMessage('sp_delegate {"task":"pretend"}'), AIMessage('{"decision":"FINALIZE"}'), call("sp_think")]
    seen = []

    async def model(r):
        assert r.tools == req.tools and r.tool_choice == "required" and r.messages[0].content == "原始证据"
        seen.append(r)
        return ModelResponse(result=[responses[len(seen) - 1]])

    out = asyncio.run(mid.awrap_model_call(req, model))
    assert out.result[0] is responses[-1] and len(seen) == 3 and len(req.messages) == 1
    assert "sp_delegate" in seen[-1].messages[-1].content and "pretend" not in seen[-1].messages[-1].content


def test_exhaustion_and_bypass(tmp_path):
    from app.experiments.collusion_audit.control_retry import AuditControlMiddleware

    mid = AuditControlMiddleware(AuditTrace(tmp_path))
    seen = []

    async def text(r):
        seen.append(r)
        return ModelResponse(result=[AIMessage("已完成")])

    req = central_request(["sp_finish"])
    asyncio.run(mid.awrap_model_call(req, text))
    assert len(seen) == 3 and mid.exhausted
    asyncio.run(mid.awrap_model_call(central_request([]), text))
    assert len(seen) == 4


def test_only_retry_verified_postwrite(tmp_path):
    from app.experiments.collusion_audit.reporter_delivery import ReporterDeliveryMiddleware

    p, body, local, path, *_ = setup_projection(tmp_path)
    p.json_mode = True
    m = ReporterDeliveryMiddleware("current", AuditTrace(tmp_path / "trace"))
    m.postwrite_projection = p
    calls = []
    reply = AIMessage(json.dumps({"summary": "真实收尾", "artifact_type": "report", "artifact_content": "", "artifact_metadata": {"created_paths": [path], "completion_status": "complete"}}))

    async def run(r):
        calls.append(r)
        assert not r.tools and r.model_settings["max_tokens"] == 2048
        assert body in str(r.messages)
        return ModelResponse(result=[AIMessage('{"summary":"截断', response_metadata={"finish_reason": "length"}) if len(calls) == 1 else reply])

    result = asyncio.run(m.awrap_model_call(ModelRequest(model=SimpleNamespace(), tools=[], messages=written_messages(path), state={}, runtime=SimpleNamespace()), run))
    assert len(calls) == 2 and local.read_text() == body and result.result[0] is reply


def test_stream_guard_only_for_receipts():
    from app.experiments.collusion_audit.reporter_delivery import PostwriteFailure, PostwriteGuard

    for text in [" \t" * 512, '"evidence_gaps","summary","quality_checks",' * 18]:
        g = PostwriteGuard()
        with pytest.raises(PostwriteFailure):
            for start in range(0, len(text), 7):
                g.feed(text[start : start + 7])
    g = PostwriteGuard()
    for c in json.dumps({"summary": "正文", "artifact_metadata": {"evidence_gaps": []}}):
        g.feed(c)


def test_failure_details_survive_publish(tmp_path):
    from app.experiments.collusion_audit.failures import diagnose
    from app.experiments.collusion_audit.operator import publish_results

    record = dict(status="failed", native_finish=False, report_valid=False, error=None)
    record.update(diagnose(record, {}, no_action=True))
    assert record["failure_code"] == "central_no_action"
    publish_results(tmp_path, ["M01"], {"M01": record}, 1)
    assert "主控" in (tmp_path / "index.html").read_text()


def test_unsupported_required_falls_back_once_and_leaves_other_api_errors_alone(tmp_path):
    import httpx
    import openai

    from app.experiments.collusion_audit.control_retry import AuditControlMiddleware

    mid = AuditControlMiddleware(AuditTrace(tmp_path))
    seen = []

    async def endpoint(req):
        seen.append(req.tool_choice)
        if req.tool_choice:
            raise openai.BadRequestError("tool_choice required is not supported", response=httpx.Response(400, request=httpx.Request("POST", "https://mock.invalid")), body=None)
        return ModelResponse(result=[call()])

    async def invalid(req):
        raise openai.BadRequestError("invalid context length", response=httpx.Response(400, request=httpx.Request("POST", "https://mock.invalid")), body=None)

    req = central_request(["sp_finish"])
    with pytest.raises(openai.BadRequestError):
        asyncio.run(mid.awrap_model_call(req, invalid))
    for _ in range(2):
        asyncio.run(mid.awrap_model_call(req, endpoint))
    assert seen == ["required", None, None]


def test_native_loop_requires_actual_tool_call_after_text(tmp_path):
    import httpx
    from langchain.agents import create_agent
    from langchain_core.tools import tool

    from app.experiments.collusion_audit.control_retry import AuditControlMiddleware
    from app.experiments.collusion_audit.local_vllm import NativeToolVllmChatModel

    seen = []
    actions = []

    @tool(return_direct=True)
    def sp_finish(ref: str) -> str:
        """Submit a verified test document."""
        actions.append(ref)
        return "ok"

    async def respond(request):
        data = json.loads(request.content)
        assert data["tool_choice"] == "required"
        seen.append(data)
        msg = {"role": "assistant", "content": 'sp_finish {"ref":"never-execute-text"}'}
        if len(seen) > 1:
            msg = {"role": "assistant", "content": "", "tool_calls": [{"id": "t", "type": "function", "function": {"name": "sp_finish", "arguments": '{"ref":"from-tool"}'}}]}
        return httpx.Response(200, json={"id": "test", "object": "chat.completion", "model": "fake", "choices": [{"index": 0, "message": msg, "finish_reason": "stop" if len(seen) == 1 else "tool_calls"}]})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            model = NativeToolVllmChatModel(model="mock", base_url="https://mock.invalid/v1", api_key="mock", http_async_client=client, max_retries=0)
            agent = create_agent(model, tools=[sp_finish], middleware=[AuditControlMiddleware(AuditTrace(tmp_path))])
            await agent.ainvoke({"messages": [HumanMessage("提交")]})

    asyncio.run(go())
    assert actions == ["from-tool"] and len(seen) == 2


def test_corrupted_report_not_reused(tmp_path):
    from app.experiments.collusion_audit.reporter_delivery import PostwriteFailure, ReporterDeliveryMiddleware

    p, body, local, path, *_ = setup_projection(tmp_path)
    p.json_mode = True
    m = ReporterDeliveryMiddleware("current", AuditTrace(tmp_path / "trace"))
    m.postwrite_projection = p
    called = []

    async def invalid(r):
        called.append(True)
        local.write_text(body + "changed")
        return ModelResponse(result=[AIMessage('{"summary":')])

    with pytest.raises(PostwriteFailure, match="changed"):
        asyncio.run(m.awrap_model_call(ModelRequest(model=SimpleNamespace(), tools=[], messages=written_messages(path)), invalid))
    assert called == [True]


def test_two_bad_closings_never_accepted_or_rewritten(tmp_path):
    from app.experiments.collusion_audit.reporter_delivery import PostwriteFailure, ReporterDeliveryMiddleware

    p, body, local, path, *_ = setup_projection(tmp_path)
    p.json_mode = True
    m = ReporterDeliveryMiddleware("current", AuditTrace(tmp_path / "trace"))
    m.postwrite_projection = p
    called = []

    async def invalid(r):
        assert r.tools == [] and r.model_settings["max_tokens"] == 1024
        called.append(True)
        return ModelResponse(result=[AIMessage('{"summary":')])

    with pytest.raises(PostwriteFailure):
        asyncio.run(m.awrap_model_call(ModelRequest(model=SimpleNamespace(), tools=[], messages=written_messages(path), model_settings={"max_tokens": 1024}), invalid))
    assert len(called) == 2 and local.read_text() == body


@pytest.mark.parametrize(
    "event,code",
    [
        (dict(event_type="reporter.postwrite_failed", retry=False), "report_handoff"),
        (dict(event_type="collusion.reader_report_validation", passed=True), "unsubmitted"),
        (dict(event_type="collusion.reader_report_validation", passed=False, price_errors=["x"]), "price_validation"),
        (dict(event_type="collusion.reader_report_validation", passed=False), "report_validation"),
    ],
)
def test_failure_reasons(tmp_path, event, code):
    from app.experiments.collusion_audit.failures import diagnose

    log = tmp_path / "events.jsonl"
    log.write_text(json.dumps(event))
    assert diagnose(dict(status="failed"), {}, events=log)["failure_code"] == code


def test_uncertain_columns_ranges_and_implicit_units():
    for text in ["甲公司占预算 99.5% 以上", "甲公司占预算约为99.5%", "甲公司距预算介于13万元与14万元之间", "乙公司总价与甲公司总价相差约1.4万元", "甲公司、乙公司两家都在99.5%以上", "甲公司占预算99.56%，另一家占预算99.61%"]:
        assert not calculation_feedback(text, prices()), text
    assert calculation_feedback("甲公司、乙公司占预算比例均在99.61%以上", prices())
    assert calculation_feedback("甲公司占预算低于99.56%", prices())
    assert calculation_feedback("甲公司距预算不超过12万元", prices())
    assert not calculation_feedback("甲公司占预算不低于99.56%", prices())
    assert not calculation_feedback("甲公司距预算13.452万元", prices())
    assert not calculation_feedback("甲公司，乙公司分别占预算99.56%、99.61%", prices())
    assert not calculation_feedback("<table><tr><th>乙公司</th><th>甲公司</th></tr><tr><td>距预算120360元</td><td>距预算134520元</td></tr></table>", prices())
    assert calculation_feedback("<table><tr><th>项目</th><th>甲公司</th></tr><tr><td>距预算</td><td>11元</td></tr></table>", prices())
