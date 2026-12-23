import json
from langchain_core.messages import ToolMessage
from test_profile import profile, Request
from tender_audit.profile import RequestMiddleware


def test_compact_snapshot_only_affects_model_projection(tmp_path):
    p = profile(tmp_path)
    chunk = {
        "id": "a12",
        "content": "逐字保留的标书原文",
        "positions": [[2, 10, 20, 1, 3], [2, 1, 4, 3, 4], [4, 2, 3, 1, 5]],
        "snapshot_score": 0.999,
        "document_id": "d",
        "dataset_id": "bound",
    }
    msg = ToolMessage(
        name="local_search_tool",
        tool_call_id="Q",
        content=json.dumps(
            {"chunks": [chunk], "dataset_id": "bound"}, ensure_ascii=False
        ),
    )
    req = Request([msg])
    p.snapshot_mode = True
    projected = RequestMiddleware(p, "researcher", "a").project(req)
    text = projected.messages[0].content
    assert (
        "逐字保留的标书原文" in text and "a12" in text and "snapshot_score" not in text
    )
    assert json.loads(text)["chunks"][0]["pages"] == [2, 4]
    assert json.loads(msg.content)["chunks"] == [chunk]
