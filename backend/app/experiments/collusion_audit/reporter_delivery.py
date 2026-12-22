"""Opt-in Reporter transport: exact references, bounded requests, native control."""

import asyncio
import hashlib
import json
import re
import time
from contextvars import ContextVar

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage, HumanMessage

DELIVERY_CONTEXT = ContextVar("collusion_reporter_delivery", default=None)
REF = "$sp_same_request"


def compact_frame(frame):
    seen = {}

    def visit(value, path):
        signature = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        if len(signature) >= 256 and signature in seen:
            return {REF: seen[signature]}
        if isinstance(value, dict):
            result = {k: visit(v, path + "/" + str(k).replace("~", "~0").replace("/", "~1")) for k, v in value.items()}
        elif isinstance(value, list):
            result = [visit(v, path + "/" + str(i)) for i, v in enumerate(value)]
        else:
            result = value
        if len(signature) >= 256:
            seen[signature] = path
        return result

    return visit(frame, "")


def expand_frame(frame):
    def get(path):
        value = frame
        for part in path.split("/")[1:]:
            part = part.replace("~1", "/").replace("~0", "~")
            value = value[int(part)] if isinstance(value, list) else value[part]
        return value

    def visit(value):
        if isinstance(value, dict):
            if set(value) == {REF}:
                return visit(get(value[REF]))
            return {k: visit(v) for k, v in value.items()}
        if isinstance(value, list):
            return [visit(v) for v in value]
        return value

    return visit(frame)


class PostwriteFailure(RuntimeError):
    """A failed report handoff never authorizes editing the report."""


class PostwriteGuard:
    def __init__(self):
        self.tail = ""
        self.pending = 0

    def feed(self, text):
        if not text:
            return
        self.tail = (self.tail + text)[-1024:]
        self.pending += len(text)
        if self.pending < 32:
            return
        self.pending = 0
        if re.search(r"\s{256}", self.tail):
            raise PostwriteFailure("excessive whitespace in post-write reply")
        # Repeated field names without values, as opposed to valid arrays of records.
        fields = re.findall(r'"([a-z_]{3,40})"\s*,', self.tail)
        if (
            len(fields) >= 12
            and len(set(fields[-12:])) <= 9
            and not re.search(r"[:{}\[\]]", self.tail[-128:])
            and len(set(fields[-12:]) & {"summary", "artifact_metadata", "source_artifact_ids", "quality_checks", "evidence_gaps", "created_paths", "data_limitations", "evidence_level"}) >= 2
        ):
            raise PostwriteFailure("repeated field names without values in post-write reply")


def _check_postwrite(result):
    messages = [result] if isinstance(result, AIMessage) else getattr(result, "result", [])
    if len(messages) != 1 or not isinstance(messages[0], AIMessage):
        raise PostwriteFailure("no stage result")
    reply = messages[0]
    if reply.tool_calls or reply.invalid_tool_calls or reply.response_metadata.get("finish_reason") not in (None, "stop"):
        raise PostwriteFailure("incomplete post-write response")
    try:
        data = json.loads(reply.text)
    except ValueError as exc:
        raise PostwriteFailure("invalid post-write JSON") from exc
    # Only check the transport envelope. Native stage validation owns the fields.
    if not isinstance(data, dict):
        raise PostwriteFailure("expected a post-write JSON object")


