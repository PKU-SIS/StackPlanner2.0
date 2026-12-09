"""Compact Hermes function envelopes, retaining the declared argument schemas.

Compilation is CPU-only in an explicitly configured Python with xgrammar.
Nothing is installed into or changed in the running vLLM service.
"""
from copy import deepcopy
from functools import lru_cache
import json
import os
import subprocess


def _rebase_refs(value, prefix):
    if isinstance(value, list):
        return [_rebase_refs(item, prefix) for item in value]
    if isinstance(value, dict):
        return {key: prefix + item[1:] if key == '$ref' and isinstance(item, str)
                and item.startswith('#/') else _rebase_refs(item, prefix)
                for key, item in value.items()}
    return value


def envelope_schema(tools, choice):
    selected = (choice.get('function') or {}).get('name') if isinstance(choice, dict) else None
    functions = [tool['function'] for tool in tools if tool.get('type') == 'function'
                 and (not selected or tool['function']['name'] == selected)]
    if not functions:
        raise ValueError('Compact tool protocol has no allowed function')
    branches, definitions = [], {}
    for index, function in enumerate(functions):
        ref = '#/$defs/arguments_' + str(index)
        definitions['arguments_' + str(index)] = _rebase_refs(deepcopy(function['parameters']), ref)
        branches.append({'type': 'object', 'properties': {
            'name': {'const': function['name']}, 'arguments': {'$ref': ref}},
            'required': ['name', 'arguments'], 'additionalProperties': False})
    return {'oneOf': branches, '$defs': definitions}


COMPILER = r'''
import json, sys
import xgrammar as xgr
schema = json.load(sys.stdin)
body = xgr.Grammar.from_json_schema(schema, any_whitespace=True, max_whitespace_cnt=16)
begin = xgr.Grammar.from_ebnf('root ::= "<tool_call>"')
end = xgr.Grammar.from_ebnf('root ::= "</tool_call>"')
sys.stdout.write(str(xgr.Grammar.concat(begin, body, end)))
'''


@lru_cache(maxsize=128)
def _compile(python, schema_json):
    env = {**os.environ, 'CUDA_VISIBLE_DEVICES': '', 'PYTHONDONTWRITEBYTECODE': '1'}
    process = subprocess.run([python, '-B', '-c', COMPILER], input=schema_json,
        text=True, capture_output=True, env=env, timeout=60, check=False)
    if process.returncode or not process.stdout.strip():
        # No silent fallback to the protocol that exhausted the output budget.
        raise RuntimeError('CPU compact tool grammar compilation failed')
    return process.stdout


def compact_outline_request(payload, *, python):
    if not python:
        return payload
    tools = payload.get('tools') or []
    choice = payload.get('tool_choice')
    if (not any((tool.get('function') or {}).get('name') in {
            'report_submit_outline', 'report_patch_outline_budget', 'report_register_research_request'
            } for tool in tools)
            or not (choice == 'required' or isinstance(choice, dict))):
        return payload
    extra = dict(payload.get('extra_body') or {})
    if extra.get('structured_outputs') or payload.get('response_format'):
        raise ValueError('Conflicting structured output format on Outline tool request')
    schema = envelope_schema(tools, choice)
    extra['structured_outputs'] = {'grammar': _compile(python,
        json.dumps(schema, ensure_ascii=False))}
    # Auto activates the deployed Hermes parser. The grammar requires exactly
    # one of the same functions (or the originally named function), with its
    # original argument schema; the model still supplies every argument.
    return {**payload, 'extra_body': extra, 'tool_choice': 'auto'}
