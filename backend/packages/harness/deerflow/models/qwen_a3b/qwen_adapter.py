"""Qwen transport compatibility only; no SP2 workflow or evidence changes."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Literal

from langchain_core.language_models.chat_models import generate_from_stream
from langchain_openai import ChatOpenAI

from deerflow.models.vllm_provider import VllmChatModel
from .outline_protocol import budget_description, describe_candidate_budget_tools, describe_outline_tools, describe_completed_material_reads, reuse_exact_evidence, validated_outline_receipt
from .continuation_capacity import clarify_supplement_identifiers, clarify_continuation_structure, fit_continuation
from .research_protocol import clarify_pre_research_delivery, clarify_saved_source_citations, clarify_supplement_delivery, discourage_pre_research_repetition
from .central_protocol import clarify_control_arguments
from .research_capacity import fit_research_request
from .outline_delivery_protocol import (
    bind_acceptance_revision_tools, bind_initial_research_registration, bind_missing_writer_repair,
    bind_returned_outline_evidence_action, bound_consolidation_evidence, clarify_outline_delivery,
    clarify_rejected_outline, current_outline_draft_ids, current_outline_material_ids, native_outline_task,
)
from .wire_protocol import preserve_unexecuted_arguments, stream_after_initialization, astream_after_initialization
from .compact_tool_protocol import compact_outline_request
from .writer_protocol import (
    clarify_writer_delivery, constrain_writer_protocol, decode_writer_tools,
    install_writer_citation_guard, normalize_writer_citations,
)
from .review_protocol import constrain_integration_review
from .outline_readiness_protocol import (
    bind_acceptance_evidence_revision, bind_consolidation_submission,
    bind_outline_delivery_ack, bind_outline_readiness,
    expand_acceptance_evidence_revision, expand_consolidation_submission, expand_outline_readiness,
)


def normalize_system_messages(messages):
    systems = [m for m in messages if m.get('role') == 'system']
    if len(systems) <= 1 and (not systems or messages[0].get('role') == 'system'):
        return messages
    if any(set(m) - {'role', 'content'} for m in systems):
        raise ValueError('unsupported_system_message_fields')
    contents = [m.get('content', '') for m in systems]
    if all(isinstance(c, str) for c in contents):
        content = '\n\n'.join(contents)
    else:
        content = []
        for c in contents:
            if isinstance(c, str):
                content.append({'type': 'text', 'text': c})
            elif isinstance(c, list):
                content.extend(c)
            else:
                raise ValueError('unsupported_system_content')
    return [{'role': 'system', 'content': content}] + [m for m in messages if m.get('role') != 'system']


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate_json_key')
        result[key] = value
    return result


def strict_json(text):
    def invalid_constant(value):
        raise ValueError('non_json_constant')
    return json.loads(text, object_pairs_hook=_unique_object, parse_constant=invalid_constant)


def _resolve(schema, root):
    seen = set()
    while isinstance(schema, dict) and '$ref' in schema:
        ref = schema['$ref']
        if ref in seen or not ref.startswith('#/'):
            return {}
        seen.add(ref)
        value = root
        try:
            for part in ref[2:].split('/'):
                value = value[part.replace('~1', '/').replace('~0', '~')]
        except (KeyError, TypeError):
            return {}
        schema = value
    return schema if isinstance(schema, dict) else {}


def _types(schema, root):
    schema = _resolve(schema, root)
    typ = schema.get('type')
    result = {typ} if isinstance(typ, str) else set(typ or [])
    for branch in schema.get('anyOf', []) + schema.get('oneOf', []):
        result |= _types(branch, root)
    return result


def normalize_argument(value, schema, root=None):
    """Decode only schema-declared containers. Leave bad/scalar inputs to validation."""
    root = schema if root is None else root
    schema = _resolve(schema, root)
    allowed = _types(schema, root)
    if isinstance(value, str) and 'string' not in allowed and allowed & {'array', 'object'}:
        try:
            decoded = strict_json(value)
        except (ValueError, TypeError):
            pass
        else:
            if ('array' in allowed and isinstance(decoded, list)) or ('object' in allowed and isinstance(decoded, dict)):
                value = decoded
    for branch in schema.get('anyOf', []) + schema.get('oneOf', []):
        types = _types(branch, root)
        if (isinstance(value, list) and 'array' in types) or (isinstance(value, dict) and 'object' in types):
            return normalize_argument(value, branch, root)
    if isinstance(value, dict) and 'object' in allowed:
        properties = schema.get('properties') or {}
        return {key: normalize_argument(item, properties[key], root) if key in properties else item for key, item in value.items()}
    if isinstance(value, list) and 'array' in allowed and isinstance(schema.get('items'), dict):
        return [normalize_argument(item, schema['items'], root) for item in value]
    return value


def _schemas(tools):
    result = {}
    for tool in tools or []:
        if isinstance(tool, dict):
            function = tool.get('function', {})
            if function.get('name') and isinstance(function.get('parameters'), dict):
                result[function['name']] = function['parameters']
    return result


def _outline_tools(tools):
    return bool({'report_submit_outline', 'report_register_research_request',
                 'report_patch_outline_budget'} & set(_schemas(tools)))


def _trace(record):
    """Metadata only: never log reasoning, answer text, or argument values."""
    folder = os.environ.get('QWEN_ADAPTER_TRACE_DIR')
    if not folder:
        return
    directory = Path(folder)
    directory.mkdir(parents=True, exist_ok=True)
    record = dict(time=time.time(), **record)
    with (directory / 'transport.jsonl').open('a') as stream:
        stream.write(json.dumps(record, ensure_ascii=False) + '\n')


def _response_shape(content, calls, *, has_reasoning_field=False):
    """Observe public answer/protocol shape without reading hidden reasoning."""
    return {
        'visible_content_type': type(content).__name__,
        'visible_text_chars': len(content) if isinstance(content, str) else 0 if content is None else None,
        'tool_call_count': len(calls) if isinstance(calls, list) else 0 if calls is None else None,
        'reasoning_field_present': has_reasoning_field,
    }


def _central_repair_tool(payload):
    """Select only one publicly rejected tool still allowed by inner gates."""
    messages = payload.get('messages') or []
    last = messages[-1] if messages else {}
    content = last.get('content')
    if last.get('role') != 'user' or not isinstance(content, str):
        return None
    lines = content.splitlines()
    if len(lines) < 2 or lines[0] != '[HOST CENTRAL TOOL ARGUMENT REPAIR]':
        return None
    try:
        diagnostic = strict_json(lines[1])
    except (ValueError, TypeError):
        return None
    names = diagnostic.get('failed_tool_names') if isinstance(diagnostic, dict) else None
    if not isinstance(names, list) or len(names) != 1 or not isinstance(names[0], str):
        return None
    name = names[0]
    return name if name.startswith('sp_') and name in _schemas(payload.get('tools')) else None


def normalize_result(result, tools, raw_calls=None):
    schemas = _schemas(tools)
    for generation in result.generations:
        message = generation.message
        calls = getattr(message, 'tool_calls', None) or []
        wire_calls = raw_calls if raw_calls is not None else message.additional_kwargs.get('tool_calls') or []
        raw_by_id = {call.get('id'): call for call in wire_calls if call.get('id')}
        invalid = list(message.invalid_tool_calls or [])
        normalized = []
        for call in calls:
            raw = raw_by_id.get(call.get('id'))
            if raw is not None:
                arguments = (raw.get('function') or {}).get('arguments')
                try:
                    args = strict_json(arguments)
                    if not isinstance(args, dict):
                        raise ValueError('arguments_must_be_an_object')
                except (ValueError, TypeError):
                    # AIMessageChunk uses partial JSON parsing. A parsed prefix
                    # is not an executed tool call: preserve the public wire
                    # arguments for the existing native invalid-call handling.
                    invalid.append({'name': call['name'], 'id': call.get('id'),
                        'args': arguments, 'type': 'invalid_tool_call',
                        'error': 'Tool arguments are not one complete strict JSON object.'})
                    _trace(dict(kind='incomplete_tool_arguments_rejected',
                                tool=call['name'], call_id=call.get('id')))
                    continue
            else:
                args = call['args']
            schema = schemas.get(call.get('name'))
            args = normalize_argument(args, schema) if schema else args
            normalized.append({**call, 'args': args})
            if args != call['args']:
                _trace(dict(kind='schema_container_decode', tool=call['name'], call_id=call.get('id'), before_types={k:type(v).__name__ for k,v in call['args'].items()}, after_types={k:type(v).__name__ for k,v in args.items()}))
        message.tool_calls = normalized
        message.invalid_tool_calls = invalid
    return result


def completed_stream_result(chunk, tools):
    if chunk is None:
        raise ValueError('No generations found in stream.')
    # Modern LangChain drops raw arguments when converting AIMessageChunk to
    # AIMessage. Inspect only its public tool chunks before that conversion.
    raw_calls = [{'id': call.get('id'), 'function': {'name': call.get('name'),
                  'arguments': call.get('args')}}
                 for call in getattr(chunk.message, 'tool_call_chunks', [])]
    result = generate_from_stream(iter([chunk]))
    return normalize_result(result, tools, raw_calls)


class QwenSPChatModel(VllmChatModel):
    # LangGraph's automatic streaming otherwise bypasses _agenerate and its
    # final validation. We still stream the provider inside _agenerate/_generate.
    disable_streaming: bool | Literal['tool_calling'] = 'tool_calling'
    # Explicit deployment setting, never forwarded as an OpenAI API parameter.
    report_continuation_context_limit: int | None = None
    tool_grammar_python: str | None = None

    def _get_request_payload(self, input_, *, stop=None, **kwargs):
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        payload = preserve_unexecuted_arguments(payload)
        payload['messages'] = normalize_system_messages(payload.get('messages', []))
        payload = bind_returned_outline_evidence_action(payload)
        outline = _outline_tools(payload.get('tools'))
        if outline:
            payload = clarify_outline_delivery(payload)
            initial = any(
                message.get('role') == 'user' and isinstance(message.get('content'), str)
                and '[HOST INITIAL OUTLINE REGISTRATION]' in message['content']
                for message in payload['messages']
            )
            payload['tools'] = describe_outline_tools(payload.get('tools') or [], initial=initial,
                                                      draft_ids=current_outline_draft_ids(payload))
            payload['tools'] = describe_candidate_budget_tools(payload['tools'], payload['messages'])
            payload = bind_acceptance_revision_tools(payload)
            payload['tools'] = describe_completed_material_reads(payload['tools'], payload['messages'],
                                                                  material_ids=current_outline_material_ids(payload))
            payload['messages'], reused = reuse_exact_evidence(payload['messages'])
            if reused:
                _trace(dict(kind='exact_evidence_reused', duplicate_result_count=reused))
            for tool in payload['tools']:
                function = tool.get('function') or {}
                if function.get('name') != 'report_submit_outline':
                    continue
                tree = (function.get('parameters') or {}).get('properties', {}).get('tree') or {}
                description = tree.get('properties', {}).get('nodes', {}).get('description', '')
                if not description.startswith('The unchanged host length contract accepts '):
                    task = native_outline_task(payload)
                    if task:
                        packet = task['context_refs']['report_packet']
                        contract = (packet.get('length') or {}).get('contract')
                        if contract:
                            description = budget_description({'length_contract': contract})
                if description.startswith('The unchanged host length contract accepts '):
                    payload['messages'].append({'role': 'user', 'content': (
                        '[HOST NATIVE BODY BUDGET] Complete the current allowed native Outline action. '
                        'This repeats the unchanged numeric contract, not a new allocation or planning stage. '
                        + description
                    )})
                break
            payload = clarify_rejected_outline(payload)
            payload = bind_initial_research_registration(payload)
        # An existing host correction may narrow this turn to one native
        # Outline action. Ask vLLM for that named function so structured
        # decoding enforces JSON syntax; never parse or execute raw markup.
        tools = payload.get('tools') or []
        name = ((tools[0].get('function') or {}).get('name') if len(tools) == 1 else None)
        correction = any(
            message.get('role') == 'user' and isinstance(message.get('content'), str)
            and message['content'].startswith(('[HOST MISSING OUTLINE SUBMISSION]', '[HOST TOOL ARGUMENT REPAIR]', '[HOST REQUIRED RESEARCH REGISTRATION]'))
            for message in payload.get('messages', [])
        )
        if (correction and name in {'report_submit_outline', 'report_register_research_request'}
                and payload.get('tool_choice') in (None, 'auto')):
            payload['tool_choice'] = {'type': 'function', 'function': {'name': name}}
            _trace(dict(kind='required_native_outline_tool', tool=name, tool_count=1))
        actionable_outline = outline and any(
            {'tree', 'questions', 'node_budgets'} & set(((tool.get('function') or {}).get('parameters') or {}).get('properties') or {})
            for tool in payload.get('tools') or [])
        if (actionable_outline and not validated_outline_receipt(payload.get('messages') or [])
                and payload.get('tool_choice') in (None, 'auto')):
            # Native acknowledgement removes these actionable Outline tools.
            # Evidence-only calls and tool-free delivery are untouched.
            payload['tool_choice'] = 'required'
        if actionable_outline:
            # One native registration can contain all questions and one
            # submission the complete tree. Avoid unbounded sibling calls;
            # the separate first evidence-selection batch is unchanged.
            payload['parallel_tool_calls'] = False
        # On the existing bounded Central correction, the model has already
        # chosen this public tool name. Named decoding enforces JSON syntax;
        # arguments are generated anew and go through native SP validation.
        repair_name = _central_repair_tool(payload)
        if repair_name and payload.get('tool_choice') in (None, 'auto'):
            payload['tool_choice'] = {'type': 'function', 'function': {'name': repair_name}}
            _trace(dict(kind='required_native_central_tool', tool=repair_name))
        names = set(_schemas(payload.get('tools')))
        if names and all(name.startswith('sp_') for name in names) and payload.get('tool_choice') in (None, 'auto'):
            # Central already has a native THINK action. Require native function
            # syntax while leaving the action and every argument to the model.
            payload['tool_choice'] = 'required'
            _trace(dict(kind='native_central_function_protocol', allowed_tools=sorted(names)))
        payload = clarify_control_arguments(payload)
        payload = clarify_pre_research_delivery(payload)
        payload = clarify_supplement_identifiers(payload)
        payload = clarify_saved_source_citations(payload)
        payload = clarify_supplement_delivery(payload)
        payload = discourage_pre_research_repetition(payload)
        payload = clarify_continuation_structure(payload)
        payload = bind_missing_writer_repair(payload)
        payload, capacity = fit_continuation(
            payload, context_limit=self.report_continuation_context_limit,
            base_url=self.openai_api_base, client=self.http_client,
        )
        if capacity:
            _trace(capacity)
        payload, capacity = fit_research_request(payload,
            context_limit=self.report_continuation_context_limit,
            base_url=self.openai_api_base, client=self.http_client, native_outline=outline)
        if capacity:
            _trace(capacity)
        if self.tool_grammar_python:
            payload = bound_consolidation_evidence(payload)
            payload = bind_consolidation_submission(payload)
            payload = bind_outline_readiness(payload)
            payload = bind_acceptance_evidence_revision(payload)
            payload = bind_outline_delivery_ack(payload)
        payload = compact_outline_request(payload, python=self.tool_grammar_python)
        payload = clarify_writer_delivery(payload)
        payload = constrain_writer_protocol(payload, python=self.tool_grammar_python)
        payload = constrain_integration_review(payload, python=self.tool_grammar_python)
        return payload

    def _create_chat_result(self, response, generation_info=None):
        raw = response if isinstance(response, dict) else response.model_dump()
        _trace(dict(kind='provider_response_shape', response_id=raw.get('id'), choices=[
            dict(finish_reason=choice.get('finish_reason'), **_response_shape(
                (choice.get('message') or {}).get('content'),
                (choice.get('message') or {}).get('tool_calls'),
                has_reasoning_field=any(key in (choice.get('message') or {}) for key in ('reasoning', 'reasoning_content')),
            )) for choice in raw.get('choices', [])
        ]))
        for choice in raw.get('choices', []):
            message = choice.get('message') or {}
            for call in message.get('tool_calls') or []:
                function = call.get('function') or {}
                arguments = function.get('arguments')
                try:
                    args = strict_json(arguments) if isinstance(arguments, str) else arguments
                except (ValueError, TypeError):
                    args = None
                _trace(dict(kind='provider_tool_shape', response_id=raw.get('id'), tool=function.get('name'), call_id=call.get('id'), argument_types={k:type(v).__name__ for k,v in args.items()} if isinstance(args, dict) else None))
        result = super()._create_chat_result(response, generation_info)
        _trace(dict(kind='parsed_response_shape', response_id=raw.get('id'), choices=[
            dict(invalid_tool_call_count=len(getattr(generation.message, 'invalid_tool_calls', None) or []), **_response_shape(
                generation.message.content,
                getattr(generation.message, 'tool_calls', None),
                has_reasoning_field=any(key in generation.message.additional_kwargs for key in ('reasoning', 'reasoning_content')),
            )) for generation in result.generations
        ]))
        _trace(dict(kind='response_usage', response_id=raw.get('id'), finish_reasons=[c.get('finish_reason') for c in raw.get('choices',[])], usage=raw.get('usage')))
        for generation, choice in zip(result.generations, raw.get('choices', [])):
            from langchain_core.outputs import ChatResult
            normalize_result(ChatResult(generations=[generation]), None,
                             (choice.get('message') or {}).get('tool_calls') or [])
        return result

    def _compact_outline_delivery(self, kwargs, messages):
        if self.tool_grammar_python and any(
            getattr(message, 'type', None) == 'system' and isinstance(message.content, str)
            and '<report-integrate-review-mode>' in message.content for message in messages
        ):
            return True
        return (self.tool_grammar_python and
                (bool({'report_submit_outline', 'report_patch_outline_budget'} & set(_schemas(kwargs.get('tools')))) or
                 ('write_file' in _schemas(kwargs.get('tools')) and any(
                     getattr(m, 'type', None) == 'system' and isinstance(m.content, str)
                     and '<report-writer-mode>' in m.content for m in messages))) and
                kwargs.get('tool_choice') != 'none')

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if self._compact_outline_delivery(kwargs, messages):
            # Hermes' incremental parser can drop the final argument brace.
            # Its full-response parser handles the complete compact envelope;
            # never infer missing bytes or accept its streamed JSON prefix.
            result = ChatOpenAI._generate(self, messages, stop=stop, run_manager=run_manager,
                                          **{**kwargs, 'stream': False})
            result = decode_writer_tools(result, messages, kwargs.get('tools'), strict_loads=strict_json)
            result = normalize_writer_citations(normalize_result(result, kwargs.get('tools')), messages)
            result = expand_consolidation_submission(result, messages)
            return expand_acceptance_evidence_revision(expand_outline_readiness(result, messages), messages)
        aggregate = None
        for chunk in self._stream(messages, stop=stop, run_manager=run_manager, **kwargs):
            aggregate = chunk if aggregate is None else aggregate + chunk
        return normalize_writer_citations(completed_stream_result(aggregate, kwargs.get('tools')), messages)

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        if self._compact_outline_delivery(kwargs, messages):
            result = await ChatOpenAI._agenerate(self, messages, stop=stop, run_manager=run_manager,
                                                **{**kwargs, 'stream': False})
            result = decode_writer_tools(result, messages, kwargs.get('tools'), strict_loads=strict_json)
            result = normalize_writer_citations(normalize_result(result, kwargs.get('tools')), messages)
            result = expand_consolidation_submission(result, messages)
            return expand_acceptance_evidence_revision(expand_outline_readiness(result, messages), messages)
        aggregate = None
        async for chunk in self._astream(messages, stop=stop, run_manager=run_manager, **kwargs):
            aggregate = chunk if aggregate is None else aggregate + chunk
        return normalize_writer_citations(completed_stream_result(aggregate, kwargs.get('tools')), messages)

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        yield from stream_after_initialization(
            lambda: ChatOpenAI._stream(self, messages, stop=stop, run_manager=run_manager,
                                      **{**kwargs, 'stream_usage': True}), self.openai_api_base)

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        async for chunk in astream_after_initialization(
                lambda: ChatOpenAI._astream(self, messages, stop=stop, run_manager=run_manager,
                                            **{**kwargs, 'stream_usage': True}), self.openai_api_base):
            yield chunk


from .native_dispatch_binding import install as _install_native_dispatch_binding
_install_native_dispatch_binding(QwenSPChatModel)
install_writer_citation_guard()
