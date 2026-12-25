import asyncio
import hashlib
from types import SimpleNamespace

from langchain.agents.middleware import ModelRequest
from langgraph.errors import GraphRecursionError

from app.experiments.collusion_audit import runner
from app.experiments.collusion_audit.control_retry import AuditControlMiddleware
from app.experiments.collusion_audit.focus_delivery import navigation


def test_shared_context_is_inline_and_scoped():
    def nav(bidders, quotes, ref=None, limit=38000):
        evidence = [dict(evidence_id=str(i), document_id=f"d{i}", page=i + 1, quote=q, bidder=b) for i, (b, q) in enumerate(zip(bidders, quotes))]
        ex = dict(focus=["安仝"], evidence_refs=[e["evidence_id"] for e in evidence], reference=ref)
        row = dict(family="语句", priority=67, examples=[ex, ex])
        return navigation([row], evidence, "/test", "M07", limit=limit).get("shared_anomalies", [])

    q = "建设期间对施工安仝进行检查，并核实各项安全要求。"
    items = nav("甲乙甲", [q] * 3)
    assert len(items) == 1 and "施工安仝" in items[0] and "d0:1" in items[0] and "d1:2" in items[0]
    assert "d2:3" not in items[0]
    assert not nav("甲甲", [q, q])
    assert not nav("甲乙", [q, "是否安仝到达当地"])
    assert not nav("甲乙", [q, q], dict(quote=q, same_clause_verified=True))
    assert not nav("甲乙", [q, q], limit=10)


def test_repeat_plans_mask_only_idle_choices():
    mid = AuditControlMiddleware(SimpleNamespace(event=lambda *a, **k: None))
    ledger = {}

    def apply(action, tools):
        i = len(ledger) + 1
        ledger[str(i)] = dict(action_type=action, loop_iteration=i, run_id="current", error=None)
        request = ModelRequest(model=None, messages=[], tools=[{"name": n} for n in tools], state={"sp_idempotency_ledger": ledger, "sp_loop_run_id": "current"})
        seen = []

        async def send(req):
            seen.extend(t["name"] for t in req.tools)
            return SimpleNamespace(result=[])

        asyncio.run(mid.awrap_model_call(request, send))
        return seen

    tools = ["sp_replan", "sp_think", "sp_summarize", "sp_delegate", "sp_finish", "sp_ask_human"]
    assert apply("REPLAN", tools) == tools
    assert "sp_replan" not in apply("REPLAN", tools)
    assert apply("THINK", tools) == tools[3:]
    assert apply("SUMMARIZE", ["sp_think", "sp_replan"]) == ["sp_think", "sp_replan"]
    assert apply("DELEGATE", tools) == tools
    assert apply("THINK", tools) == tools


def test_verified_finish_only_on_terminal_graph_exhaustion():
    report = "<!doctype html><html><head><title>复核</title></head><body>审核完成</body></html>"
    path = "/outputs/current.html"
    digest = hashlib.sha256(report.encode()).hexdigest()
    meta = dict(completion_status="complete", target_agent="reporter", created_paths=[path], reader_report_checks=dict(passed=True, sha256_by_path={path: digest}))
    ref = dict(run_id="this", artifact_id="current", virtual_path=path, is_current=True, metadata=meta)
    state = dict(sp_current_stage="finished", sp_current_artifact_refs={"x": ref}, sp_last_final_artifact_ref="current", sp_last_handler_result=dict(action_type="FINISH", error=None, run_id="this"))

    def eligible(exc=GraphRecursionError(), body=report):
        return runner.recoverable_finish(exc, state, "this", body)

    assert eligible()
    assert not eligible(TimeoutError())
    assert not eligible(body=report + " ")
    assert not eligible(body="")
    for k, v in [("run_id", "other"), ("is_current", False)]:
        old = ref[k]
        ref[k] = v
        assert not eligible()
        ref[k] = old
    meta["reader_report_checks"]["passed"] = False
    assert not eligible()
    meta["reader_report_checks"]["passed"] = True
    state["sp_last_handler_result"]["action_type"] = "REVISE"
    assert not eligible()


