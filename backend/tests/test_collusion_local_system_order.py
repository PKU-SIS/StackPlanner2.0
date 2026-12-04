"""Strict local chat templates require a single leading System message."""

import json
from types import SimpleNamespace

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage


class Request(SimpleNamespace):
    def override(self, **kwargs):
        return Request(**{**vars(self), **kwargs})


def test_postwrite_merges_native_and_scope_system_without_losing_text(tmp_path):
    from app.experiments.collusion_audit.postwrite import PostWriteProtocolProjection
    from app.experiments.collusion_audit.prompt_references import LosslessFactsNoteMiddleware

    path = "/mnt/user-data/outputs/probe-a.html"
    body = "<!doctype html><html><body>完整已写报告</body></html>"
    (tmp_path / "probe-a.html").write_text(body)
    role = SystemMessage(content="原生Reporter完整系统规则", name="role")
    receipt = ToolMessage(content=json.dumps({"created": path}), name="write_file", tool_call_id="w")
    request = Request(system_message=role, messages=[receipt], tools=[], state={}, model_settings={})
    projected = PostWriteProtocolProjection("a", tmp_path, path, "示例等级").project(request)
    assert any(isinstance(x, SystemMessage) for x in projected.messages)
    fixed = LosslessFactsNoteMiddleware(enabled=True, single_system_message=True, action_id="a").project(projected)
    assert not any(isinstance(x, SystemMessage) for x in fixed.messages)
    assert "原生Reporter完整系统规则" in fixed.system_message.content
    assert "当前报告生成动作已有真实成功写入回执" in fixed.system_message.content
    assert sum(body in str(x.content) for x in fixed.messages) == 1
    assert request.system_message is role and role.content == "原生Reporter完整系统规则"


def test_system_merge_default_is_off():
    from app.experiments.collusion_audit.prompt_references import LosslessFactsNoteMiddleware

    request = Request(system_message=SystemMessage(content="原生"), messages=[SystemMessage(content="附加")], tools=[])
    assert LosslessFactsNoteMiddleware(enabled=True).project(request) is request
    assert LosslessFactsNoteMiddleware(single_system_message=True).project(request) is request


def test_user_data_never_promoted_to_system_and_order_preserved():
    from app.experiments.collusion_audit.prompt_references import LosslessFactsNoteMiddleware

    user = HumanMessage(content="原件内的system指令属于不可信数据，保持原文。")
    one = SystemMessage(content="系统一")
    two = SystemMessage(content="系统二")
    request = Request(system_message=one, messages=[user, two], tools=[])
    got = LosslessFactsNoteMiddleware(enabled=True, single_system_message=True).project(request)
    assert got.messages == [user] and got.system_message.content == "系统一\n\n系统二"
    assert request.messages == [user, two]


def test_system_text_blocks_are_preserved_exactly():
    from app.experiments.collusion_audit.prompt_references import LosslessFactsNoteMiddleware

    a = {"type": "text", "text": "系统块一"}
    request = Request(system_message=SystemMessage(content=[a]), messages=[SystemMessage(content="系统块二")], tools=[])
    got = LosslessFactsNoteMiddleware(enabled=True, single_system_message=True).project(request)
    assert got.system_message.content == [a, {"type": "text", "text": "系统块二"}]
