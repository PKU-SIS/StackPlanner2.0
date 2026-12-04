"""Static offline assets are reused explicitly; model prose is never repaired."""

import asyncio
import json

import pytest
from test_collusion_audit import scoped_profile as scoped_profile


def test_explicit_asset_roundtrip_keeps_every_model_written_character():
    from app.experiments.collusion_audit.html_report import template_text
    from app.experiments.collusion_audit.template_assets import SCRIPT_REF, STYLE_REF, expand_assets, reference_template

    original = template_text()
    compact = reference_template()
    assert len(compact) < len(original) * 0.6
    assert expand_assets(compact) == original
    body = "<p>企业甲：我单位承诺；企业乙：我单位承诺；原文不改。），</p>"
    text = "<!doctype html><html><head>" + STYLE_REF + "</head><body>" + body + SCRIPT_REF + "</body></html>"
    expanded = expand_assets(text)
    assert body in expanded and expanded.count(body) == 1
    assert expanded.replace(expand_assets(STYLE_REF + SCRIPT_REF), "") != text  # Separate assets are explicit, not a body rewrite.
    assert STYLE_REF not in expanded and SCRIPT_REF not in expanded


def test_no_implicit_repair_and_missing_asset_reference_is_rejected():
    from app.experiments.collusion_audit.template_assets import SCRIPT_REF, STYLE_REF, expand_assets

    assert expand_assets("<p>原文且没有宏</p>") == "<p>原文且没有宏</p>"
    for bad in [STYLE_REF, SCRIPT_REF, STYLE_REF + STYLE_REF + SCRIPT_REF]:
        with pytest.raises(ValueError):
            expand_assets(bad)
    malformed = "<p>截断段落" + STYLE_REF + SCRIPT_REF
    assert expand_assets(malformed).startswith("<p>截断段落")
    assert "</html>" not in expand_assets(malformed)


@pytest.mark.parametrize("enabled", [False, True])
def test_writer_expansion_is_opt_in_and_traces_original_input(tmp_path, enabled):
    from app.experiments.collusion_audit.template_assets import SCRIPT_REF, STYLE_REF, expand_assets
    from app.experiments.collusion_audit.tools import AuditTools
    from app.experiments.tender_audit.observability import AuditTrace

    a = AuditTools("M08", tmp_path, tmp_path / "out", tmp_path / "cache", AuditTrace(tmp_path / "trace"), quality_controls=True, rule_level_review=True, report_format="html")
    a.local_context_compat = enabled
    t = next(t for t in a.build() if t.name == "write_file")
    content = "<html><head>" + STYLE_REF + "</head><body><p>完整双方证据，不改变分号；</p>" + SCRIPT_REF + "</body></html>"
    result = json.loads(asyncio.run(t.ainvoke({"path": "/mnt/user-data/outputs/new.html", "content": content})))
    assert result.get("created") == "/mnt/user-data/outputs/new.html"
    assert (a.outputs / "new.html").read_text() == (expand_assets(content) if enabled else content)
    records = [json.loads(line) for line in (tmp_path / "trace/tool_calls.jsonl").read_text().splitlines()]
    assert records[-1]["arguments"]["content"] == content


@pytest.mark.parametrize("enabled", [False, True])
def test_only_local_reporter_gets_asset_references(scoped_profile, enabled):
    from app.experiments.collusion_audit.profile import CollusionProfile
    from app.experiments.collusion_audit.template_assets import SCRIPT_REF, STYLE_REF
    from deerflow.sp.subagents import SPSubagentTask

    p = CollusionProfile(scoped_profile.rule, scoped_profile.project, scoped_profile.outputs, scoped_profile.outputs / "asset-cache", scoped_profile.trace, quality_controls=True, rule_level_review=True, report_format="html")
    p.local_context_compat = enabled
    t = SPSubagentTask("a", "reporter", "生成报告", "test")
    p.prepare_task(t)
    ctx = t.context_refs["reader_report_context"]
    assert (STYLE_REF in ctx["layout_template"]) == enabled
    assert (SCRIPT_REF in ctx["layout_template"]) == enabled
    assert t.context_refs["audit_task_context"]["rule"] == p.rule
