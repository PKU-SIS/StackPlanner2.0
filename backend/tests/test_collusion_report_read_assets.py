"""Reporter can omit approved CSS/JS from a reread without changing its body."""

import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import HumanMessage, ToolMessage

from app.experiments.collusion_audit.template_assets import expand_assets, reference_template


def request(message):
    return SimpleNamespace(messages=[message], override=lambda **kw: SimpleNamespace(**kw))


def test_report_reread_reuses_exact_assets_and_roundtrips_full_html():
    from app.experiments.collusion_audit.prompt_references import LosslessFactsNoteMiddleware

    html = expand_assets(reference_template()).replace("{{PROJECT_NAME}}", "真实项目")
    original = ToolMessage(name="read_file", tool_call_id="a", content=json.dumps({"file_path": "/mnt/user-data/outputs/report.html", "text": html, "offset": 0}, ensure_ascii=False))
    got = LosslessFactsNoteMiddleware(enabled=True, compact_report_assets=True).project(request(original)).messages[0]
    body = json.loads(got.content)
    assert expand_assets(body["text"]) == html
    assert body["offset"] == 0 and body["file_path"] == "/mnt/user-data/outputs/report.html"
    assert len(got.content) < len(original.content) / 2
    assert json.loads(original.content)["text"] == html


@pytest.mark.parametrize("enabled,role_enabled", [(False, True), (True, False)])
def test_feature_and_role_defaults_do_not_change_messages(enabled, role_enabled):
    from app.experiments.collusion_audit.prompt_references import LosslessFactsNoteMiddleware

    html = expand_assets(reference_template())
    message = ToolMessage(name="read_file", tool_call_id="a", content=json.dumps({"file_path": "/mnt/user-data/outputs/report.html", "text": html}))
    req = request(message)
    assert LosslessFactsNoteMiddleware(enabled=enabled, compact_report_assets=role_enabled).project(req) is req


@pytest.mark.parametrize("path,name", [("/project/evidence.html", "read_file"), ("/knowledge/pages.md", "read_file"), ("/mnt/user-data/outputs/report.html", "project_read")])
def test_evidence_and_other_tools_are_never_compacted(path, name):
    from app.experiments.collusion_audit.prompt_references import LosslessFactsNoteMiddleware

    message = ToolMessage(name=name, tool_call_id="a", content=json.dumps({"file_path": path, "text": expand_assets(reference_template())}))
    req = request(message)
    assert LosslessFactsNoteMiddleware(enabled=True, compact_report_assets=True).project(req) is req


def test_custom_css_malformed_json_and_partial_reads_stay_literal():
    from app.experiments.collusion_audit.prompt_references import LosslessFactsNoteMiddleware

    html = expand_assets(reference_template())
    cases = [html.replace("<style>", "<style>/* custom */", 1), html.split("</style>")[0] + "</style>", "真实独立原文。"]
    for text in cases:
        message = ToolMessage(name="read_file", tool_call_id="a", content=json.dumps({"file_path": "/mnt/user-data/outputs/report.html", "text": text}))
        req = request(message)
        assert LosslessFactsNoteMiddleware(enabled=True, compact_report_assets=True).project(req) is req
    req = request(ToolMessage(name="read_file", tool_call_id="bad", content='{"file_path":'))
    assert LosslessFactsNoteMiddleware(enabled=True, compact_report_assets=True).project(req) is req
    human = request(HumanMessage(content=html))
    assert LosslessFactsNoteMiddleware(enabled=True, compact_report_assets=True).project(human) is human
