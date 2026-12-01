"""Fit only native, tool-free research continuation to the serving context.

Tokenization is not model generation. Never trim messages or retry generation;
fail closed if the serving tokenizer cannot establish the available capacity.
"""
from __future__ import annotations

import json
from urllib.parse import urlsplit, urlunsplit

import httpx


class ContinuationCapacityError(ValueError):
    pass


def native_research_task(payload):
    for message in payload.get("messages", []):
        content = message.get("content")
        if message.get("role") != "user" or not isinstance(content, str):
            continue
        text = content.lstrip()
        # The production input sanitizer wraps the host-rendered task. Parse
        # only its exact outer envelope, while tokenizing the original wrapped
        # messages unchanged. Never search inside quoted evidence for a task.
        begin, finish = "--- BEGIN USER INPUT ---", "--- END USER INPUT ---"
        if text.startswith(begin) and text.rstrip().endswith(finish):
            text = text.rstrip()[len(begin):-len(finish)].strip()
        marker = "<sp-subagent-task>"
        if not text.startswith(marker):
            continue
        try:
            task, end = json.JSONDecoder().raw_decode(text[len(marker):].lstrip())
        except (ValueError, TypeError):
            continue
        if not text[len(marker):].lstrip()[end:].lstrip().startswith("</sp-subagent-task>"):
            continue
        if not isinstance(task, dict):
            continue
        meta = task.get("metadata")
        if (isinstance(meta, dict) and meta.get("report_role") == "researcher" and meta.get("report_id")
                and task.get("subagent_type") == "researcher"):
            return task
    return None


def is_native_continuation(payload):
    task = native_research_task(payload)
    return bool(task and task['metadata'].get('report_output_continuation') is True)


def clarify_continuation_structure(payload):
    if not is_native_continuation(payload):
        return payload
    rule = (
        '[HOST CONTINUATION STRUCTURE]\n'
        '公开输出将逐字接到保存正文的最后一个字符之后。先完成该位置的句子或表格结构，'
        '再写其后缺失的内容。如果正文停在表头、分隔线或表格行内，首先直接续接该表格，'
        '不能在表头与数据行之间插入引用段落、说明、标题或新的表头。'
        '已有表头及分隔线时，直接写缺失数据行，不再输出分隔线或重复记录；'
        'gap execution 表每个已分配 gap_id 在前缀与续写合计只能有一行，'
        '已在前缀完成的行不要重写，按给定执行记录保留 execution 和 material_ids。'
        '续写不重写前缀、不补做研究、不新增来源或材料编号；只使用给定证据和执行记录。'
    )
    messages = list(payload['messages'])
    for index, message in enumerate(messages):
        if message.get('role') == 'system' and isinstance(message.get('content'), str):
            messages[index] = {**message, 'content': message['content'] + '\n\n' + rule}
            break
    else:
        messages.insert(0, {'role': 'system', 'content': rule})
    return {**payload, 'messages': messages}


SUPPLEMENT_IDENTIFIER_RULE = (
    '[HOST SAVED MATERIAL IDENTIFIERS] Material IDs are opaque identifiers, '
    'not a numeric sequence to complete. In the required gap execution table, '
    'list only actually saved material IDs explicitly returned by the tools or supplied '
    'in the task packet, relevant to that gap, each once. Never extrapolate, invent '
    'or pad material IDs. Finish each row and the table; write the required cited '
    'synthesis. Use canonical [S<n>] citations for source_id beside factual claims; '
    '[m<n>] or (S<n>) is not a source citation. Keep the saved source URL and material/line locator. '
    'The execution column describes whether the assigned search was performed, '
    'not whether its evidence meets the stop condition. Insufficient or indirect evidence '
    'must be explained in the synthesis; it does not turn a performed search into '
    'not_attempted. Use not_attempted only for work actually untouched, and technical_error '
    'only for actual execution failures. Do not invent execution or relevance. '
    'This repeats the native saved-evidence requirement and does not '
    'change which gaps were researched or who judges evidence sufficiency.'
)


def clarify_supplement_identifiers(payload):
    task = native_research_task(payload)
    if not task:
        return payload
    meta = task['metadata']
    if (not meta.get('report_gap_ids') or meta.get('report_pre_research')
            or meta.get('report_output_continuation') or meta.get('report_supplement_repair')):
        return payload
    messages = list(payload['messages'])
    for index, message in enumerate(messages):
        if message.get('role') == 'system' and isinstance(message.get('content'), str):
            messages[index] = {**message, 'content': message['content'] + '\n\n' + SUPPLEMENT_IDENTIFIER_RULE}
            break
    else:
        messages.insert(0, {'role': 'system', 'content': SUPPLEMENT_IDENTIFIER_RULE})
    return {**payload, 'messages': messages}


def fit_continuation(payload, *, context_limit, base_url, client=None):
    """Return a payload copy and metadata; keep the entire prompt unchanged."""
    if context_limit is None or not is_native_continuation(payload):
        return payload, None
    if type(context_limit) is not int or context_limit < 1024:
        raise ContinuationCapacityError("invalid_continuation_context_limit")
    if payload.get("tools") or any(
        m.get("role") not in {"system", "user"} or not isinstance(m.get("content"), str)
        for m in payload.get("messages", [])
    ):
        raise ContinuationCapacityError("unsupported_continuation_message_shape")
    keys = [k for k in ("max_tokens", "max_completion_tokens") if k in payload]
    if len(keys) != 1 or type(payload[keys[0]]) is not int or payload[keys[0]] <= 0:
        raise ContinuationCapacityError("invalid_continuation_output_reservation")
    url = urlsplit(str(base_url))
    if (url.scheme not in {"http", "https"} or not url.netloc or url.username
            or url.password or url.query or url.fragment or url.path.rstrip("/") != "/v1"):
        raise ContinuationCapacityError("unsupported_continuation_tokenizer_origin")
    # Derive from the model origin, never allow a separate tokenizer destination.
    endpoint = urlunsplit((url.scheme, url.netloc, "/tokenize", "", ""))
    body = {"model": payload["model"], "messages": payload["messages"],
            "add_generation_prompt": True, "return_token_strs": False}
    extra = payload.get("extra_body") or {}
    for key in ("chat_template", "chat_template_kwargs", "add_generation_prompt", "continue_final_message", "add_special_tokens"):
        if key in extra:
            body[key] = extra[key]
        if key in payload:
            body[key] = payload[key]
    owned = client is None
    if owned:
        client = httpx.Client(trust_env=False, timeout=15.0, follow_redirects=False)
    try:
        response = client.post(endpoint, json=body, timeout=15.0, follow_redirects=False)
        if response.status_code != 200:
            raise ContinuationCapacityError("continuation_tokenizer_http_failure")
        data = response.json()
        count, served = data.get("count"), data.get("max_model_len")
        if type(count) is not int or count <= 0 or type(served) is not int or served <= 0:
            raise ContinuationCapacityError("invalid_continuation_tokenizer_count")
    except ContinuationCapacityError:
        raise
    except Exception:
        # Provider errors can contain prompt fragments: expose no response body.
        raise ContinuationCapacityError("continuation_tokenizer_unavailable") from None
    finally:
        if owned:
            client.close()
    limit = min(context_limit, served)
    available = limit - count
    if available < 1024:
        raise ContinuationCapacityError("insufficient_continuation_context")
    requested = payload[keys[0]]
    fitted = min(requested, available)
    result = {**payload, keys[0]: fitted}
    return result, {"kind": "research_continuation_capacity", "input_tokens": count,
                    "context_limit": limit, "requested_output_tokens": requested,
                    "effective_output_tokens": fitted}
