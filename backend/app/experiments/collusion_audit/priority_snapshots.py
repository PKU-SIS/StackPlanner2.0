"""Pressure-only projection of recoverable old calculation previews."""

import copy
import json

from langchain_core.messages import HumanMessage, ToolMessage

from .reporter_delivery import expand_frame

BULK_PREVIEWS = {"shared_semantic_review_contexts", "common_reference_differences"}
GUIDE = (
    "上下文容量提示：仅较早计算快照中的大型示例和句子总览改为完整文件入口；不是零命中、未解析、已复核或已排除。"
    "完整规则、公共模板原文、历史合同归属、最新受托任务、已交接事实、反证与本轮实际工具正文仍保留。"
    "按需通过保留的文件和工具入口补查；优先在本次受托范围形成新增事实、未决事项与原件定位，避免反复追加全量批次。"
    "后续步骤和角色仍由Central自主决定。这是旧输入快照取舍，不是模型输出JSON修复。"
)


def text_chars(messages):
    total = 0
    for m in messages:
        if isinstance(m.content, str):
            total += len(m.content)
        elif isinstance(m.content, list):
            total += sum(len(p.get("text", "")) for p in m.content if isinstance(p, dict) and p.get("type") == "text")
    return total


def has_input_ref(value):
    if isinstance(value, dict):
        return "$sp_input_ref" in value or any(has_input_ref(v) for v in value.values())
    return isinstance(value, list) and any(has_input_ref(v) for v in value)


def prioritize_preloaded_snapshots(request, action_id):
    messages = list(request.messages)
    parsed = {}
    frame_index = None
    for i, m in enumerate(messages):
        if isinstance(m, HumanMessage) and isinstance(m.content, str) and "<sp-subagent-task>" in m.content:
            try:
                tail = m.content.split("<sp-subagent-task>", 1)[1].lstrip()
                frame, end = json.JSONDecoder().raw_decode(tail)
                if isinstance(frame, dict) and frame.get("action_id") == action_id:
                    if has_input_ref(frame):
                        return request, {}
                    parsed[i] = (expand_frame(frame), tail[end:])
                    frame_index = i
            except (ValueError, TypeError, KeyError, IndexError, RecursionError):
                return request, {}
        elif isinstance(m, HumanMessage) and m.name == "current_code_facts" and isinstance(m.content, str):
            try:
                head, body = m.content.split("\n", 1)
                v = json.loads(body)
                if has_input_ref(v):
                    return request, {}
                parsed[i] = (v, head)
            except (ValueError, TypeError):
                return request, {}
        elif isinstance(m, ToolMessage) and isinstance(m.content, str):
            try:
                if has_input_ref(json.loads(m.content)):
                    return request, {}
            except (ValueError, TypeError):
                pass
    if frame_index is None:
        return request, {}
    omitted = 0

    def facts_view(facts):
        nonlocal omitted
        result = copy.deepcopy(facts)
        for name, scope in result.get("source_quality_navigation", {}).items():
            if name not in BULK_PREVIEWS or not isinstance(scope, dict) or not scope.get("full_collection_path"):
                continue
            records = scope.get("records")
            if isinstance(records, list) and records:
                omitted += len(records)
                scope.update(records=[], shown=0, context_preview_omitted=True, omitted_preview_record_count=len(records), preview_is_not_complete_review=True)
            if scope.get("source_observation_index"):
                scope.update(source_observation_index=[], source_observation_index_complete=False, context_index_omitted=True)
            if scope.get("sentence_overview"):
                scope["sentence_overview"] = {"context_preview_omitted": True, "complete_collection_path": scope["full_collection_path"], "not_a_review_or_zero_count": True}
                omitted += 1
        return result

    frame, suffix = parsed[frame_index]
    frame = copy.deepcopy(frame)
    for run in frame.get("context_refs", {}).get("audit_calculation_runs", []):
        if not isinstance(run, dict) or not run.get("fact_index_path"):
            continue
        if isinstance(run.get("code_facts"), dict):
            run["code_facts"] = facts_view(run["code_facts"])
        nav = run.get("m01_navigation", {})
        if isinstance(nav, dict) and nav.get("shared_sentence_collection_path") and isinstance(nav.get("shared_sentence_overview"), (dict, list)) and len(json.dumps(nav["shared_sentence_overview"], ensure_ascii=False)) > 4096:
            nav["shared_sentence_overview"] = {"context_preview_omitted": True, "complete_collection_path": nav["shared_sentence_collection_path"], "not_a_review_or_zero_count": True}
            omitted += 1
    for i, (value, head) in parsed.items():
        if i == frame_index:
            continue
        value = copy.deepcopy(value)
        rows = value if isinstance(value, list) else [value]
        for row in rows:
            if isinstance(row, dict) and isinstance(row.get("code_facts"), dict):
                row["code_facts"] = facts_view(row["code_facts"])
        messages[i] = messages[i].model_copy(update={"content": head + "\n" + json.dumps(value, ensure_ascii=False, separators=(",", ":"))})
    if not omitted:
        return request, {}
    old = messages[frame_index]
    prefix = old.content.split("<sp-subagent-task>", 1)[0]
    messages[frame_index] = old.model_copy(update={"content": prefix + "<sp-subagent-task>\n" + json.dumps(frame, ensure_ascii=False, separators=(",", ":")) + suffix + "\n" + GUIDE})
    return request.override(messages=messages), {"old_previews_omitted": omitted, "current_tool_bodies_unchanged": True, "rules_public_sources_and_counterevidence_preserved": True}
