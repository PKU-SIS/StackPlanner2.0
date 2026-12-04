"""Stage concision must preserve all actual input facts and native decisions."""

import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import HumanMessage, ToolMessage

from app.experiments.collusion_audit.delegation_transport import DelegationTransport


class Request(SimpleNamespace):
    def override(self, **kw):
        return Request(**{**self.__dict__, **kw})


def sample(role):
    task = SimpleNamespace(action_id="a", task="按本次受托范围核实原文并返回阶段结果", expected_output="原生阶段结果", subagent_type=role)
    ms = [HumanMessage("完整审核规则与判断方式"), ToolMessage(json.dumps({"source": "完整原文", "text": "财务与审计准则、完整双端证据正文。。1.、。），" * 1000}, ensure_ascii=False), tool_call_id="source")]
    return task, Request(messages=ms)


@pytest.mark.parametrize("role", ["researcher", "coder", "perception"])
def test_stage_guide_requires_actual_json_not_ack_and_does_not_copy_exclusions(role):
    task, req = sample(role)
    out = DelegationTransport(task, enabled=True).project(req)
    guide = out.messages[-1].content
    assert "单一完整的原生阶段JSON" in guide and "确认语" in guide
    assert "合理排除项" in guide and "不逐段抄写" in guide
    assert "独立新增风险" in guide and "Central自主决定" in guide
    assert [m.content for m in out.messages[:-1]] == [m.content for m in req.messages]
    assert task.task in guide and task.expected_output in guide


def test_reporter_keeps_complete_html_delivery_without_stage_length_guidance():
    task, req = sample("reporter")
    out = DelegationTransport(task, enabled=True).project(req)
    guide = out.messages[-1].content
    assert "完整HTML" in guide and "合理排除项" not in guide and "800" not in guide


def test_stage_guide_default_off():
    task, req = sample("researcher")
    assert DelegationTransport(task).project(req) is req
