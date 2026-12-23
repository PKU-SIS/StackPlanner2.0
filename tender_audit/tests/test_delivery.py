import json
from types import SimpleNamespace
import pytest
from langchain_core.messages import HumanMessage, AIMessage
from deerflow.sp.subagents import SPSubagentTask
from deerflow.sp.subagents.dr2_adapter import normalize_dr2_subagent_result
from tender_audit.delivery import diagnose
from tender_audit.profile import RequestMiddleware
from test_profile import profile, Request


def fixture(tmp_path):
    p = profile(tmp_path)
    p.ledger.add(
        [
            {
                "id": "abc",
                "content": "采购编号 SAMPLE-0000001。详见附件：合同.docx。型号17-10700",
            }
        ],
        query="合同",
    )
    for i in range(2):
        g = p.control.begin_generation("a")
        p.control.reserve(g, "合同")
        p.control.complete(g, {"raw_hits": 1, "new_sources": 1 - i})
    return p


def handoff(
    p,
    body="来源abc，合同另附，无法确认付款期限。",
    gap="合同.docx 未提供，无法核实付款期限，需要人工复核",
    role="researcher",
    stop=None,
):
    task = SPSubagentTask(
        action_id="a", subagent_type=role, task="查合同", description="test"
    )
    p.prepare_task(task)
    raw = json.dumps(
        dict(
            summary="核对完毕",
            artifact_type="research_observation"
            if role == "researcher"
            else "report_revision",
            artifact_content=body,
            artifact_metadata=dict(
                completion_status="partial" if gap else "complete",
                evidence_gaps=[gap] if gap else [],
            ),
        )
    )
    result = normalize_dr2_subagent_result(
        SimpleNamespace(status="completed", stop_reason=stop, result=raw), task=task
    )
    p.prepare_result(task, result)
    return result


def test_unavailable_material_is_review_not_execution_failure(tmp_path):
    p = fixture(tmp_path)
    x = handoff(p)
    assert x.completion_status == "complete" and not x.retryable
    assert not x.artifact_metadata["evidence_gaps"]
    assert "合同.docx" in str(x.artifact_metadata["audit_unresolved_items"])
    report = dict(
        case_id=4,
        score=0.4,
        conclusion="缺少合同.docx，需人工复核",
        reference="合同另附，付款期限无法确认",
        evidence=[dict(chunk_id="abc", position="", quote="详见附件")],
        needs_review=True,
        **{"pass": False},
    )
    y = handoff(p, report, role="reporter")
    assert y.completion_status == "complete"
    report["needs_review"] = False
    assert handoff(p, report, role="reporter", gap="").completion_status == "partial"


@pytest.mark.parametrize(
    "gap",
    [
        "检索工具失败，无法核实合同.docx",
        "还有明确的补查方向，请继续检索合同.docx",
        "需要重新生成完整格式",
        "未执行必要查询",
        "缺少证据",
    ],
)
def test_actionable_or_technical_gap_stays_partial(tmp_path, gap):
    assert handoff(fixture(tmp_path), gap=gap).completion_status == "partial"


def test_do_not_promote_stop_or_unanchored_gap(tmp_path):
    p = fixture(tmp_path)
    assert handoff(p, stop="token_capped").completion_status != "complete"
    assert handoff(p, body="无证据").completion_status != "complete"
    assert handoff(profile(tmp_path)).completion_status != "complete"


def test_malformed_handoff_only_grants_read_only_recovery(tmp_path):
    p = fixture(tmp_path)
    task = SPSubagentTask(
        action_id="bad", subagent_type="researcher", task="查", description="test"
    )
    bad = '{"summary":"原文"例"","artifact_content":"有错误"}'
    x = normalize_dr2_subagent_result(
        SimpleNamespace(status="completed", result=bad), task=task
    )
    p.prepare_result(task, x)
    assert x.completion_status == "partial"
    p.prepare_task(task)
    assert task.allowed_tools == ["read_evidence"]


def test_text_protocol_removed_only_for_tender(tmp_path):
    p = fixture(tmp_path)
    original = HumanMessage(
        content="<sp-text-delivery-protocol>inline", name="sp_text_delivery_protocol"
    )
    req = Request([original])
    x = RequestMiddleware(p, "central", "a").project(req)
    assert "inline" not in x.messages[0].content
    assert "inline" in original.content


def test_terminal_error_labels():
    for role, why, expected in [
        (
            "researcher",
            "Incomplete subagent output contract",
            "RESEARCH_CONTRACT_INVALID",
        ),
        ("researcher", "缺公告", "RESEARCH_RECOVERY_EXHAUSTED"),
        (
            "reporter",
            "Report omitted required literal tokens",
            "REPORT_PROVENANCE_FAILED",
        ),
    ]:
        assert (
            diagnose(
                {
                    "sp_recovery_exhausted": {
                        "target_agent": role,
                        "evidence_gaps": [why],
                    }
                },
                False,
                None,
                False,
            )
            == expected
        )
    assert diagnose({}, False, "timeout", False) == "RULE_TIMEOUT"
    assert diagnose({}, True, None, False) == "REPORT_SCHEMA_INVALID"
    assert diagnose({}, True, None, True) is None