class ReporterDeliveryMiddleware(AgentMiddleware):
    def __init__(self, action_id, trace, request_timeout=900):
        self.action_id, self.trace, self.request_timeout = action_id, trace, request_timeout
        self.postwrite_projection = None

    def project(self, request):
        messages = []
        before = after = 0
        for message in request.messages:
            content = message.content
            if isinstance(message, HumanMessage) and isinstance(content, str) and "<sp-subagent-task>" in content:
                head, tail = content.split("<sp-subagent-task>", 1)
                try:
                    stripped = tail.lstrip()
                    frame, end = json.JSONDecoder().raw_decode(stripped)
                    if frame.get("action_id") == self.action_id:
                        compact = compact_frame(frame)
                        if expand_frame(compact) != frame:
                            raise ValueError("Reporter source reference roundtrip failed")
                        suffix = stripped[end:]
                        replacement = head + "<sp-subagent-task>\n" + json.dumps(compact, ensure_ascii=False, separators=(",", ":")) + suffix
                        replacement += "\n同一请求内的" + REF + "为JSON Pointer，引用本条任务中已完整出现的完全相同值；按原值理解，无需额外读取。完整规则、证据、不同判断和局限未删除。"
                        before += len(content)
                        after += len(replacement)
                        message = message.model_copy(update={"content": replacement})
                except json.JSONDecodeError:
                    pass
            messages.append(message)
        if before:
            self.trace.event("reporter.input_projection", action_id=self.action_id, before_chars=before, after_chars=after, lossless_roundtrip=True)
        projected = request.override(messages=messages)
        return self.postwrite_projection.project(projected) if self.postwrite_projection is not None else projected

    async def awrap_model_call(self, request, handler):
        from openai import APIConnectionError, APIStatusError, LengthFinishReasonError

        from .reporter_stream import IncompleteReporterStream

        request = self.project(request)
        context = {"trace": self.trace, "action_id": self.action_id, "normal_chars": 0}
        closing = any(getattr(m, "name", None) == "audit_postwrite_receipt" for m in request.messages) and self.postwrite_projection is not None and self.postwrite_projection.json_mode and not request.tools
        if closing:
            receipt = next(m for m in request.messages if getattr(m, "name", None) == "audit_postwrite_receipt")
            digest = json.loads(receipt.content)["written_report_sha256"]
            projection = self.postwrite_projection
        token = DELIVERY_CONTEXT.set(context)
        try:
            for attempt in range(2):
                if closing:
                    context["postwrite_guard"] = PostwriteGuard()
                    if not projection.path.resolve().is_relative_to(projection.outputs) or hashlib.sha256(projection.path.read_bytes()).hexdigest() != digest:
                        raise PostwriteFailure("post-write report changed")
                started = time.monotonic()
                pending = set(self.trace.pending)
                self.trace.event("reporter.request.started", action_id=self.action_id, attempt=attempt + 1, timeout_seconds=self.request_timeout)
                try:
                    result = await asyncio.wait_for(handler(request), timeout=self.request_timeout)
                    if closing:
                        _check_postwrite(result)
                        if attempt:
                            self.trace.event("reporter.postwrite_recovered", action_id=self.action_id, sha256=digest)
                    return result
                except BaseException as exc:
                    for rid in set(self.trace.pending) - pending:
                        self.trace._finish(rid, exception=exc, terminal_source="reporter_request_guard")
                    temporary = isinstance(exc, APIConnectionError) or isinstance(exc, APIStatusError) and (exc.status_code == 429 or exc.status_code >= 500)
                    # Retry a write only before its first output. A verified
                    # receipt permits one additional read-only handoff attempt.
                    retry = temporary and not context["normal_chars"] and time.monotonic() - started < 30 and attempt == 0
                    if closing and isinstance(exc, (PostwriteFailure, LengthFinishReasonError, IncompleteReporterStream)):
                        retry = attempt == 0
                        self.trace.event("reporter.postwrite_failed", action_id=self.action_id, sha256=digest, retry=retry, reason=type(exc).__name__)
                        if retry:
                            hint = HumanMessage(
                                content="当前HTML已成功写入。上次阶段交接未完成。仅重新返回简短合法的原生阶段JSON。summary用一句话概括，不逐字引用标点、引文或报告正文。保留真实完成状态与所有未决局限。禁止工具调用。",
                                name="audit_postwrite_retry",
                            )
                            request = request.override(messages=[*request.messages, hint])
                    self.trace.event("reporter.request.error", action_id=self.action_id, error_type=type(exc).__name__, error=str(exc), retry=retry)
                    if not retry:
                        raise
                    if temporary:
                        await asyncio.sleep(1)
                finally:
                    self.trace.event("reporter.request.ended", action_id=self.action_id, attempt=attempt + 1, elapsed_seconds=time.monotonic() - started)
        finally:
            DELIVERY_CONTEXT.reset(token)
