"""Tender-only distinction between an unresolved business fact and a failed action."""

import json
import re
from tender_audit.cases import AuditResult

CONTRACT = "Incomplete subagent output contract"
FORMAT = "Research handoff format invalid"
TECHNICAL = re.compile(
    r"工具.{0,12}(失败|异常|不可用|报错)|超时|截断|无法访问|未执行|检索失败|请求失败|权限不足|连接失败|"
    r"未完成|继续检索|需要补查|尚未检索|尚未核|未进行|可继续|重试|补充检索|"
    r"error|timeout|failed|invalid|incomplete|unexecuted|early:|recovered|protocol|truncated|tool call|no response|budget|blocked",
    re.I,
)
# A page break in a document table is a layout caveat. Mask only that
# phrase in the diagnostic view, never a tool/model error or the actual gap.
TABLE_LAYOUT = re.compile(
    r"(?:参数表|表格|表头|表内内容)(?:可能|存在|出现|发生|被)?跨页截断"
)
MATERIAL = re.compile(
    r"附件|公告|外部|另附|另见|另行提供|评标记录|评标报告|目录|清单|未上传|未提供"
)
UNCERTAIN = re.compile(
    r"未检索|未见|没有|缺失|不足|缺少|不在|未在|未载|无法|不明|不能|未能|未找到|未提供|未上传|未入库|未命中|未包含|未出现|未明确|未描述|未规定|未记载|未从|当前阶段无|未获取|未发现|需人工|未获取|未设|未确认|未列|未覆盖|未写|不包含|未呈现|未包含|未说明|无实际|待复核|需外部"
)
REVIEW = re.compile(
    r"未|无法|不明|不确定|需核|待核|不详|核实|未能|不足|缺|复核|确认|另附|另行|不完整|不明确"
)


def handoff_issue(trace):
    """Classify the last raw handoff for feedback only. Never change its content."""
    records = getattr(trace, "model_records", ())
    last = next((m for m in reversed(records) if m["agent"] == "researcher"), {})
    outputs = last.get("outputs")
    if not outputs or not isinstance(outputs[0], dict):
        return "contract"
    raw = outputs[0].get("content")
    if not isinstance(raw, str):
        return "contract"
    if re.search(r'"artifact_content"\s*:\s*"\s*(?:\[\s*[\[{"\\]|\{\s*")', raw):
        return "quoted_structure"
    try:
        json.JSONDecoder().raw_decode(raw, raw.index("{"))
    except json.JSONDecodeError as exc:
        if "control character" in exc.msg:
            return "control_character"
        if "delimiter" in exc.msg:
            return "delimiter"
        return "syntax"
    except (ValueError, RecursionError):
        return "syntax"
    return "contract"


def failure_stage(code, last_agent):
    if not code:
        return None
    if code.startswith("RESEARCH_") or code == "SOURCE_ACCESS_FAILED":
        return "researcher"
    if code.startswith("REPORT_"):
        return "reporter"
    if code.startswith("CENTRAL_"):
        return "central"
    return last_agent


def require_work(result, reason):
    meta = result.artifact_metadata
    meta["completion_status"] = result.completion_status = "partial"
    if reason not in meta.setdefault("evidence_gaps", []):
        meta["evidence_gaps"].append(reason)
    result.retryable = True
    result.recommended_action = "retry"


CELL_END = re.compile(
    r"(?:参数|条款|表格|表内|单元格|原文)(?:内容)?在(?:"
    r"[「“]([^」”\n]{3,48})[」”](?:处)?(?:被)?截断|"
    r"(?:chunk|片段)\s*([a-zA-Z0-9_-]{1,80})\s*(?:第\d+页|中)?(?:被)?截断于[「“]([^」”\n]{3,48})[」”])",
    re.I,
)


