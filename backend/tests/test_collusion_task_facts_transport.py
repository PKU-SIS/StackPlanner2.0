"""Large task frames must not carry a second copy of canonical code facts."""

import copy

from test_collusion_audit import scoped_profile as scoped_profile

from app.experiments.collusion_audit.task_facts_transport import calculation_identity_transport


def test_known_index_defers_only_duplicate_source_bodies():
    row = {
        "audit_run_id": "run",
        "status": "partial",
        "code_facts": {"text": "完整双端原文" * 1000},
        "m01_navigation": {"candidate_previews": [{"text_a": "甲", "text_b": "乙"}]},
        "result_navigation": {"full_collection_path": "/full"},
        "collections": {"evidence": 30},
        "fact_index_path": "/facts-index.json",
        "complete_result_path": "/result.json",
    }
    original = copy.deepcopy(row)
    got = calculation_identity_transport(row, {"run": {"audit_run_id": "run"}})
    assert "code_facts" not in got and "m01_navigation" not in got
    assert got["collections"] == row["collections"]
    assert got["complete_result_path"] == "/result.json"
    assert got["fact_index_path"] == "/facts-index.json"
    assert got["status"] == "partial"
    assert got["fact_body_transport"]["canonical_message"] == "current_code_facts"
    assert got["fact_body_transport"]["source_bodies_not_removed_from_canonical_message"]
    assert row == original


def test_missing_or_mismatched_index_never_removes_only_available_evidence():
    row = {"audit_run_id": "run", "code_facts": {"text": "unique source"}}
    assert calculation_identity_transport(row, {}) == row
    assert calculation_identity_transport(row, {"run": {"audit_run_id": "other"}}) == row


def test_local_profile_has_one_canonical_fact_body(scoped_profile):
    from types import SimpleNamespace

    from langchain_core.messages import HumanMessage

    from app.experiments.collusion_audit.fact_context import CurrentCodeFactsMiddleware
    from deerflow.sp.subagents import SPSubagentTask

    p = scoped_profile
    p.quality_controls = True
    p.local_context_compat = True
    index = {"audit_run_id": "run", "rule_id": "M01", "metrics": {}, "findings": [], "general_quality_review": {"unique_original_quote": "双方完整原句"}}
    p.adapters.fact_indexes["run"] = index
    p.adapters.runs.append({"run_id": "run", "status": "partial", "code_facts": index, "complete_result_path": "/result.json", "fact_index_path": "/facts-index.json"})
    task = SPSubagentTask("a", "researcher", "复核", "research")
    p.prepare_task(task)
    assert "code_facts" not in task.context_refs["audit_calculation_runs"][0]
    assert p.adapters.fact_indexes["run"] == index

    class Request(SimpleNamespace):
        def override(self, **kw):
            return Request(**{**self.__dict__, **kw})

    request = Request(messages=[HumanMessage(content="current task")])
    projected = CurrentCodeFactsMiddleware(p.adapters).project(request)
    assert "双方完整原句" in projected.messages[-1].content
    assert "完整原始结果仍保留" in projected.messages[-1].content
