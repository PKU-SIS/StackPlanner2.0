"""Lossless references to literal values actually present in the current request."""

import hashlib
import json

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage

REF = "$sp_input_ref"
GUIDE = (
    "本条事实中的$sp_input_ref=[来源,JSON Pointer]引用本次输入中完全相同的原值："
    "task为本次sp-subagent-task JSON，tool:调用编号为该次实际工具JSON，note为本条事实数组。"
    "所有不同事实及原文均保留；沿引用按原值理解，不需要额外读文件。"
    "工具含_source_text_transport时，先按该工具的texts展开_source_text_ref；已有$sp_input_ref亦先按真实来源展开，再沿JSON Pointer取原值（含中间父节点引用）；原文本池路径仍有效。"
    "这是输入传输去重，不是阶段JSON修复。"
)


def _json(v):
    return json.dumps(v, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _child(path, k):
    return path + "/" + str(k).replace("~", "~0").replace("/", "~1")


def _has_marker(v):
    if isinstance(v, dict):
        return REF in v or any(_has_marker(x) for x in v.values())
    if isinstance(v, list):
        return any(_has_marker(x) for x in v)
    return False


def _expanded_source_root(value):
    """Compare logical source values, retaining legacy text-pool addresses."""
    spec = value.get("_source_text_transport") if isinstance(value, dict) else None
    if not isinstance(spec, dict) or spec.get("encoding") != "shared_source_text_v1":
        return value
    from .fact_context import expand_repeated_source_text

    try:
        expanded = expand_repeated_source_text(value)
        if not isinstance(expanded, dict) or set(expanded) != set(value) - {"_source_text_transport"}:
            return value
        return {key: value[key] if key == "_source_text_transport" else expanded[key] for key in value}
    except (KeyError, TypeError, ValueError, RecursionError):
        return value


def expand_references(value, roots):
    roots = {anchor: _expanded_source_root(body) for anchor, body in roots.items()}

    def dereference(node, seen):
        while isinstance(node, dict) and set(node) == {REF}:
            node, seen = resolve(*node[REF], seen)
        return node, seen

    def resolve(anchor, path, seen):
        token = (anchor, path)
        if token in seen:
            raise ValueError("cyclic input reference")
        chain = (*seen, token)
        node = roots[anchor]
        for part in path.split("/")[1:]:
            node, chain = dereference(node, chain)
            part = part.replace("~1", "/").replace("~0", "~")
            node = node[int(part)] if isinstance(node, list) else node[part]
        return node, chain

    def visit(v, seen=()):
        if isinstance(v, dict):
            if set(v) == {REF}:
                node, chain = resolve(*v[REF], seen)
                return visit(node, chain)
            return {k: visit(x, seen) for k, x in v.items()}
        if isinstance(v, list):
            return [visit(x, seen) for x in v]
        return v

    return visit(value)


def deduplicate_note(note, messages, action_id=None, *, preserve_mapping_order=False):
    if _has_marker(note):
        return note, {"reused_values": 0, "reason": "source marker collision"}
    roots = {}
    index = {}
    reused = 0

    def identity(value):
        return json.dumps(value, ensure_ascii=False, sort_keys=not preserve_mapping_order, separators=(",", ":"))

    def remember(v, anchor, path):
        encoded = identity(v)
        if len(encoded) >= 256:
            sig = hashlib.sha256(encoded.encode()).hexdigest()
            index.setdefault(sig, []).append((encoded, anchor, path))

    def scan(v, anchor, path=""):
        if _has_marker(v):
            return
        remember(v, anchor, path)
        if isinstance(v, dict):
            for k, x in v.items():
                scan(x, anchor, _child(path, k))
        elif isinstance(v, list):
            for k, x in enumerate(v):
                scan(x, anchor, _child(path, k))

    for m in messages:
        if not isinstance(m.content, str):
            continue
        anchor = None
        body = None
        if isinstance(m, HumanMessage) and action_id and "<sp-subagent-task>" in m.content:
            try:
                parsed = json.JSONDecoder().raw_decode(m.content.split("<sp-subagent-task>", 1)[1].lstrip())[0]
                if isinstance(parsed, dict) and parsed.get("action_id") == action_id:
                    anchor, body = "task", parsed
            except (ValueError, TypeError):
                pass
        elif isinstance(m, ToolMessage) and m.tool_call_id:
            try:
                anchor, body = "tool:" + m.tool_call_id, _expanded_source_root(json.loads(m.content))
            except (ValueError, TypeError):
                pass
        if anchor and anchor not in roots:
            if _has_marker(body):
                try:
                    body = expand_references(body, {**roots, anchor: body})
                except (ValueError, KeyError, IndexError, TypeError, RecursionError):
                    continue
                if _has_marker(body):
                    continue
            roots[anchor] = body
            scan(body, anchor)

    def visit(v, path=""):
        nonlocal reused
        encoded = identity(v)
        if len(encoded) >= 256:
            sig = hashlib.sha256(encoded.encode()).hexdigest()
            for original, anchor, target in index.get(sig, []):
                replacement = {REF: [anchor, target]}
                if original == encoded and len(_json(replacement)) + 32 < len(encoded):
                    reused += 1
                    return replacement
        if isinstance(v, dict):
            result = {k: visit(x, _child(path, k)) for k, x in v.items()}
        elif isinstance(v, list):
            result = [visit(x, _child(path, k)) for k, x in enumerate(v)]
        else:
            result = v
        remember(v, "note", path)
        return result

    projected = visit(note)
    roots["note"] = projected
    try:
        expanded = expand_references(projected, roots)
        if (identity(expanded) != identity(note)) if preserve_mapping_order else (expanded != note):
            return note, {"reused_values": 0, "reason": "roundtrip guard"}
    except (ValueError, KeyError, IndexError, TypeError, RecursionError):
        return note, {"reused_values": 0, "reason": "invalid reference guard"}
    before, after = len(_json(note)), len(_json(projected))
    if after >= before:
        return note, {"reused_values": 0, "reason": "no savings"}
    return projected, {"reused_values": reused, "before_chars": before, "after_chars": after, "lossless_roundtrip": True}


class LosslessFactsNoteMiddleware(AgentMiddleware):
    def __init__(self, trace=None, *, enabled=False, action_id=None, single_system_message=False, compact_report_assets=False, compact_task_frame=False, compact_source_json_text=False, prioritize_scoped_snapshots=False):
        self.trace, self.enabled, self.action_id = trace, enabled, action_id
        self.single_system_message = single_system_message
        self.compact_report_assets = compact_report_assets
        self.compact_task_frame = compact_task_frame
        self.compact_source_json_text = compact_source_json_text
        self.prioritize_scoped_snapshots = prioritize_scoped_snapshots

    def normalize_system(self, request):
        extra = [message for message in request.messages if isinstance(message, SystemMessage)]
        if not extra:
            return request
        original = getattr(request, "system_message", None)
        if original is not None and not isinstance(original, SystemMessage):
            return request
        parts = ([original] if original is not None else []) + extra
        if all(isinstance(message.content, str) for message in parts):
            content = "\n\n".join(message.content for message in parts)
        else:
            content = []
            for message in parts:
                content.extend([{"type": "text", "text": message.content}] if isinstance(message.content, str) else message.content)
        merged = parts[0].model_copy(update={"content": content})
        if self.trace:
            self.trace.event("collusion.local_single_system_projection", action_id=self.action_id, original_system_count=len(parts), all_system_content_preserved=True, document_data_not_promoted=True, json_repair=False)
        return request.override(system_message=merged, messages=[message for message in request.messages if not isinstance(message, SystemMessage)])

    def project_task_frames(self, messages):
        from .reporter_delivery import REF as FRAME_REF
        from .reporter_delivery import compact_frame, expand_frame

        def has_reference(value):
            if isinstance(value, dict):
                return FRAME_REF in value or any(has_reference(v) for v in value.values())
            return isinstance(value, list) and any(has_reference(v) for v in value)

        projected = list(messages)
        changed = False
        for i, message in enumerate(messages):
            if not isinstance(message, HumanMessage) or not isinstance(message.content, str) or "<sp-subagent-task>" not in message.content:
                continue
            head, tail = message.content.split("<sp-subagent-task>", 1)
            try:
                stripped = tail.lstrip()
                frame, end = json.JSONDecoder().raw_decode(stripped)
                if not isinstance(frame, dict) or frame.get("action_id") != self.action_id or has_reference(frame):
                    continue
                compact = compact_frame(frame)
                if expand_frame(compact) != frame:
                    continue
                replacement = head + "<sp-subagent-task>\n" + json.dumps(compact, ensure_ascii=False, separators=(",", ":")) + stripped[end:]
                replacement += "\n同一请求内的$sp_same_request为JSON Pointer，引用本条任务内已完整出现的完全相同原值。按原值理解，无须额外读文件；完整规则、不同原文、来源和判断均保留。阶段交接写解析后的实际事实，不复制传输引用。"
                if len(replacement) >= len(message.content):
                    continue
            except (ValueError, TypeError, KeyError, IndexError, RecursionError):
                continue
            projected[i] = message.model_copy(update={"content": replacement})
            changed = True
            if self.trace:
                self.trace.event(
                    "collusion.scoped_task_frame_projection", action_id=self.action_id, before_chars=len(message.content), after_chars=len(replacement), lossless_roundtrip=True, full_rules_and_evidence_preserved=True, json_repair=False
                )
        return projected, changed

    def project(self, request, *, allow_priority=True):
        if not self.enabled:
            return request
        if self.single_system_message:
            request = self.normalize_system(request)
        original_request = request
        messages = list(request.messages)
        changed = False
        if self.compact_task_frame:
            messages, changed = self.project_task_frames(messages)
        if self.compact_report_assets:
            from .template_assets import compact_approved_assets

            for i, message in enumerate(messages):
                if not isinstance(message, ToolMessage) or message.name != "read_file" or not isinstance(message.content, str):
                    continue
                try:
                    value = json.loads(message.content)
                except (ValueError, TypeError):
                    continue
                if not isinstance(value, dict):
                    continue
                path = value.get("file_path", "")
                if not isinstance(path, str) or not path.startswith("/mnt/user-data/outputs/") or not path.endswith(".html") or "/../" in path:
                    continue
                original = value.get("text")
                compact = compact_approved_assets(original)
                if compact == original:
                    continue
                value = {**value, "text": compact}
                messages[i] = message.model_copy(update={"content": json.dumps(value, ensure_ascii=False, separators=(",", ":"))})
                changed = True
                if self.trace:
                    self.trace.event("reporter.read_static_assets_projection", action_id=self.action_id, before_chars=len(original), after_chars=len(compact), body_unchanged=True, lossless_roundtrip=True)
        if self.compact_source_json_text:
            from .source_text_projection import project_calculation_source_text

            for i, message in enumerate(messages):
                if not isinstance(message, ToolMessage) or message.name not in {"read_file", "audit_read_complete", "audit_read_result"} or not isinstance(message.content, str):
                    continue
                try:
                    value = json.loads(message.content)
                except (ValueError, TypeError):
                    continue
                projected, stats = project_calculation_source_text(value, messages[:i], self.action_id, message.tool_call_id)
                if not stats:
                    continue
                messages[i] = message.model_copy(update={"content": json.dumps(projected, ensure_ascii=False, separators=(",", ":"))})
                changed = True
                if self.trace:
                    self.trace.event("collusion.source_jsonl_input_projection", action_id=self.action_id, **stats, no_unique_evidence_removed=True, json_repair=False)
        for i, message in enumerate(messages):
            if not isinstance(message, HumanMessage) or message.name != "current_code_facts" or not isinstance(message.content, str):
                continue
            try:
                head, body = message.content.split("\n", 1)
                note = json.loads(body)
            except (ValueError, TypeError):
                continue
            prepared, stats = deduplicate_note(note, [m for j, m in enumerate(messages) if j != i], self.action_id)
            if not stats.get("reused_values"):
                continue
            messages[i] = message.model_copy(update={"content": head + GUIDE + "阶段交接写解析后的实际事实与原件定位，不把传输引用抄作结论。\n" + json.dumps(prepared, ensure_ascii=False, separators=(",", ":"))})
            changed = True
            if self.trace:
                self.trace.event("collusion.lossless_fact_note_projection", action_id=self.action_id, **stats)
        result = request.override(messages=messages) if changed else request
        if allow_priority and self.prioritize_scoped_snapshots:
            from .priority_snapshots import prioritize_preloaded_snapshots, text_chars

            before = text_chars(result.messages)
            if before > 400000:
                prepared, stats = prioritize_preloaded_snapshots(original_request, self.action_id)
                if stats:
                    candidate = self.project(prepared, allow_priority=False)
                    after = text_chars(candidate.messages)
                    if after < before:
                        if self.trace:
                            self.trace.event("collusion.scoped_old_preview_pressure_projection", action_id=self.action_id, before_chars=before, after_chars=after, **stats, raw_sources_retained=True, json_repair=False)
                        return candidate
        return result

    def wrap_model_call(self, request, handler):
        return handler(self.project(request))

    async def awrap_model_call(self, request, handler):
        return await handler(self.project(request))