def execution_gap(text, sources):
    """Disambiguate quoted cell boundaries only in explicit business limitations."""
    view = TABLE_LAYOUT.sub("", text)
    if "截断" not in view or re.search(
        r"模型|工具|请求|输出|响应|上下文|尚需补查|待补查", view
    ):
        return TECHNICAL.search(view) or "截断" in view

    def confirmed(match):
        end = re.compile(re.escape(match[1] or match[3]) + r"\s*</t[dh]\s*>", re.I)
        return (
            ""
            if any(
                (
                    str(row["chunk"]["id"]) == match[2]
                    if match[2]
                    else re.search(
                        r"(?<![a-zA-Z0-9_-])"
                        + re.escape(str(row["chunk"]["id"]))
                        + r"(?![a-zA-Z0-9_-])",
                        text,
                    )
                )
                and end.search(row["chunk"]["content"])
                for row in sources
            )
            else match[0]
        )

    return TECHNICAL.search(CELL_END.sub(confirmed, view))


def business_limits(profile, result, role, report, *, typed=False):
    """Only move *all* remaining gaps when a bounded, grounded review is possible."""
    meta = result.artifact_metadata
    gaps = meta.get("evidence_gaps", [])
    if (
        result.completion_status != "partial"
        or not gaps
        or not result.is_success
        or result.stop_reason
        or result.error
        or meta.get("recovered_tool_evidence")
        or meta.get("unexecuted_public_tool_intent")
        or profile.control.failed_queries
        or profile.control.calls < 2
        or not result.artifact_content
        or meta.get("created_paths")
    ):
        return []
    sources = profile.ledger.snapshot()
    if any(
        len(g.strip()) < 10
        or (execution_gap(g, sources) if typed else TECHNICAL.search(g))
        or (not typed and not UNCERTAIN.search(g))
        for g in gaps
    ):
        return []
    body = json.dumps(result.artifact_content, ensure_ascii=False)
    cited = [
        str(x["chunk"]["id"])
        for x in sources
        if str(x["chunk"]["id"]) in body and x["chunk"]["content"].strip()
    ]
    if not cited:
        return []
    guidance = profile.control.guidance()
    sufficient = (
        guidance["low_yield"]
        or not guidance["remaining"]
        or any(n >= 2 for n in guidance["gaps"].values())
        or (
            profile.control.calls >= profile.control.soft_limit
            and len(guidance["last_rounds"]) >= 2
        )
    )
    # The bound tender index cannot establish external market conditions
    # or the current state of an external register. Keep the review obligation.
    if (
        typed
        and profile.control.calls >= 4
        and guidance["last_rounds"]
        and all(
            re.search(
                r"外部.{0,12}(?:核实|核对|核验|市场|佐证|确认|查证)|市场供给|市场供应商|市场数据|同类.{0,10}(?:参数|产品).{0,6}(?:比较|对比)",
                g,
            )
            and not re.search(r"尚需检索|未查|补查|原文未取|文件内.{0,6}待查", g)
            for g in gaps
        )
    ):
        sufficient = True
    if not sufficient:
        return []
    if role == "reporter" and (
        not report
        or not report.needs_review
        or not REVIEW.search(report.reference + report.conclusion)
    ):
        return []
    if role == "researcher" and result.artifact_type != "research_observation":
        return []
    return [
        {
            "description": g,
            "reason_type": "material_or_scope"
            if MATERIAL.search(g)
            else "unconfirmed_fact",
            "source_ids": cited[:12],
        }
        for g in gaps
    ]


