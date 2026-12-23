from types import SimpleNamespace

from deerflow.sp.actions.handlers.delegate import _report_literal_provenance_gaps, _required_report_literal_tokens
from deerflow.sp.actions.run_policy import active_run_policy


def test_host_can_supply_literal_requirements_and_sources_only_while_bound():
    ctx = SimpleNamespace(state={})
    act = SimpleNamespace(task="删除 `X-123`", expected_output="", input_refs=[])

    def required():
        return _required_report_literal_tokens(act, ctx, context_refs={})

    assert required() == ["X-123"]
    token = active_run_policy.set(SimpleNamespace(report_required_literals=lambda tokens: [], report_authoritative_text=lambda: "项目 SAMPLE-0000001；处理器17-10700"))
    try:
        assert required() == []
        assert _report_literal_provenance_gaps("SAMPLE-0000001 I7-10700", required_tokens=["A-123"])[0] == ["I7-10700"]
    finally:
        active_run_policy.reset(token)
    assert required() == ["X-123"]
    assert _report_literal_provenance_gaps("SAMPLE-0000001", required_tokens=["A-123"])[0] == ["SAMPLE-0000001"]
