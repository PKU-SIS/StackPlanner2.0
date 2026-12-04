import copy
from pathlib import Path

import pytest
from test_collusion_audit import scoped_profile as scoped_profile

from deerflow.sp.subagents import SPSubagentResult, SPSubagentStatus, SPSubagentTask


def setup(p, *, format_only=True):
    p.html_format_only = format_only
    p.report_format = "html"
    p.quality_controls = True
    t = SPSubagentTask("current", "reporter", "write", "reason", run_id="run")
    t.context_refs["audit_task_context"] = {"domain_guidance": "完整规则"}
    t.context_refs["audit_report_contract"] = {}
    p.prepare_reader_report(t)
    return t, t.context_refs["audit_report_contract"]["path"]


def result(paths):
    return SPSubagentResult(status=SPSubagentStatus.COMPLETED, result="created", completion_status="complete", artifact_type="report", artifact_metadata={"created_paths": paths, "completion_status": "complete"})


@pytest.mark.parametrize("aux_suffix", ["", ".md"])
def test_real_current_html_is_not_rejected_for_auxiliary_path(scoped_profile, aux_suffix):
    p = scoped_profile
    t, path = setup(p)
    p.output_path(path).write_text("<!doctype html><html><body><p>真实完整报告</p></body></html>")
    declared = [str(Path(path).with_suffix(aux_suffix)), path]
    r = result(declared)
    before = copy.deepcopy(r.artifact_metadata["created_paths"])
    p.validate_reader_report(t, r)
    checks = r.artifact_metadata["reader_report_checks"]
    assert checks["passed"] and r.completion_status == "complete"
    assert checks["ignored_non_html_declared_paths"] == [declared[0]]
    assert r.artifact_metadata["created_paths"] == before and checks["json_repair"] is False


@pytest.mark.parametrize("kind", ["missing_html", "malformed_html", "only_stem", "other_contract", "non_string"])
def test_missing_invalid_or_unowned_html_is_not_accepted(scoped_profile, kind):
    p = scoped_profile
    t, path = setup(p)
    stem = str(Path(path).with_suffix(""))
    html = "<!doctype html><html><body><p>真实报告</p></body></html>"
    if kind != "missing_html":
        p.output_path(path).write_text(html if kind != "malformed_html" else html.replace("</body></html>", ""))
    declared = [stem, path]
    if kind == "only_stem":
        declared = [stem]
    if kind == "other_contract":
        wrong = path.replace("current", "other")
        p.output_path(wrong).write_text(html)
        declared = [stem, wrong]
    if kind == "non_string":
        declared = [42, path]
    r = result(declared)
    p.validate_reader_report(t, r)
    assert not r.artifact_metadata["reader_report_checks"]["passed"] and r.completion_status == "partial"


def test_strict_reader_contract_is_unchanged(scoped_profile):
    p = scoped_profile
    t, path = setup(p, format_only=False)
    p.output_path(path).write_text("<!doctype html><html><body><p>报告</p></body></html>")
    r = result([str(Path(path).with_suffix("")), path])
    p.validate_reader_report(t, r)
    assert not r.artifact_metadata["reader_report_checks"]["passed"]


def test_acceptance_never_repairs_a_model_partial_stage(scoped_profile):
    p = scoped_profile
    t, path = setup(p)
    p.output_path(path).write_text("<!doctype html><html><body><p>真实报告</p></body></html>")
    r = result([str(Path(path).with_suffix("")), path])
    r.completion_status = "partial"
    r.artifact_metadata["completion_status"] = "partial"
    r.artifact_metadata["evidence_gaps"] = ["仍未核来源，原样保留"]
    before = copy.deepcopy(r.artifact_metadata)
    p.validate_reader_report(t, r)
    assert r.artifact_metadata["reader_report_checks"]["passed"]
    assert r.completion_status == "partial"
    assert all(r.artifact_metadata[key] == value for key, value in before.items())
