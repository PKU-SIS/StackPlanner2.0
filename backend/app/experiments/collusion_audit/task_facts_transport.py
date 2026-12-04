"""Task identity transport when canonical raw facts are already injected."""


def calculation_identity_transport(row, fact_indexes):
    """Defer duplicate bodies only if this exact run has a canonical fact index."""
    index = fact_indexes.get(row.get("audit_run_id"))
    if not isinstance(index, dict) or index.get("audit_run_id") != row.get("audit_run_id"):
        return row
    result = {key: value for key, value in row.items() if key not in {"code_facts", "m01_navigation"}}
    result["fact_body_transport"] = {
        "canonical_message": "current_code_facts",
        "source_bodies_not_removed_from_canonical_message": True,
        "complete_result_path": row.get("complete_result_path"),
        "fact_index_path": row.get("fact_index_path"),
        "note": "本次任务仅去掉重复副本。完整当前代码事实由同一请求的current_code_facts实际注入；原始集合和全部原文可按真实路径读取。未核范围不算已核。",
    }
    return result
