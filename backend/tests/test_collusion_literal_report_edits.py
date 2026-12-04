"""Exact agent-selected edits create a new report; never infer or repair content."""

import hashlib
import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import ToolMessage
from test_collusion_audit import scoped_profile as scoped_profile


def test_literal_edits_preserve_evidence_and_old_report(tmp_path):
    from app.experiments.collusion_audit.report_edits import revise_html

    source = "<html><p>规则M05</p><blockquote>原文。。1.、</blockquote></html>"
    (tmp_path / "old.html").write_text(source)
    receipt = revise_html(tmp_path, "/mnt/user-data/outputs/old.html", "/mnt/user-data/outputs/new.html", [{"old_text": "规则M05", "new_text": "本项规则", "expected_count": 1}])
    assert (tmp_path / "old.html").read_text() == source
    assert (tmp_path / "new.html").read_text() == source.replace("规则M05", "本项规则")
    assert receipt["sha256"] == hashlib.sha256((tmp_path / "new.html").read_bytes()).hexdigest()
    assert receipt["all_other_text_unchanged"]


@pytest.mark.parametrize(
    "changes", [[{"old_text": "absent", "new_text": "x"}], [{"old_text": "规则", "new_text": "x", "expected_count": 2}], [{"old_text": "", "new_text": "x"}], [{"old_text": "规则", "new_text": "x", "expected_count": True}]]
)
def test_mismatch_is_atomic_and_never_guesses(tmp_path, changes):
    from app.experiments.collusion_audit.report_edits import revise_html

    (tmp_path / "old.html").write_text("<p>规则</p>")
    with pytest.raises(ValueError):
        revise_html(tmp_path, "/mnt/user-data/outputs/old.html", "/mnt/user-data/outputs/new.html", changes)
    assert not (tmp_path / "new.html").exists() and (tmp_path / "old.html").read_text() == "<p>规则</p>"


@pytest.mark.parametrize(
    "source,target",
    [
        ("/project/original.html", "/mnt/user-data/outputs/new.html"),
        ("/mnt/user-data/outputs/old.html", "/mnt/user-data/outputs/../other.html"),
        ("/mnt/user-data/outputs/old.html", "/mnt/user-data/outputs/old.html"),
        ("/mnt/user-data/outputs/old.html", "/mnt/user-data/outputs/new.md"),
    ],
)
def test_scope_no_overwrite_and_html_only(tmp_path, source, target):
    from app.experiments.collusion_audit.report_edits import revise_html

    (tmp_path / "old.html").write_text("原文")
    with pytest.raises((ValueError, FileExistsError)):
        revise_html(tmp_path, source, target, [])
    assert (tmp_path / "old.html").read_text() == "原文"


def test_explicit_script_reference_is_expanded_without_other_changes(tmp_path):
    from app.experiments.collusion_audit.report_edits import revise_html
    from app.experiments.collusion_audit.template_assets import SCRIPT_REF, _assets

    source = "<html><p>全部真实证据保留</p><script>bad()</script></html>"
    (tmp_path / "old.html").write_text(source)
    revise_html(tmp_path, "/mnt/user-data/outputs/old.html", "/mnt/user-data/outputs/new.html", [{"old_text": "<script>bad()</script>", "new_text": SCRIPT_REF}])
    assert (tmp_path / "new.html").read_text() == source.replace("<script>bad()</script>", _assets()[2])


