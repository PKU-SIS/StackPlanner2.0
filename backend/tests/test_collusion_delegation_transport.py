import json
from types import SimpleNamespace

from langchain_core.messages import HumanMessage, ToolMessage
from test_collusion_audit import scoped_profile as scoped_profile

from app.experiments.collusion_audit.delegation_transport import DelegationTransport, expand_tool_strings, project_tool_strings


def test_tool_string_dedup_roundtrips_full_literals_across_messages():
    text = "原件完整双端文字与原始标点必须逐字保留。" * 40
    a = {"pool": {"T1": text}, "numbers": [1, 2]}
    b = {"rows": [{"text_a": text, "text_b": text, "scope": "历史合同不等于本次响应"}]}
    original = [ToolMessage(content=json.dumps(a, ensure_ascii=False), tool_call_id="a"), ToolMessage(content=json.dumps(b, ensure_ascii=False), tool_call_id="b")]
    out, stats = project_tool_strings(original)
    assert stats["reused_strings"] >= 2
    assert sum(len(x.content) for x in out) < sum(len(x.content) for x in original)
    assert expand_tool_strings(out) == [a, b]
    assert json.loads(original[1].content) == b
    twice, _ = project_tool_strings(out)
    assert [m.content for m in twice] == [m.content for m in out]


def test_invalid_json_and_existing_marker_or_duplicate_call_id_are_not_repaired():
    raw = "{invalid-json"
    ms = [ToolMessage(content=raw, tool_call_id="a"), ToolMessage(content='{"$sp_input_ref":["tool:x","/a"]}', tool_call_id="b")]
    out, stats = project_tool_strings(ms)
    assert [m.content for m in out] == [m.content for m in ms] and not stats["reused_strings"]
    long = json.dumps({"text": "字" * 800}, ensure_ascii=False)
    ms = [ToolMessage(content=long, tool_call_id="a"), ToolMessage(content=long, tool_call_id="a")]
    out, stats = project_tool_strings(ms)
    assert not stats["reused_strings"]


class Request(SimpleNamespace):
    def override(self, **kw):
        return Request(**{**self.__dict__, **kw})


def test_reminder_repeats_exact_native_assignment_and_stays_disabled_by_default():
    task = SimpleNamespace(action_id="native-a", task="只取得真实工具回执和集合规模。", expected_output="原生阶段Artifact，保留来源和缺口。", subagent_type="coder")
    req = Request(messages=[HumanMessage(content="原始目标"), ToolMessage(content='{"status":"partial"}', tool_call_id="a")])
    assert DelegationTransport(task).project(req) is req
    m = DelegationTransport(task, enabled=True)
    out = m.project(req)
    assert task.task in out.messages[-1].content and task.expected_output in out.messages[-1].content
    assert "原生" in out.messages[-1].content
    assert len(m.project(out).messages) == len(out.messages)


def test_existing_fact_note_pointers_still_resolve_when_string_leaf_is_shared():
    from app.experiments.collusion_audit.delegation_transport import expand_value

    text = "原始证据正文逐字保留，包括标点、换行\n与相对来源。" * 30
    a = {"x/y~z": text}
    b = {"nested": {"quote": text}}
    ms = [ToolMessage(content=json.dumps(a, ensure_ascii=False), tool_call_id="a"), ToolMessage(content=json.dumps(b, ensure_ascii=False), tool_call_id="b")]
    out, _ = project_tool_strings(ms)
    roots = {"tool:" + m.tool_call_id: json.loads(m.content) for m in out}
    note = {"from_fact_note": {"$sp_input_ref": ["tool:b", "/nested/quote"]}}
    assert expand_value(note, roots) == {"from_fact_note": text}


def test_new_facts_and_different_punctuation_are_never_replaced_by_similarity():
    a = "原始证据一处标点必须保留，不能归一化后当作同一原句。" * 25
    b = a.replace("，", "；", 1)
    ms = [ToolMessage(content=json.dumps({"quote": a}, ensure_ascii=False), tool_call_id="a"), ToolMessage(content=json.dumps({"quote": b, "number": 42}, ensure_ascii=False), tool_call_id="b")]
    out, stats = project_tool_strings(ms)
    assert stats["reused_strings"] == 0
    assert json.loads(out[1].content)["quote"] == b


def test_reporter_reminder_keeps_full_html_budget_and_native_next_steps():
    task = SimpleNamespace(action_id="native-report", task="写出完整HTML报告。", expected_output="完整HTML文件。", subagent_type="reporter")
    req = Request(messages=[HumanMessage(content="all facts")])
    out = DelegationTransport(task, enabled=True).project(req)
    assert "完整HTML" in out.messages[-1].content
    assert "800" not in out.messages[-1].content
    assert "Central自主决定" in out.messages[-1].content


def test_profile_enables_transport_only_for_explicit_local_general_quality(scoped_profile):
    from app.experiments.collusion_audit.delegation_transport import DelegationTransport
    from deerflow.sp.subagents import SPSubagentTask

    p = scoped_profile
    task = SPSubagentTask("a", "researcher", "核验真实原文", "research")
    for local, quality, expected in [(False, True, False), (True, False, False), (True, True, True)]:
        p.local_context_compat = local
        p.general_quality = quality
        layers = p.extensions().subagent_middlewares(task)
        assert any(isinstance(layer, DelegationTransport) for layer in layers) == expected
