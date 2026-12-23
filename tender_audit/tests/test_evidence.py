import json

from langchain_core.messages import AIMessage, ToolMessage

from tender_audit.evidence import EvidenceLedger, project_sources


def hit(identifier, body, page=1):
    return {
        "id": identifier,
        "content": body,
        "document_id": "doc",
        "positions": [[page]],
    }


def test_ledger_retains_versions_positions_and_exact_body(tmp_path):
    ledger = EvidenceLedger("bound", tmp_path)
    body = '完整原文\n第2行 "引号" 与 \\反斜杠'
    assert ledger.add([hit("A", body)], query="q1")["new_sources"] == 1
    assert ledger.add([hit("A", body, 2)], query="q2")["new_sources"] == 0
    assert ledger.add([hit("A", body + "改版")], query="q3")["new_sources"] == 1
    snapshot = ledger.snapshot()
    assert len(snapshot) == 2
    assert snapshot[0]["chunk"]["content"] == body
    assert [x["chunk"]["positions"] for x in snapshot[0]["hits"]] == [[[1]], [[2]]]
    disk = json.loads((tmp_path / "evidence-ledger.json").read_text())
    assert disk["sources"] == snapshot
    assert EvidenceLedger("other", tmp_path / "other").snapshot() == []


def test_request_sharing_is_lossless_and_keeps_tool_pairs_and_originals():
    a, b, c = hit("A", "A" * 2000), hit("B", "B" * 2000), hit("C", "C" * 2000)
    values = [
        {"dataset_id": "bound", "chunks": [a, b]},
        {"dataset_id": "bound", "chunks": [{**b, "positions": [[3]]}, c]},
    ]
    messages = []
    for i, value in enumerate(values):
        messages += [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": str(i),
                        "name": "local_search_tool",
                        "args": {"query": str(i)},
                    }
                ],
            ),
            ToolMessage(
                content=json.dumps(value), name="local_search_tool", tool_call_id=str(i)
            ),
        ]
    original = [m.model_dump() for m in messages]
    projected, stats = project_sources(messages, dataset_id="bound")
    assert stats["unique_sources"] == 3 and stats["source_occurrences"] == 4
    assert stats["after_chars"] < stats["before_chars"]
    shared = json.loads(projected[-1].content)["audit_shared_sources"]
    common = json.loads(projected[-1].content)["audit_shared_source_metadata"]
    restored = []
    for m in projected:
        if isinstance(m, ToolMessage):
            hits = []
            for ref in json.loads(m.content)["chunks"]:
                ref = {"ref": ref} if isinstance(ref, str) else ref
                chunk = {**common, **shared[ref["ref"]]}
                for key in ref.get("drop", []):
                    chunk.pop(key, None)
                chunk.update(ref.get("set", {}))
                hits.append(chunk)
            restored.append(hits)
    assert restored == [v["chunks"] for v in values]
    assert [m.model_dump() for m in messages] == original
    assert [m.tool_call_id for m in projected if isinstance(m, ToolMessage)] == [
        "0",
        "1",
    ]


def test_projection_does_not_reinterpret_unknown_or_other_dataset():
    message = ToolMessage(
        content='{"dataset_id":"other","chunks":[]}',
        name="local_search_tool",
        tool_call_id="x",
    )
    projected, stats = project_sources([message], dataset_id="bound")
    assert projected == [message] and not stats["applied"]


def test_required_sources_have_priority_and_never_truncate(tmp_path):
    import pytest

    ledger = EvidenceLedger("bound", tmp_path)
    ledger.add([hit("early", "x" * 200), hit("late", "y" * 200)], query="q")
    text, omitted, rows = ledger.packet("late", limit=300, require_references=True)
    assert omitted == ["early"] and "y" * 200 in text
    assert [r["id"] for r in rows] == ["late", "early"]
    for row in rows:
        assert (tmp_path / "audit-sources" / row["path"].split("/")[-1]).exists()
    with pytest.raises(ValueError, match="Required cited"):
        ledger.packet("late", limit=20, require_references=True)


def test_budget_feedback_keeps_shared_sources_and_original_notice():
    body = "原文" * 2000
    value = {"dataset_id": "bound", "chunks": [hit("c", body)]}
    messages = [
        ToolMessage(
            content=json.dumps(x, ensure_ascii=False),
            name="local_search_tool",
            tool_call_id=str(i),
        )
        for i, x in enumerate(
            [value, value, {"status": "gap_followup_used", "gap": "支付"}]
        )
    ]
    projected, stats = project_sources(messages, dataset_id="bound")
    assert stats["applied"] and stats["unique_sources"] == 1
    assert projected[-1] is messages[-1]
    assert sum(m.content.count(body) for m in projected) == 1
