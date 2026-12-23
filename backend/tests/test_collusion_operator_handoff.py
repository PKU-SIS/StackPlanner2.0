"""Portable operator workflow: originals isolation, native workers and honest resume."""

import json
import threading
import time
from pathlib import Path

import pytest
from pypdf import PdfWriter

from app.experiments.collusion_audit import operator


def write_pdf(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    w = PdfWriter()
    w.add_blank_page(width=300, height=300)
    w.write(path)
    return path


def make_spec(tmp_path, **overrides):
    tender = write_pdf(tmp_path / "source/采购需求.pdf")
    bid = write_pdf(tmp_path / "source/甲企业/响应正文.pdf")
    value = {
        "project_id": "synthetic-project",
        "project_name": "虚构采购项目",
        "documents": [
            {"id": "d001", "source": str(tender), "role": "tender", "round": "1", "lot": "2"},
            {"id": "d002", "source": str(bid), "role": "bid", "bidder": "虚构甲企业", "round": "1", "lot": "2"},
        ],
        **overrides,
    }
    p = tmp_path / "inputs.json"
    p.write_text(json.dumps(value, ensure_ascii=False))
    return p, value


def test_explicit_flat_manifest_preserves_roles_and_lot_without_exposing_history(tmp_path):
    spec, value = make_spec(tmp_path)
    write_pdf(tmp_path / "source/分析结果/历史报告.pdf")
    work = tmp_path / "work"
    m = operator.stage_manifest(spec, work)
    assert [d["role"] for d in m["documents"]] == ["tender", "bid"]
    assert {d["lot"] for d in m["documents"]} == {"2"}
    assert m["documents"][1]["bidder"] == "虚构甲企业"
    assert len(list((work / "project_complete").rglob("*.pdf"))) == 2
    assert not (work / "project_complete/分析结果").exists()
    assert (work / "rules.json").is_file()
    assert operator.check_workspace(work, require_knowledge=False)["documents"] == 2
    assert value["documents"][0]["source"] not in json.dumps(m, ensure_ascii=False)


@pytest.mark.parametrize("mutation", ["no_bidder", "duplicate_id", "bad_role", "integer_lot", "history", "traversal_id", "fake_pdf", "notes"])
def test_input_errors_leave_no_published_workspace(tmp_path, mutation):
    spec, v = make_spec(tmp_path)
    if mutation == "no_bidder":
        del v["documents"][1]["bidder"]
    if mutation == "duplicate_id":
        v["documents"][1]["id"] = "d001"
    if mutation == "bad_role":
        v["documents"][1]["role"] = "historical_report"
    if mutation == "integer_lot":
        v["documents"][1]["lot"] = 2
    if mutation == "history":
        v["documents"][1]["source"] = str(write_pdf(tmp_path / "分析结果/汇总.pdf"))
    if mutation == "traversal_id":
        v["documents"][1]["id"] = "../escape"
    if mutation == "fake_pdf":
        Path(v["documents"][1]["source"]).write_text("not a PDF")
    if mutation == "notes":
        v["documents"][1]["previous_analysis"] = "专家判定"
    spec.write_text(json.dumps(v))
    with pytest.raises((ValueError, KeyError)):
        operator.stage_manifest(spec, tmp_path / "work")
    assert not (tmp_path / "work").exists()


def test_source_tampering_is_not_accepted(tmp_path):
    spec, _ = make_spec(tmp_path)
    operator.stage_manifest(spec, tmp_path / "work")
    p = next((tmp_path / "work/project_complete").rglob("*.pdf"))
    p.write_bytes(p.read_bytes() + b"tampered")
    with pytest.raises(ValueError, match="hash|SHA|changed"):
        operator.check_workspace(tmp_path / "work", require_knowledge=False)


def test_existing_workspace_never_overwritten(tmp_path):
    spec, _ = make_spec(tmp_path)
    operator.stage_manifest(spec, tmp_path / "work")
    with pytest.raises(ValueError):
        operator.stage_manifest(spec, tmp_path / "work")


def test_knowledge_scope_requires_every_pdf_ready_and_original_hash(tmp_path):
    spec, _ = make_spec(tmp_path)
    m = operator.stage_manifest(spec, tmp_path / "work")
    k = tmp_path / "work/knowledge/mineru-v1"
    k.mkdir(parents=True)
    (k / "index.json").write_text(json.dumps({"ready": True, "documents": {m["documents"][0]["id"]: {"ready": True, "source_sha256": "wrong"}}}))
    with pytest.raises(ValueError):
        operator.check_workspace(tmp_path / "work", require_knowledge=True)


def test_worker_command_preserves_latest_native_configuration(tmp_path):
    c = operator.worker_command("M08", tmp_path / "attempt", tmp_path / "work", tmp_path / "config.yaml", tmp_path / "runtime.env", 14400)
    assert c[c.index("-m") + 1] == "app.experiments.collusion_audit.runner"
    assert "--worker-directory" in c and "--rule" in c and c[c.index("--rule") + 1] == "M08"
    assert all(x in c for x in ["--all-no-thinking", "--empty-memory-recall", "--html-format-only", "--general-quality", "--literal-report-edits"])
    assert c[c.index("--reporter-max-tokens") + 1] == "32768"
    assert c[c.index("--central-retry-timeout") + 1] == "1200"
    assert not any("json-repair" in x or "next-agent" in x for x in c)


def test_queue_is_parallel_retains_failures_and_does_not_reaudit_on_resume(tmp_path, monkeypatch):
    spec, _ = make_spec(tmp_path)
    w = tmp_path / "work"
    operator.stage_manifest(spec, w)
    config = tmp_path / "config.yaml"
    config.write_text("config_version: 20\n")
    env_file = tmp_path / "runtime.env"
    env_file.write_text("DCC_MODEL_BASE_URL=https://operator.example.invalid/v1\nDCC_MODEL_API_KEY=TEST_SECRET\n")
    monkeypatch.setattr(operator, "check_workspace", lambda *a, **k: {"documents": 2})
    monkeypatch.setattr(operator, "probe_model", lambda *a, **k: {"passed": True})
    active, maximum, calls = 0, 0, []
    lock = threading.Lock()

    def worker(command, attempt, timeout, env):
        nonlocal active, maximum
        rule = command[command.index("--rule") + 1]
        with lock:
            active += 1
            maximum = max(maximum, active)
            calls.append(rule)
        time.sleep(0.05)
        attempt.mkdir(parents=True)
        valid = rule != "M02" or len(calls) > 2
        html = "<!doctype html><html><head><title>核阅</title></head><body>独立原生结果</body></html>"
        (attempt / "report.html").write_text(html)
        (attempt / "metrics.json").write_text(
            json.dumps(
                {
                    "rule_id": rule,
                    "status": "completed" if valid else "failed",
                    "native_finish": valid,
                    "report_valid": valid,
                    "duration_seconds": 0.1,
                    "llm_totals": {"calls": 2, "input_tokens": 100, "output_tokens": 20, "total_tokens": 120},
                    "token_usage_complete": True,
                }
            )
        )
        with lock:
            active -= 1
        return 0 if valid else 1

    monkeypatch.setattr(operator, "execute_worker", worker)
    result = operator.run_batch(w, config, env_file, batch_name="trial", rules=["M01", "M02"], concurrency=2)
    assert maximum == 2
    assert result["completed_rules"] == ["M01"] and result["failed_rules"] == ["M02"]
    batch = w / "runs/trial"
    assert (batch / "reports/M01.html").exists() and not (batch / "reports/M02.html").exists()
    assert "TEST_SECRET" not in (batch / "plan.json").read_text()
    with pytest.raises(ValueError):
        operator.run_batch(w, config, env_file, batch_name="trial", rules=["M01", "M02"], concurrency=2)
    result = operator.run_batch(w, config, env_file, batch_name="trial", rules=["M01", "M02"], concurrency=2, resume=True)
    assert result["completed_rules"] == ["M01", "M02"]
    # Parallel workers can acquire the recording lock in either order.
    assert sorted(calls[:2]) == ["M01", "M02"]
    assert calls[2:] == ["M02"]
    assert (batch / "M02/attempt_001/metrics.json").exists()
    assert (batch / "M02/attempt_002/metrics.json").exists()
    manifest = json.loads((batch / "manifest.json").read_text())
    assert len(manifest["results"]) == 2
    assert manifest["all_attempts_cost"]["calls"] == 6
    assert "M02.html" in (batch / "index.html").read_text()


def test_unknown_rules_rejected_before_submission(tmp_path):
    with pytest.raises(ValueError):
        operator.select_rules(["M16"])
    assert operator.select_rules(None) == [f"M{i:02d}" for i in range(1, 16)]


def test_cancellation_stops_owned_child_process_group(tmp_path):
    import subprocess
    import sys

    control = operator.WorkerControl()
    spawned = threading.Event()
    operator._worker_local.control = control
    # A real local child, never an audit or model call.
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    with control.lock:
        control.children.add(child)
    spawned.set()
    assert spawned.is_set()
    control.cancel()
    assert child.wait(timeout=5) < 0
    assert control.stopped.is_set()
    control.children.clear()


def test_native_complete_flag_alone_cannot_publish_or_skip_a_failed_report(tmp_path):
    a = tmp_path / "attempt_001"
    a.mkdir()
    (a / "report.html").write_text("<!doctype html><html><body>真实输出</body></html>")
    record = {"status": "completed", "report_valid": True, "native_finish": False, "attempt_directory": str(a)}
    assert not operator.valid_delivery(record)
    record["native_finish"] = True
    record["report_sha256"] = "bad-hash"
    assert not operator.valid_delivery(record)


def test_external_operator_workspace_is_trusted_only_through_host_environment(tmp_path, monkeypatch):
    from app.experiments.collusion_audit import calculation_process

    workspace = tmp_path / "new-persistent-workspace"
    (workspace / "project_complete").mkdir(parents=True)
    (workspace / "project_complete/manifest.json").write_text('{"schema_version":"1.0"}')
    monkeypatch.delenv("COLLUSION_OPERATOR_WORKSPACE", raising=False)
    assert workspace.resolve() not in calculation_process.calculation_write_roots()
    monkeypatch.setenv("COLLUSION_OPERATOR_WORKSPACE", str(workspace))
    assert workspace.resolve() in calculation_process.calculation_write_roots()
    monkeypatch.setenv("COLLUSION_OPERATOR_WORKSPACE", str(tmp_path / "not-prepared"))
    with pytest.raises(ValueError):
        calculation_process.calculation_write_roots()


def test_calculation_json_cannot_add_writable_roots(monkeypatch):
    from app.experiments.collusion_audit import calculation_process

    monkeypatch.delenv("COLLUSION_OPERATOR_WORKSPACE", raising=False)
    bad = {"outputs": "/outside-this-checkout/outputs", "parse_cache": "/outside-this-checkout/cache", "cache_root": "/outside-this-checkout/shared", "allowed_roots": ["/outside-this-checkout"]}
    with pytest.raises(ValueError):
        calculation_process.validate_write_paths(bad)
