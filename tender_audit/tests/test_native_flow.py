"""Real native graph/executor/acceptance, scripted model + MockTransport only."""

import asyncio
import json
import re
from pathlib import Path

import httpx
import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult


class ScriptedModel(BaseChatModel):
    """No SDK/provider client. All responses are authored synthetic fixtures."""

    script: object

    @property
    def _llm_type(self):
        return "offline-scripted-audit"

    def bind_tools(self, tools, **kwargs):
        object.__setattr__(self, "_tools", [t.name for t in tools])
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        result = self.script(messages, getattr(self, "_tools", []))
        result.usage_metadata = {
            "input_tokens": 10,
            "output_tokens": 5,
            "total_tokens": 15,
        }
        return ChatResult(generations=[ChatGeneration(message=result)])


@pytest.mark.asyncio
@pytest.mark.parametrize("structured_research", [False, True, "array"])
@pytest.mark.parametrize(
    ("entrypoint", "research_rounds"),
    [(e, n) for e in ("graph", "worker") for n in (1, 3, 0)] + [("review", 3)],
)
async def test_native_research_report_accept_finish_with_full_sources(
    tmp_path, monkeypatch, structured_research, entrypoint, research_rounds
):
    import deerflow.config.paths as paths
    import deerflow.models as models
    import deerflow.subagents.executor as executor_module
    from deerflow.config.app_config import AppConfig, set_app_config
    from deerflow.sandbox.sandbox_provider import set_sandbox_provider
    from deerflow.skills.storage import reset_skill_storage
    from deerflow.sp.runtime import make_sp_agent
    from tender_audit.cases import AuditCase, validate_result
    from tender_audit.observability import AuditTrace
    from tender_audit.sandbox import CaseSandboxProvider
    from tender_audit.worker import selected_report
    from tender_audit.control import ResearchControl
    from tender_audit.evidence import EvidenceLedger
    from tender_audit.profile import AuditProfile
    from tender_audit.tools import RagTool, configure

    root = Path(__file__).resolve().parents[2]
    monkeypatch.setenv("DEEPSEEK_API_KEY", "offline-fixture")
    monkeypatch.setenv("DEER_FLOW_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(paths, "_paths", None)
    reset_skill_storage()
    app = AppConfig.from_file(root / "tender_audit/config.example.yaml")
    trace = AuditTrace(tmp_path / "trace")
    app.models[0].api_key = "offline-fixture"
    app.models[0].callbacks = [trace]
    set_app_config(app)
    set_sandbox_provider(CaseSandboxProvider())
    case = AuditCase(
        4,
        "合成标书",
        "offline-dataset",
        ("收费一致性",),
        "只比较收费条款前后是否一致，不增标准。",
        "收费",
    )
    thread, run_id = "fixture-thread", "fixture-run"
    outputs = paths.get_paths().sandbox_outputs_dir(thread, user_id="default")
    outputs.mkdir(parents=True, exist_ok=True)
    ledger = EvidenceLedger(case.dataset_id, outputs)
    control = ResearchControl()
    bodies = [
        "合成原文A：前附表不收取费用。\n保留换行与完整细节。",
        "合成原文B：合同约定收取5%费用。\n完整尾句。",
    ]

    historical_fault = ""
    if research_rounds == 0:
        historical_fault = "上轮 DSML 伪调用，基于已召回材料重新交接"
        ledger.add(
            [{"id": str(i), "content": body} for i, body in enumerate(bodies)],
            query="synthetic",
        )
        control.calls = 16

    def rag_response(request):
        assert json.loads(request.content)["dataset_ids"] == [case.dataset_id]
        return httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "chunks": [
                        {
                            "id": str(i),
                            "content_with_weight": body,
                            "document_id": "synthetic",
                        }
                        for i, body in enumerate(bodies)
                    ]
                },
            },
        )

    rag = RagTool(
        "https://rag.invalid",
        "offline-key",
        case.dataset_id,
        trace,
        outputs,
        control=control,
        ledger=ledger,
        transport=httpx.MockTransport(rag_response),
    )
    configure(trace, rag)
    profile = AuditProfile(case, ledger, control, trace)
    seen = {"central": 0, "researcher": 0, "reporter": 0}
    report = {
        "case_id": case.case_id,
        "pass": False,
        "needs_review": False,
        "score": 0.9,
        "conclusion": "收费不一致",
        "reference": "合成条款不收取与5%冲突",
        "evidence": [
            {"chunk_id": "0", "quote": bodies[0], "position": ""},
            {"chunk_id": "1", "quote": bodies[1], "position": ""},
        ],
    }

    review = entrypoint == "review" and research_rounds == 3
    if review:
        report.update(
            needs_review=True,
            reference="收费不一致。合同附件未提供，另需复核付款期限。",
        )

    def respond(messages, tool_names):
        text = "\n".join(str(m.content) for m in messages)
        role = (
            "researcher"
            if "你是招标文件审核 Researcher" in text
            else "reporter"
            if "你是招标文件审核 Reporter" in text
            else "central"
        )
        seen[role] += 1
        if role in {"researcher", "reporter"}:
            assert "同一事项一处明确限定、另一处未定" in text
            assert "原规则明定通过的情形依原规则" in text
            assert "同一数值的等价写法" in text
        if role == "reporter":
            assert "conclusion 逐项点明" in text

        if role == "researcher":
            from tender_audit.prompts import RESEARCH_HANDOFF

            delegation = json.loads(
                re.search(r"<sp-subagent-task>(.*?)</sp-subagent-task>", text, re.S)[1]
            )
            assert delegation["expected_output"] == RESEARCH_HANDOFF
            protocol = delegation["protocol"]
            assert (
                protocol.get("acceptance_criteria") == [RESEARCH_HANDOFF]
                or protocol.get("acceptance_criteria_ref") == "expected_output"
            )
            if research_rounds == 0:
                assert (
                    "local_search_tool" not in tool_names
                    and "tender_recovered_evidence" in text
                )
                assert all(b in text for b in bodies)
                assert "DSML" in text

            if seen[role] <= research_rounds:
                assert tool_names == ["local_search_tool"]
                assert "只比较收费条款" in text
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": f"query-{seen[role]}-{i}",
                            "name": "local_search_tool",
                            "args": {
                                "query": q + str(seen[role]),
                                "gap": "合同"
                                if review and seen[role] <= 2 and i == 0
                                else f"维度{seen[role]}-{i}",
                            },
                        }
                        for i, q in enumerate(("前附表收费", "合同收费"))
                    ],
                )
            assert all(
                body.replace("\n", "\\n") in text or body in text for body in bodies
            )
            content = (
                {"analysis": "不收取与5%矛盾", "sources": ["0", "1"]}
                if structured_research
                else "完整比较：来源0不收取，来源1收取5%，同一收费事项不一致。"
            )
            if structured_research == "array":
                content = [
                    "适用范围及事实见来源0",
                    "来源0不收取，来源1收取5%，同一收费事项不一致。",
                ]
            return AIMessage(
                content=json.dumps(
                    {
                        "summary": "已比较收费条款：不收取与5%不一致，核心证据齐全。",
                        "artifact_type": "research_observation",
                        "artifact_content": content,
                        "artifact_metadata": {
                            "completion_status": "complete",
                            "evidence_gaps": [
                                "合同附件未提供，无法核实付款期限，需要人工复核"
                            ]
                            if review
                            else [],
                            "disclosed_limitations": [],
                        },
                    },
                    ensure_ascii=False,
                )
            )
        if role == "reporter":
            assert all(body in text for body in bodies)
            assert not tool_names
            assert (
                "tender_full_evidence" in text and "local_search_tool" not in tool_names
            )
            assert case.rule_content in text
            if review:
                assert "业务待复核事项" in text
            return AIMessage(
                content=json.dumps(
                    {
                        "summary": "收费一致性审核完成，报告证据完整。",
                        "artifact_type": "report_revision",
                        "artifact_content": report,
                        "artifact_metadata": {
                            "completion_status": "complete",
                            "evidence_gaps": [
                                "合同附件未提供，无法核实付款期限，需要人工复核"
                            ]
                            if review
                            else [],
                            "disclosed_limitations": [],
                            "filename": f"audit-case-{case.case_id:02d}.json",
                        },
                    },
                    ensure_ascii=False,
                )
            )
        assert "sp-text-delivery-protocol" not in text
        if review and seen[role] == 3:
            return AIMessage(content="已完成")
        assert "sp_recall_memory" not in tool_names
        assert "sp-closed-loop-verification" not in text
        if seen[role] < 3:
            target = "researcher" if seen[role] == 1 else "reporter"
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "delegate-" + target,
                        "name": "sp_delegate",
                        "args": {
                            "target_agent": target,
                            "task": (
                                "核对价格计算口径" if review else "按完整规则审核并交付"
                            )
                            + historical_fault
                            if target == "researcher"
                            else "根据完整原文输出JSON报告",
                            "expected_output": "完整研究与证据"
                            if target == "researcher"
                            else "完整JSON报告",
                            "reason": "执行当前阶段",
                            "metadata": {"skill_names": ["tender-audit"]},
                        },
                    }
                ],
            )
        assert tool_names == ["sp_finish"], text[-5000:]
        match = re.search(r'final_artifact_ref="([^"]+)"', text)
        assert match, text[-5000:]
        return AIMessage(
            content="",
            tool_calls=[
                {
                    "id": "finish",
                    "name": "sp_finish",
                    "args": {
                        "final_artifact_ref": match[1],
                        "required_artifact_type": "report",
                        "summary": "审核完成",
                    },
                }
            ],
        )

    def factory(*args, **kwargs):
        return ScriptedModel(script=respond, callbacks=[trace])

    monkeypatch.setattr(models, "create_chat_model", factory)
    monkeypatch.setattr(executor_module, "create_chat_model", factory)
    import deerflow.agents.lead_agent.agent as lead

    monkeypatch.setattr(lead, "create_chat_model", factory)
    settings = {
        "thread_id": thread,
        "run_id": run_id,
        "user_id": "default",
        "model_name": "deepseek-flash",
        "non_interactive": True,
        "sp_enable_post_read_verification": False,
        "sp_monotonic_post_read_fallback": False,
        "sp_max_post_read_verifications": 0,
        "sp_skip_empty_memory_preflight": True,
        "max_concurrent_subagents": 1,
    }
    config = {
        "configurable": settings,
        "context": settings,
        "callbacks": [trace],
        "recursion_limit": 100,
    }
    contract = {
        "version": 1,
        "mode": "tender_audit",
        "delivery_mode": "artifact",
        "original_issue": case.task_context(),
        "acceptance_policy": case.report_instructions(),
        "output_file_extension": ".json",
    }
    if entrypoint == "graph":
        with profile.bind():
            graph = make_sp_agent(
                config, app_config=app, extensions=profile.extensions()
            )
            state = await asyncio.wait_for(
                graph.ainvoke(
                    {
                        "messages": [HumanMessage(content=case.user_input())],
                        "sp_task_contract": contract,
                    },
                    config=config,
                    context=settings,
                ),
                timeout=12,
            )
    else:
        from tender_audit import worker

        directory = tmp_path / "delivery"
        monkeypatch.setattr(
            worker,
            "initialize",
            lambda *args: (app, trace, rag, thread, outputs, profile),
        )
        summary = await asyncio.wait_for(worker.run(directory, case), timeout=12)
        assert summary["status"] == "completed"
        state = json.loads((directory / "final_state.json").read_text())
        run_id = state["sp_loop_run_id"]
        assert json.loads((directory / "result.json").read_text()) == report
        assert (directory / "native-events").exists()
    assert seen == {
        "central": 3 + int(review),
        "researcher": research_rounds + 1,
        "reporter": 1,
    }
    assert len(trace.model_records) == research_rounds + 5 + int(review)
    assert not any("summari" in r["agent"] for r in trace.model_records)
    ref = selected_report(state, run_id)
    assert ref is not None, state.get("sp_last_handler_result")
    path = outputs / ref["virtual_path"].removeprefix("/mnt/user-data/outputs/")
    assert validate_result(path.read_text(), case)["valid"]
    assert json.loads(path.read_text()) == report
    assert rag.metrics()["http_attempts"] == 2 * research_rounds
