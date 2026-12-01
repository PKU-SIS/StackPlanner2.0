"""Reserve Qwen research output inside the served context, retaining all input."""
from urllib.parse import urlsplit, urlunsplit

import httpx

from .continuation_capacity import ContinuationCapacityError, native_research_task


def fit_research_request(payload, *, context_limit, base_url, client=None, native_outline=False):
    task = native_research_task(payload)
    if context_limit is None or (not task and not native_outline) or (task and task['metadata'].get('report_output_continuation')):
        return payload, None
    if type(context_limit) is not int or context_limit < 1024:
        raise ContinuationCapacityError('invalid_research_context_limit')
    keys = [key for key in ('max_tokens', 'max_completion_tokens') if key in payload]
    if len(keys) != 1 or type(payload[keys[0]]) is not int or payload[keys[0]] <= 0:
        raise ContinuationCapacityError('invalid_research_output_reservation')
    url = urlsplit(str(base_url))
    if (url.scheme not in {'http', 'https'} or not url.netloc or url.username
            or url.password or url.query or url.fragment or url.path.rstrip('/') != '/v1'):
        raise ContinuationCapacityError('unsupported_research_tokenizer_origin')
    body = {'model': payload['model'], 'messages': payload['messages'],
            'add_generation_prompt': True, 'return_token_strs': False}
    if payload.get('tools'):
        body['tools'] = payload['tools']
    # These are the fields advertised by the retained server's TokenizeChatRequest.
    # Include the full tool catalog, even for a named/none choice: this may
    # conservatively overcount, but must not omit tool schema input tokens.
    extra = payload.get('extra_body') or {}
    for key in ('chat_template', 'chat_template_kwargs', 'add_generation_prompt',
                'continue_final_message', 'add_special_tokens'):
        if key in extra:
            body[key] = extra[key]
        if key in payload:
            body[key] = payload[key]
    owned = client is None
    if owned:
        client = httpx.Client(trust_env=False, timeout=15.0, follow_redirects=False)
    try:
        endpoint = urlunsplit((url.scheme, url.netloc, '/tokenize', '', ''))
        response = client.post(endpoint, json=body, timeout=15.0, follow_redirects=False)
        if response.status_code != 200:
            raise ContinuationCapacityError('research_tokenizer_http_failure')
        data = response.json()
        count, served = data.get('count'), data.get('max_model_len')
        if type(count) is not int or count <= 0 or type(served) is not int or served <= 0:
            raise ContinuationCapacityError('invalid_research_tokenizer_count')
    except ContinuationCapacityError:
        raise
    except Exception:
        raise ContinuationCapacityError('research_tokenizer_unavailable') from None
    finally:
        if owned:
            client.close()
    limit = min(context_limit, served)
    # Outline tool-choice templating differed by one token in the real failed
    # repair. Reserve 64 tokens for that provider framing difference; retain
    # every input byte and never raise the configured output/context limits.
    available = limit - count - (64 if native_outline else 0)
    if available < 1024:
        raise ContinuationCapacityError('insufficient_research_context')
    requested = payload[keys[0]]
    fitted = min(requested, available)
    return {**payload, keys[0]: fitted}, {
        'kind': 'outline_request_capacity' if native_outline else 'research_request_capacity', 'input_tokens': count,
        'context_limit': limit, 'requested_output_tokens': requested,
        'effective_output_tokens': fitted, 'tool_count': len(payload.get('tools') or []),
    }
