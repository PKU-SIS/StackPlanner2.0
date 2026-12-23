"""Classify failed deliveries without publishing raw exceptions or model text."""

import json
import re

from .request_budget import over_limit


def diagnostics(records):
    errors = []
    for row in records:
        detail = str(row.get("error") or "")
        if not over_limit(detail):
            continue
        tokens = re.search(r"contains ([\d,]+) input tokens", detail, re.I)
        entry = {"role": row.get("agent"), "input_tokens": int(tokens[1].replace(",", "")) if tokens else None}
        lower = re.search(r"contains at least ([\d,]+) input tokens", detail, re.I)
        if lower and not tokens:
            entry["input_tokens_lower_bound"] = int(lower[1].replace(",", ""))
        errors.append(entry)
    return {"context_errors": len(errors), "first_context_error": errors[0]} if errors else {}


def _last_report_event(path):
    latest = None
    if path and path.is_file():
        with path.open() as stream:
            for line in stream:
                if not any(s in line for s in ('"reporter.postwrite_', '"collusion.reader_report_validation"', '"reporter.delivery_missing"')):
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event.get("event_type") == "reporter.delivery_missing" and latest and latest.get("action_id") == event.get("action_id") and latest.get("event_type") == "reporter.postwrite_failed":
                    continue
                if event.get("event_type") in {"reporter.postwrite_failed", "reporter.postwrite_recovered", "reporter.delivery_missing", "collusion.reader_report_validation"}:
                    latest = event
    return latest or {}


def diagnose(record, state, *, no_action=False, events=None):
    def reason(code, message):
        return {"failure_code": code, "failure_reason": message}

    if record.get("status") == "completed":
        return {}
    if record.get("delivery_error"):
        return reason("publication_failed", "正式交付文件、状态或文件摘要校验失败")
    error = str(record.get("error") or "")
    if record.get("catalog_error") or "Evidence catalog" in error:
        return reason("evidence_catalog", "报告准备阶段的证据编号或目录容量校验失败")
    if record.get("first_context_error") or over_limit(error):
        return reason("context_length", "模型输入超出上下文上限，详见 first_context_error 和模型调用记录")
    if "Timeout" in error or "timed out" in error:
        return reason("timeout", "请求或审核任务超时，请查看最后一次调用记录")
    if "Worker exited" in error:
        return reason("worker_exit", "工作进程提前结束，未生成最终统计")
    if error:
        if any(key in error for key in ("APIConnection", "APIStatus", "BadRequest", "RateLimit", "Authentication", "InternalServer")):
            return reason("provider_error", "模型接口异常，请查看调用错误记录")
        return reason("execution_error", "运行异常，请查看本次错误记录")
    if no_action:
        return reason("central_no_action", "主控在两次提醒后仍未发出实际控制动作")
    last = _last_report_event(events)
    if last.get("event_type") == "reporter.postwrite_failed":
        return reason("report_handoff", "报告已写入，阶段交接未完成")
    if last.get("event_type") == "collusion.reader_report_validation" and not last.get("passed"):
        if last.get("price_errors"):
            return reason("price_validation", "报价数字核验未通过")
        return reason("report_validation", "报告格式或交付检查未通过")
    if last.get("event_type") == "reporter.delivery_missing":
        return reason("missing_report", "报告角色未返回有效文件路径")
    if record.get("code_tool_statuses") and not record.get("code_tool_run_ids"):
        return reason("calculation_failed", "规则代码工具未取得有效结果")
    if state.get("sp_pending_human_interaction"):
        return reason("human_input", "主控请求人工补充信息")
    if not record.get("native_finish"):
        if last.get("passed"):
            return reason("unsubmitted", "报告已验收，主控未完成正式提交")
        return reason("incomplete", "原生审核流程未完成正式提交")
    if record.get("business_complete") is False:
        return reason("coverage_incomplete", "本次要求的复核记录尚未完成")
    if not record.get("code_tool_run_ids"):
        return reason("missing_calculation", "未发现本规则有效代码计算记录")
    return reason("invalid_artifact", "未选定有效报告或最终文件校验未通过")
