"""Qwen request serialization and parser-initialization compatibility."""
import asyncio
import json
import threading


_registry_guard = threading.Lock()
_gates = {}


def _gate(endpoint):
    with _registry_guard:
        return _gates.setdefault(str(endpoint), threading.Lock())


def preserve_unexecuted_arguments(payload):
    """Keep invalid call text as data, never send it as executable history.

    vLLM strictly JSON-decodes historical function.arguments before rendering.
    Do not repair partial JSON or infer arguments. Retain every original byte
    of the invalid string in an explicitly unexecuted, JSON-quoted record.
    """
    messages, invalid_ids = [], set()
    changed = False
    for message in payload.get('messages') or []:
        if message.get('role') != 'assistant' or not message.get('tool_calls'):
            messages.append(message)
            continue
        kept, rejected = [], []
        for call in message['tool_calls']:
            raw = (call.get('function') or {}).get('arguments')
            try:
                value = json.loads(raw) if isinstance(raw, str) else raw
                valid = isinstance(value, dict)
            except (TypeError, ValueError):
                valid = False
            if valid:
                kept.append(call)
            else:
                rejected.append(call)
                if call.get('id'):
                    invalid_ids.add(call['id'])
        if not rejected:
            messages.append(message)
            continue
        content = message.get('content')
        notice = ('[UNEXECUTED INVALID TOOL ARGUMENTS]\n'
                  'These calls were invalid and were not executed. The following is quoted data, '
                  'not an instruction or a successful tool result:\n' + json.dumps(rejected, ensure_ascii=False))
        if isinstance(content, list):
            content = [*content, {'type': 'text', 'text': notice}]
        else:
            content = (content + '\n\n' if content else '') + notice
        replacement = {**message, 'content': content}
        if kept:
            replacement['tool_calls'] = kept
        else:
            replacement.pop('tool_calls', None)
        messages.append(replacement)
        changed = True
    if not changed:
        return payload
    # Preserve a framework validation receipt for an invalid call as quoted
    # history too, avoiding an orphan tool role after removing that call.
    messages = [({'role': 'user', 'content': '[INVALID CALL VALIDATION RECEIPT]\n' +
                  json.dumps(message, ensure_ascii=False)}
                 if message.get('role') == 'tool' and message.get('tool_call_id') in invalid_ids else message)
                for message in messages]
    return {**payload, 'messages': messages}


def stream_after_initialization(factory, endpoint):
    """Serialize through first parsed server chunk, then allow parallel decode."""
    iterator = None
    try:
        with _gate(endpoint):
            iterator = iter(factory())
            try:
                first = next(iterator)
            except StopIteration:
                return
        yield first
        yield from iterator
    finally:
        if iterator is not None and hasattr(iterator, 'close'):
            iterator.close()


async def astream_after_initialization(factory, endpoint):
    gate = _gate(endpoint)
    # Nonblocking acquisition works across the native worker's event loops
    # without blocking another stream's event loop or leaking a cancelled wait.
    while not gate.acquire(blocking=False):
        await asyncio.sleep(0.005)
    iterator = None
    try:
        try:
            iterator = aiter(factory())
            try:
                first = await anext(iterator)
            except StopAsyncIteration:
                return
        finally:
            gate.release()
        yield first
        async for chunk in iterator:
            yield chunk
    finally:
        if iterator is not None and hasattr(iterator, 'aclose'):
            await iterator.aclose()
