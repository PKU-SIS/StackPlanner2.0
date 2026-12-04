"""A write assignment is not acknowledgement-only; defaults and native gates stay."""

from types import SimpleNamespace

import pytest
from langchain_core.messages import HumanMessage
from test_collusion_audit import scoped_profile as scoped_profile

from app.experiments.collusion_audit.delegation_transport import DelegationTransport
from deerflow.sp.subagents import SPSubagentTask
from deerflow.subagents.config import SubagentConfig


class Request(SimpleNamespace):
    def override(self, **changes):
        return Request(**{**self.__dict__, **changes})


def test_actual_reporter_prompt_disambiguates_read_stop_and_required_write(scoped_profile):
    profile = scoped_profile
    profile.html_format_only = True
    profile.report_format = "html"
    profile.quality_controls = True
    task = SPSubagentTask("report", "reporter", "写出完整HTML报告", "reason")
    task.context_refs["audit_report_contract"] = {"path": "/mnt/user-data/outputs/report.html"}
    config = profile.configure_subagent(task, SubagentConfig("reporter", "description"))
    assert "不禁止必要的write_file" in config.system_prompt
    assert "不能仅回复Acknowledged" in config.system_prompt
    assert "只有成功写入报告后" in config.system_prompt
    assert config.tools is None or "write_file" in config.tools


@pytest.mark.parametrize("role", ["coder", "researcher", "perception"])
def test_other_roles_are_not_forced_to_write_reports(scoped_profile, role):
    profile = scoped_profile
    profile.html_format_only = True
    task = SPSubagentTask("work", role, "完成当前取证", "reason")
    config = profile.configure_subagent(task, SubagentConfig(role, "description"))
    assert "不禁止必要的write_file" not in config.system_prompt


def test_disabled_format_only_keeps_original_prompt(scoped_profile):
    profile = scoped_profile
    task = SPSubagentTask("report", "reporter", "撰写报告", "reason")
    task.context_refs["audit_report_contract"] = {"path": "/mnt/user-data/outputs/report.html"}
    config = profile.configure_subagent(task, SubagentConfig("reporter", "description"))
    assert "不禁止必要的write_file" not in config.system_prompt


def test_final_reminder_preserves_goal_without_selecting_a_role_or_auto_passing():
    task = SimpleNamespace(action_id="report", task="完整HTML", expected_output="真实文件", subagent_type="reporter")
    req = Request(messages=[HumanMessage("facts")])
    assert DelegationTransport(task).project(req) is req
    projected = DelegationTransport(task, enabled=True).project(req)
    last = projected.messages[-1].content
    assert "write_file" in last and "Acknowledged" in last
    assert task.task in last and task.expected_output in last
    assert "Central自主决定" in last
    assert len(DelegationTransport(task, enabled=True).project(projected).messages) == len(projected.messages)