def test_duplicate_words_are_observations_not_more_tasks():
    phrase = "在现场交接时，双方检查检查施工现场的防护情况。"
    repeated = dict(family="重字", priority=85, examples=[dict(focus=["检查检查"], evidence_refs=["x", "y"])])
    docs = [dict(document_id=k, bidder=k, evidence_id=k, quote=phrase, physical_pages=[17], source_channel="original_text") for k in "xy"]
    packet = navigation([repeated], docs, "/test", "M01")
    assert len(packet["shared_anomalies"]) == 1
    assert packet["priority_total"] == packet["priority_shown"]
    assert packet["first_review_locations"]["重字"] == ["0.0"]
    cost = sum(len(line) + 4 for group in packet["review_focus"].values() for line in group)
    small = navigation([repeated], docs, "/test", "M01", limit=cost)
    assert small["priority_shown"] == packet["priority_shown"]
    assert "shared_anomalies" not in small
    docs[0]["material_hint"] = "contract_attachment_identity"
    assert "shared_anomalies" not in navigation([repeated], docs, "/test", "M01")


def test_no_progress_guard_does_not_use_past_run():
    mid = AuditControlMiddleware(None)
    ledger = {str(i): dict(action_type="REPLAN", run_id="old", loop_iteration=i) for i in range(5)}
    req = SimpleNamespace(state={"sp_idempotency_ledger": ledger, "sp_loop_run_id": "new"})
    names = ["sp_delegate", "sp_replan"]
    assert mid._limit_idle_controls(req, names) == (req, names)


def test_named_endpoints_without_additional_reads():
    text = "建设期间对施工安仝进行检查，并核实各项安全要求。"
    docs = [dict(document_id=f"d{n}", bidder=name, evidence_id=name, quote=text, physical_pages=[5 + n], source_channel="original_text") for n, name in enumerate(["第一企业", "第二企业"])]
    row = dict(family="语句", priority=67, examples=[dict(focus=["安仝"], evidence_refs=[e["evidence_id"] for e in docs])])
    panel = navigation([row], docs, "/test", "M01")["shared_anomalies"][0]
    assert "第一企业" in panel and "第二企业" in panel and text in panel and "d0:5" in panel and "d1:6" in panel


def test_scoped_compute_does_not_create_a_read_checklist():
    from app.experiments.collusion_audit.priority_review import view

    cols = {"findings": [{"family": "test", "evidence_refs": ["test"]}], "evidence": [], "priority_passages": [{"sources": []}], "secondary_text": []}
    nav = navigation([], [], "/test", "M01", collections=cols)
    assert nav["record_fields"]["findings"] == ["family", "evidence_refs"]
    assert "evidence" not in nav["record_fields"]
    index = dict(rule_id="M01", priority_review=[{"id": "P1"}], result_navigation=nav)
    assert "仅计算" in view(index)["核查提示"]
    assert "逐项" in view(index)["核查提示"]
    assert "仅计算" not in view(dict(index, result_navigation={}))["核查提示"]


def test_focused_disk_index_first_window():
    import json

    from app.experiments.collusion_audit.focus_delivery import disk_index

    nav = {"shared_anomalies": ["共同错词"], "first_review_locations": {"语句": ["0.1"]}, "review_focus": {"语句": ["长原文" * 9000]}}
    index = {"audit_run_id": "current", "rule_id": "M07", "metrics": {"bulk": "x" * 20000}, "result_navigation": nav}
    projected = disk_index(index)
    window = json.dumps(projected, ensure_ascii=False, indent=2)[:8000]
    assert "共同错词" in window and "0.1" in window and "current" in window
    assert projected == index and list(index)[2] == "metrics"


def test_explicit_one_read_only_if_requested_fields_are_visible():
    import json

    from langchain_core.messages import ToolMessage

    from app.experiments.collusion_audit.fact_context import finish_index_read
    from app.experiments.collusion_audit.focus_delivery import disk_index

    nav = {"index": "/a/facts-index.json", "shared_anomalies": ["共错"], "first_review_locations": {"语句": ["3.5"]}, "review_focus": {"other": "long"}}
    index = {"result_navigation": nav, "audit_run_id": "fresh"}
    task = "仅用一次 read_file 读取 facts-index.json 的 shared_anomalies 与 first_review_locations 部分"
    prefix = json.dumps(disk_index(index), indent=2, ensure_ascii=False).split('"review_focus"')[0]

    def check(body=prefix, brief=task, run="fresh", names=("read_file",)):
        packet = dict(file_path=nav["index"], source="verified_current_calculation_source", audit_run_id=run, text=body, offset=0)
        call = ToolMessage(content=json.dumps(packet), tool_call_id="t", name="read_file")
        req = ModelRequest(model=None, messages=[call], tools=[{"name": n} for n in names])
        return finish_index_read(req, brief, [index], None)

    assert not check().tools
    assert check(brief=task.replace("仅用一次", "可多次")).tools
    assert check(run="old").tools
    assert check(names=("read_file", "view_image")).tools
    assert check(body=prefix[:50]).tools
    assert check(body=prefix.replace("共错", "无关")).tools