def test_only_retry_missing_control_not_malformed_calls(tmp_path):
    p = fixture(tmp_path)
    mid = RequestMiddleware(p, "central", "central")
    from deerflow.sp.agent_tools import build_sp_control_tools

    req = Request(
        [HumanMessage(name="sp_report_finalization_required", content="sp_finish")],
        tools=[t for t in build_sp_control_tools() if t.name == "sp_finish"],
    )
    calls = []

    def fake(req):
        calls.append(req)
        return SimpleNamespace(result=[AIMessage(content="结束")])

    mid.wrap_model_call(req, fake)
    assert len(calls) == 2 and "sp_finish" in calls[-1].messages[-1].content


def test_snapshot_only_ranks_bound_dataset(tmp_path):
    from tender_audit.snapshot import Snapshot

    f = tmp_path / "s.json"
    obj = {
        "dataset_id": "s",
        "documents": [
            {
                "chunks": [
                    {"dataset_id": "s", "content": "投标须知", "id": "a"},
                    {"dataset_id": "s", "content": "付款期限 30日", "id": "b"},
                ]
            }
        ],
    }
    f.write_text(json.dumps(obj))
    assert Snapshot(f, "s").search("付款期限")[0]["id"] == "b"
    with pytest.raises(ValueError):
        Snapshot(f, "z")
    obj["documents"][0]["chunks"][1]["dataset_id"] = "z"
    f.write_text(json.dumps(obj))
    with pytest.raises(ValueError):
        Snapshot(f, "s")


def test_parent_records_killed_worker(tmp_path):
    from tender_audit.run import interrupted
    from tender_audit.worker import save

    f = tmp_path / "case"
    save(f / "live-stage.json", {"stage": "reporter"})
    row = interrupted(f, 4, "RULE_TIMEOUT", 900)
    assert row["failure_code"] == "RULE_TIMEOUT"
    assert not (f / "result.json").exists()
    assert json.loads((f / "metrics.json").read_text())["failure_stage"] == "reporter"


def test_explicit_business_limit_requires_grounded_review(tmp_path):
    p = fixture(tmp_path)
    task = SPSubagentTask(
        action_id="a", subagent_type="researcher", task="查", description="test"
    )
    raw = json.dumps(
        dict(
            summary="材料核查完成",
            artifact_type="research_observation",
            artifact_content="来源abc，合同正文另附。",
            artifact_metadata=dict(
                completion_status="complete",
                evidence_gaps=[],
                audit_unresolved_items=[
                    "来源abc指向合同.docx，附件未提供，无法确认付款期限"
                ],
            ),
        )
    )
    result = normalize_dr2_subagent_result(
        SimpleNamespace(status="completed", result=raw), task=task
    )
    p.prepare_result(task, result)
    assert p.unresolved and result.completion_status == "complete"


def test_local_extra_body_includes_template_for_executor(tmp_path, monkeypatch):
    from tender_audit.worker import initialize
    from deerflow.config import paths

    monkeypatch.setenv("TENDER_LOCAL_QWEN", "1")
    monkeypatch.setenv("DCC_MODEL_NAME", "test")
    monkeypatch.setenv("DCC_MODEL_BASE_URL", "http://localhost:8089/v1")
    monkeypatch.setenv("VLLM_API_KEY", "test")
    monkeypatch.setenv("RAGFLOW_API_KEY", "test")
    monkeypatch.setenv("RAGFLOW_API_URL", "http://localhost:8088")
    monkeypatch.setattr(paths, "_paths", None)
    from deerflow.config import app_config

    monkeypatch.setattr(app_config, "_app_config", None, raising=False)
    app, *_ = initialize(tmp_path, profile(tmp_path).case)
    body = app.models[0].model_dump().get("extra_body") or {}
    assert body.get("chat_template_kwargs") == {"enable_thinking": False}


def test_snapshot_not_recorded_as_external_rag(tmp_path):
    p = profile(tmp_path)
    p.trace.record_tool(
        {
            "tool": "local_search_tool",
            "url": "https://snapshot.invalid/api/v1/retrieval",
            "duration_ms": 1,
            "status": "completed",
        }
    )
    counts = p.trace.metrics(1)["tools"]
    assert counts["ragflow_calls"] == 0 and counts["snapshot_calls"] == 1


@pytest.mark.parametrize("failed", [True, False])
def test_wholly_redundant_rounds_end_current_handoff_only(tmp_path, failed):
    p = fixture(tmp_path)
    ctl = p.control
    g = ctl.begin_generation("a")
    assert not ctl.reserve(g, "独立维度")
    ctl.complete(g, {"raw_hits": 15, "new_sources": 8})
    for n in range(2):
        g = ctl.begin_generation("a")
        assert ctl.reserve(g, "合同")["status"] == "gap_followup_used"
        if failed:
            ctl.record_search("恢复", False)
        assert ctl.guidance()["close_after_followup"] == (not failed and n == 1)
    ctl.record_search("恢复", True)
    later = ctl.begin_generation("b")
    assert not ctl.guidance()["close_after_followup"]
    assert not ctl.reserve(later, "独立维度")


def test_cached_only_rounds_do_not_spin(tmp_path):
    ctl = fixture(tmp_path).control
    for _ in range(2):
        g = ctl.begin_generation("a")
        ctl.record_reuse(g)
    assert ctl.guidance()["close_after_followup"]
