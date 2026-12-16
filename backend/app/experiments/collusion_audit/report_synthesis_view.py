"""Optional report-only source view; all analyst facts and backing files stay intact."""

import copy
import json
from pathlib import Path


def report_synthesis_facts(facts, result_root, *, source_index=None, min_chars=32000):
    """Avoid re-injecting an oversized raw triage list into report synthesis.

    Only a verified, disk-backed semantic-candidate array is deferred. Full
    lexical hypotheses, source-role distinctions, quantities, warnings, and
    phase evidence are untouched. This is neither a review verdict nor an
    output/JSON repair; the reporter can still read every source through tools.
    """
    panel = facts.get("general_quality_review", {})
    semantic = panel.get("common_sentence_semantic_review", {}) if isinstance(panel, dict) else {}
    groups = semantic.get("groups") if isinstance(semantic, dict) else None
    if not isinstance(groups, list) or not groups or len(json.dumps(groups, ensure_ascii=False)) < min_chars:
        return facts
    root = Path(result_root)
    if root.name != facts.get("audit_run_id") or not (root / "facts-index.json").is_file() or not (root / "shared_semantic_review_contexts.jsonl").is_file():
        return facts
    if source_index is None:
        try:
            source_index = json.loads((root / "facts-index.json").read_text())
        except (OSError, ValueError):
            return facts
    if not isinstance(source_index, dict):
        return facts
    source_panel = source_index.get("general_quality_review", {})
    source_semantic = source_panel.get("common_sentence_semantic_review", {}) if isinstance(source_panel, dict) else {}
    if source_index.get("audit_run_id") != facts.get("audit_run_id") or source_semantic.get("groups") != groups:
        return facts
    base = "/mnt/user-data/outputs/bid_audit/" + root.name
    result = copy.deepcopy(facts)
    result["general_quality_review"]["common_sentence_semantic_review"]["groups"] = {
        "deferred_record_count": len(groups),
        "source_file": base + "/facts-index.json",
        "json_pointer": "/general_quality_review/common_sentence_semantic_review/groups",
        "complete_collection": base + "/shared_semantic_review_contexts.jsonl",
        "not_a_semantic_review": True,
        "report_synthesis_view": True,
        "reading_boundary": (
            "此处仅不再把大量初始候选全文自动重复注入报告撰写请求；完整原文和两端出处仍在上述真实文件。"
            "候选未在本条消息展开，不表示不存在、已审核、正常或已排除。"
            "报告应依据本轮取证/复核产物和真实补读，保留新增发现、反证、未解决事项及覆盖局限。"
            "若具体风险缺依据，可按疑点补读；不必为排版重新遍历全部候选。"
        ),
    }
    return result
