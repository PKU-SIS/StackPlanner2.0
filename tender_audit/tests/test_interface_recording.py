"""Verify tender_audit worker records black-box interface_calls.jsonl and subagent_outcomes.jsonl."""

from __future__ import annotations

import json

import pytest
from deerflow.models import create_chat_model
from deerflow.models.interface_recorder import wrap_recorded_model_class

from tender_audit.cases import AuditCase
from tender_audit.tests.test_native_flow import ScriptedModel


@pytest.mark.asyncio
async def test_tender_worker_records_interface_calls_and_subagent_outcomes(tmp_path, monkeypatch):
    import deerflow.agents.lead_agent.agent as lead
    import deerflow.subagents.executor as executor_module
    from deerflow import models
    from deerflow.config import paths
    from deerflow.skills.storage import reset_skill_storage
    from langchain_core.messages import AIMessage

    import tender_audit.worker as worker_mod

    case = AuditCase(
        7,
        "合成标书",
        "offline-dataset",
        ("收费一致性",),
        "只比较收费条款前后是否一致，不增标准。",
        "收费",
    )
    snapshot_path = tmp_path / "snapshot.json"
    snapshot_path.write_text(
        json.dumps(
            {
                "dataset_id": case.dataset_id,
                "documents": [
                    {
                        "document_name": "tender.docx",
                        "chunks": [
                            {
                                "dataset_id": case.dataset_id,
                                "id": "c1",
                                "document_name": "tender.docx",
                                "content": "前附表：不收取费用。",
                            },
                            {
                                "dataset_id": case.dataset_id,
                                "id": "c2",
                                "document_name": "tender.docx",
                                "content": "合同条款：收取5%费用。",
                            },
                        ],
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    monkeypatch.setenv("TENDER_SNAPSHOT_FILE", str(snapshot_path))
    monkeypatch.setenv("TENDER_LOCAL_QWEN", "1")
    monkeypatch.setenv("VLLM_API_KEY", "offline-key")
    monkeypatch.setenv("DCC_MODEL_NAME", "Qwen3.5-4B")
    monkeypatch.setenv("DCC_MODEL_BASE_URL", "http://fixture.invalid/v1")
    monkeypatch.setenv("SP_RECORD_INTERFACE_CALLS", "1")
    monkeypatch.setattr(paths, "_paths", None)
    reset_skill_storage()

    # Check that create_chat_model in worker.initialize passes max_tokens/max_retries checks while wrapped.
    real_create = create_chat_model

    def scripted_response(messages, tool_names):
        text = "\n".join(str(getattr(m, "content", "")) for m in messages)
        if "sp_delegate" in tool_names:
            if "audit-case-07.json" in text and "sp_finish" in tool_names:
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "fin_1",
                            "name": "sp_finish",
                            "args": {
                                "final_artifact_ref": "/mnt/user-data/outputs/audit-case-07.json",
                                "required_artifact_type": "report",
                                "summary": "Completed tender audit.",
                                "reason": "Deliver validated report.",
                            },
                        }
                    ],
                )
            if "research_complete_marker" in text:
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "del_rep_1",
                            "name": "sp_delegate",
                            "args": {
                                "target_agent": "reporter",
                                "stage": "reporting",
                                "task": "Write /mnt/user-data/outputs/audit-case-07.json based on evidence.",
                                "reason": "Produce final JSON report.",
                                "expected_output": "Valid tender audit JSON file.",
                                "metadata": {"skill_names": ["tender-audit"]},
                            },
                        }
                    ],
                )
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "del_res_1",
                        "name": "sp_delegate",
                        "args": {
                            "target_agent": "researcher",
                            "stage": "research",
                            "task": "Retrieve fee clauses from tender.",
                            "reason": "Collect original clauses.",
                            "expected_output": "Evidence summary.",
                            "metadata": {"skill_names": ["tender-audit"]},
                        },
                    }
                ],
            )
        if "local_search_tool" in tool_names:
            if not any(getattr(m, "type", None) == "tool" for m in messages):
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "srch_1",
                            "name": "local_search_tool",
                            "args": {"query": "收费"},
                        }
                    ],
                )
            return AIMessage(
                content=json.dumps(
                    {
                        "summary": "research_complete_marker: found c1 and c2.",
                        "artifact_content": "Evidence c1 vs c2.",
                        "artifact_type": "research",
                        "artifact_metadata": {"completion_status": "complete", "evidence_gaps": []},
                    },
                    ensure_ascii=False,
                )
            )
        if "write_file" in tool_names:
            if not any(getattr(m, "type", None) == "tool" for m in messages):
                report_obj = {
                    "conclusion": "不合规",
                    "risk_level": "高",
                    "summary": "前附表不收取费用，合同约定收取5%费用，前后不一致。",
                    "findings": [
                        {
                            "rule_name": "收费一致性",
                            "status": "不合规",
                            "detail": "前附表与合同收费条款矛盾。",
                            "evidence": [
                                {"chunk_id": "c1", "quote": "前附表：不收取费用。"},
                                {"chunk_id": "c2", "quote": "合同条款：收取5%费用。"},
                            ],
                        }
                    ],
                }
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "wf_1",
                            "name": "write_file",
                            "args": {
                                "path": "/mnt/user-data/outputs/audit-case-07.json",
                                "content": json.dumps(report_obj, ensure_ascii=False),
                            },
                        }
                    ],
                )
            return AIMessage(
                content=json.dumps(
                    {
                        "summary": "Saved audit-case-07.json",
                        "artifact_content": None,
                        "artifact_type": "report",
                        "artifact_metadata": {
                            "completion_status": "complete",
                            "evidence_gaps": [],
                            "created_paths": ["/mnt/user-data/outputs/audit-case-07.json"],
                        },
                    },
                    ensure_ascii=False,
                )
            )
        return AIMessage(content="Done.")

    RecordedScripted = wrap_recorded_model_class(ScriptedModel)

    def factory(*args, **kwargs):
        # First probe in initialize() checks real model settings (max_tokens=8192, max_retries=0).
        if kwargs.get("thinking_enabled") is True and "attach_tracing" in kwargs and len(args) == 1:
            return real_create(*args, **kwargs)
        return RecordedScripted(script=scripted_response)

    monkeypatch.setattr(models, "create_chat_model", factory)
    monkeypatch.setattr(executor_module, "create_chat_model", factory)
    monkeypatch.setattr(lead, "create_chat_model", factory)

    case_dir = tmp_path / "case_07"
    case_dir.mkdir(parents=True, exist_ok=True)
    # Run the worker loop; we only need to verify lossless recording of Central + Subagent calls and outcomes.
    await worker_mod.run(case_dir, case)

    ic_path = case_dir / "interface_calls.jsonl"
    so_path = case_dir / "subagent_outcomes.jsonl"
    assert ic_path.is_file(), "interface_calls.jsonl must be written into the case directory"
    assert so_path.is_file(), "subagent_outcomes.jsonl must be written into the case directory"

    ic_rows = [json.loads(line) for line in ic_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    so_rows = [json.loads(line) for line in so_path.read_text(encoding="utf-8").splitlines() if line.strip()]

    roles = {row["role"] for row in ic_rows}
    assert "central" in roles
    assert "sp-researcher" in roles
    assert all(row["task_id"] == "case_07" and row["benchmark"] == "tender_audit" for row in ic_rows)

    # Confirm ToolMessage tool_call_id & name are faithfully preserved on the wire request.
    res_tool_turn = [
        row
        for row in ic_rows
        if row["role"] == "sp-researcher"
        and any(m.get("role") == "tool" for m in row["request"]["messages"])
    ]
    assert res_tool_turn, "Expected recorded subagent turn containing ToolMessage"
    tool_msg = next(m for m in res_tool_turn[0]["request"]["messages"] if m.get("role") == "tool")
    assert tool_msg.get("tool_call_id") == "srch_1"
    assert tool_msg.get("name") == "local_search_tool"
    assert res_tool_turn[0]["action_id"], "Subagent calls must carry delegated action_id"
    assert res_tool_turn[0]["session_id"].endswith(res_tool_turn[0]["action_id"])

    assert any(o["role"] == "sp-researcher" and o["task_id"] == "case_07" for o in so_rows)