def test_success_receipt_closes_tools_and_reaches_native_postwrite(tmp_path):
    from test_collusion_postwrite_projection_v35 import request

    from app.experiments.collusion_audit.closing import BudgetClosingMiddleware
    from app.experiments.collusion_audit.postwrite import PostWriteProtocolProjection
    from app.experiments.collusion_audit.report_edits import revise_html

    (tmp_path / "old.html").write_text("<html><p>原文。。</p></html>")
    virtual = "/mnt/user-data/outputs/M07-report-current.html"
    receipt = revise_html(tmp_path, "/mnt/user-data/outputs/old.html", virtual, [])
    message = ToolMessage(json.dumps(receipt), name="revise_html", tool_call_id="edit")
    req = request([message], tools=[SimpleNamespace(name="read_file")])
    got = BudgetClosingMiddleware(report_path=virtual, write_tool_names=("write_file", "revise_html")).project(req)
    assert got.tools == []
    projection = PostWriteProtocolProjection("current", tmp_path, virtual, "真实原值", write_tool_names=("write_file", "revise_html"))
    result = projection.project(got)
    assert receipt["sha256"] in str([m.content for m in result.messages])
    assert "<html><p>原文。。</p></html>" in str([m.content for m in result.messages])


def test_profile_default_off_and_reporter_only(scoped_profile):
    from deerflow.sp.subagents import SPSubagentTask
    from deerflow.subagents.config import SubagentConfig

    p = scoped_profile
    assert "revise_html" not in [t.name for t in p.extensions().tools]
    p.literal_report_edits = True
    p.report_format = "html"
    p.quality_controls = True
    p.extensions()
    assert "revise_html" in [t.name for t in p.tools]
    for role in ["coder", "researcher", "memory_recaller", "perception", "reporter"]:
        task = SPSubagentTask("current", role, "task", "reason")
        task.context_refs["audit_report_contract"] = {"path": "/mnt/user-data/outputs/M07-report-current.html"}
        config = p.configure_subagent(task, SubagentConfig("sp-" + role, "native"))
        assert ("revise_html" in config.tools) == (role == "reporter")


def test_crlf_and_unselected_marker_are_preserved_byte_for_byte(tmp_path):
    from app.experiments.collusion_audit.report_edits import revise_html
    from app.experiments.collusion_audit.template_assets import SCRIPT_REF

    original = ("<p>甲</p>\r\n" + SCRIPT_REF + "\r\n").encode()
    (tmp_path / "old.html").write_bytes(original)
    revise_html(tmp_path, "/mnt/user-data/outputs/old.html", "/mnt/user-data/outputs/new.html", [{"old_text": "甲", "new_text": "乙"}])
    assert (tmp_path / "new.html").read_bytes() == original.replace("甲".encode(), "乙".encode())


def test_real_html_validation_still_decides_acceptance(tmp_path):
    from test_collusion_html_reports_v21 import sample_html

    from app.experiments.collusion_audit.html_report import validate_html_report
    from app.experiments.collusion_audit.report_edits import revise_html

    original = sample_html("<p>规则M07</p>")
    (tmp_path / "old.html").write_text(original)
    assert validate_html_report(original, rule_id="M07")
    revise_html(tmp_path, "/mnt/user-data/outputs/old.html", "/mnt/user-data/outputs/fixed.html", [{"old_text": "规则M07", "new_text": "本项规则"}])
    assert not validate_html_report((tmp_path / "fixed.html").read_text(), rule_id="M07")
    revise_html(tmp_path, "/mnt/user-data/outputs/old.html", "/mnt/user-data/outputs/unchanged.html", [])
    assert validate_html_report((tmp_path / "unchanged.html").read_text(), rule_id="M07")


def test_actual_registered_tool_records_the_real_created_file(tmp_path):
    import asyncio

    from app.experiments.collusion_audit.report_edits import build_revision_tool

    (tmp_path / "old.html").write_text("<p>规则M07，证据。。</p>")
    records = []

    async def recorded(name, args, fn):
        result = fn()
        records.append((name, args, result))
        return json.dumps(result)

    tool = build_revision_tool(SimpleNamespace(outputs=tmp_path, recorded=recorded))
    result = json.loads(asyncio.run(tool.ainvoke({"source_path": "/mnt/user-data/outputs/old.html", "path": "/mnt/user-data/outputs/new.html", "replacements": [{"old_text": "规则M07", "new_text": "本项规则"}]})))
    assert records[0][0] == "revise_html" and result["created"].endswith("new.html")
    assert (tmp_path / "new.html").read_text() == "<p>本项规则，证据。。</p>"