def handle_result(profile, task, result):
    role = task.subagent_type
    meta = result.artifact_metadata
    report = None
    if not getattr(result, "is_success", False) or result.stop_reason or result.error:
        return
    gaps = meta.get("evidence_gaps", [])
    if role == "researcher":
        if (
            any(CONTRACT in str(g) for g in gaps)
            or meta.get("recovered_tool_evidence")
            or not result.artifact_content
        ):
            issue = handoff_issue(profile.trace)
            profile.format_recovery = issue
            profile.trace.event(
                "audit.handoff_invalid", action_id=task.action_id, issue=issue
            )
            require_work(
                result,
                f"{FORMAT} [{issue}]. Resubmit the native research object using existing evidence.",
            )
            return
        if profile.control.failed_queries or not profile.ledger.snapshot():
            require_work(
                result, "Source access incomplete. 检索失败或无可用正文，先恢复检索。"
            )
            return
    else:
        try:
            report = AuditResult.model_validate(result.artifact_content)
            if report.case_id != profile.case.case_id:
                raise ValueError
        except (ValueError, TypeError):
            require_work(
                result, "Report schema invalid. 按本次编号和原始字段交付 JSON 对象。"
            )
            return
        if profile.unresolved and not (
            report.needs_review and REVIEW.search(report.reference + report.conclusion)
        ):
            require_work(
                result,
                "Report omitted review. 逐项披露未决事项及影响，needs_review 必须为 true。",
            )
            return
    explicit = meta.get("audit_unresolved_items")
    typed = bool(
        explicit
        and role == "researcher"
        and not gaps
        and result.completion_status == "complete"
    )
    if typed:
        if not isinstance(explicit, list) or not all(
            isinstance(v, str) and v.strip() for v in explicit
        ):
            require_work(
                result, "Invalid audit_unresolved_items. 必须为逐项说明字符串数组。"
            )
            return
        for item in explicit:
            require_work(result, item)
    # The explicit field already denotes uncertainty. Keep all evidence,
    # execution and budget checks. Legacy free-text gaps still need a cue.
    limits = business_limits(profile, result, role, report, typed=typed)
    if limits:
        meta["audit_unresolved_items"] = limits
        meta["disclosed_limitations"] = list(
            dict.fromkeys(
                [*meta.get("disclosed_limitations", []), *meta["evidence_gaps"]]
            )
        )
        meta["evidence_gaps"] = []
        meta["completion_status"] = result.completion_status = "complete"
        result.retryable = False
        result.recommended_action = "accept"
        profile.trace.event(
            "audit.business_limits", role=role, items=limits, action_id=task.action_id
        )
    if role == "researcher" and result.completion_status == "complete":
        profile.unresolved = limits
        profile.research_ready = True


def diagnose(state, finished, stop, valid):
    if stop and "timeout" in stop:
        return "RULE_TIMEOUT"
    if stop and stop != "finished" and stop != "native_stop_without_finish":
        return "EXECUTION_FAILED"
    if finished:
        return None if valid else "REPORT_SCHEMA_INVALID"
    exhausted = state.get("sp_recovery_exhausted") or {}
    gaps = str(exhausted.get("evidence_gaps", []))
    if "Source access incomplete" in gaps:
        return "SOURCE_ACCESS_FAILED"
    if exhausted.get("target_agent") == "researcher":
        return (
            "RESEARCH_CONTRACT_INVALID"
            if CONTRACT in gaps or FORMAT in gaps
            else "RESEARCH_RECOVERY_EXHAUSTED"
        )
    if exhausted.get("target_agent") == "reporter":
        if "literal tokens" in gaps or "identifier-like" in gaps:
            return "REPORT_PROVENANCE_FAILED"
        if "schema invalid" in gaps or "JSON artifact" in gaps:
            return "REPORT_SCHEMA_INVALID"
        return "REPORT_RECOVERY_EXHAUSTED"
    if any(
        isinstance(ref, dict)
        and ref.get("run_id") == state.get("sp_loop_run_id")
        and (ref.get("metadata") or {}).get("target_agent") == "reporter"
        and (ref.get("metadata") or {}).get("completion_status") == "complete"
        for ref in (state.get("sp_current_artifact_refs") or {}).values()
    ):
        return "CENTRAL_FINISH_MISSING"
    return "CENTRAL_REPORT_MISSING"
