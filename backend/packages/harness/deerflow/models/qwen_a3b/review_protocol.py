"""Serialize the native fixed integration review for Qwen."""
import json
import os
import re
import subprocess
from functools import lru_cache

from .compact_tool_protocol import envelope_schema
from .outline_delivery_protocol import native_outline_task


def review_schema(packet):
    def obj(properties):
        return {'type': 'object', 'properties': properties,
                'required': list(properties), 'additionalProperties': False}

    def array(items):
        return {'type': 'array', 'items': items}

    text = {'type': 'string', 'minLength': 1}
    variants = []
    for status, outcome in [('ready', 'deliver'), ('issues', 'revise')]:
        findings = array(obj({
            'kind': {'type': 'string', 'enum': ['coverage', 'evidence', 'consistency',
                                               'duplication', 'structure', 'other']},
            'severity': {'type': 'string', 'enum': ['advisory'] if status == 'ready' else ['blocking', 'advisory']},
            'node_ids': array(text), 'draft_ids': array(text), 'message': text,
        }))
        review = obj({
            'status': {'const': status}, 'outcome': {'const': outcome},
            'findings': findings, 'covered_requirement_ids': array(text), 'edits': {'const': []},
        })
        variants.append(obj({
            'summary': text, 'artifact_type': {'const': 'integration_review'},
            'artifact_content': obj({
                'inputs_digest': {'const': packet['inputs_digest']},
                'reviewed_candidate_sha256': {'const': packet['candidate_sha256']},
                'review': review,
            }),
            'artifact_metadata': obj({
                'artifact_type': {'const': 'integration_review'},
                'report_task': {'const': 'integrate_review'}, 'status': {'const': status},
            }),
        }))
    return {'oneOf': variants}


COMPILER = r"""
import json, sys
import xgrammar as xgr

value = json.load(sys.stdin)
def from_schema(schema):
    return xgr.Grammar.from_json_schema(schema, any_whitespace=True, max_whitespace_cnt=16)

result = from_schema(value['review'])
if value['tools']:
    tool = xgr.Grammar.concat(
        xgr.Grammar.from_ebnf('root ::= "<tool_call>"'),
        from_schema(value['tools']),
        xgr.Grammar.from_ebnf('root ::= "</tool_call>"'),
    )
    result = xgr.Grammar.union(tool, result)
sys.stdout.write(str(result))
"""


@lru_cache(maxsize=32)
def compile_review(python, schemas):
    result = subprocess.run([python, '-B', '-c', COMPILER], input=schemas, text=True,
        capture_output=True, env={**os.environ, 'CUDA_VISIBLE_DEVICES': '',
                                  'PYTHONDONTWRITEBYTECODE': '1'}, timeout=60)
    if result.returncode or not result.stdout.strip():
        raise RuntimeError('Qwen review grammar compilation failed')
    return result.stdout


def constrain_integration_review(payload, *, python):
    task = native_outline_task(payload, integration_review=True)
    if not python or not task or task['metadata'].get('report_acceptance_origin') != 'harness':
        return payload
    packet = task['context_refs']['report_packet']
    candidate = packet.get('candidate') or {}
    if any(not isinstance(packet.get(key), str) or not re.fullmatch(r'[0-9a-f]{64}', packet[key])
           for key in ('candidate_sha256', 'inputs_digest')):
        return payload
    if (candidate.get('sha256') != packet['candidate_sha256']
            or candidate.get('inputs_digest') != packet['inputs_digest']):
        return payload
    tools = payload.get('tools') or []
    extra = dict(payload.get('extra_body') or {})
    if extra.get('structured_outputs') or payload.get('response_format'):
        raise ValueError('Conflicting output constraints for native integration review')
    choice = payload.get('tool_choice', 'auto')
    if choice not in ('auto', 'none', None):
        return payload
    schemas = {'review': review_schema(packet),
               'tools': envelope_schema(tools, 'required') if tools and choice != 'none' else None}
    extra['structured_outputs'] = {'grammar': compile_review(python, json.dumps(schemas, ensure_ascii=False))}
    note = (
        '[HOST INTEGRATION REVIEW FORMAT]\n'
        'Review the complete current candidate under the native criteria. If a specific finding needs a saved '
        'source checked, use the original read tools. Return one JSON object with summary, artifact_type, '
        'artifact_content and artifact_metadata. Put inputs_digest, reviewed_candidate_sha256 and review '
        'inside the artifact_content object. Set artifact_metadata.report_task to integrate_review. '
        'Write the actual findings yourself and use the native deliver or revise decision.'
    )
    sources = candidate.get('source_table')
    if isinstance(sources, list):
        registered = sorted({source['source_id'] for source in sources
                             if isinstance(source, dict) and isinstance(source.get('source_id'), str)})
        note += (
            '\nCurrent candidate source_table IDs: ' + json.dumps(registered, ensure_ascii=False)
            + '. Check registration against this table and the current citation map before reporting '
            'a missing source. Re-evaluate earlier findings against this candidate. A registered '
            'source can still be inadequate for the associated claim; assess evidence support separately.'
        )
    messages = list(payload['messages'])
    previous = packet.get('current_review')
    if (isinstance(previous, dict)
            and previous.get('candidate_sha256') != packet['candidate_sha256']):
        # The superseded finding remains on the ledger. Avoid presenting it
        # as current review state for a different candidate in the Qwen request.
        begin, end = '<sp-subagent-task>', '</sp-subagent-task>'
        for index, message in enumerate(messages):
            content = message.get('content')
            if message.get('role') != 'user' or not isinstance(content, str):
                continue
            prefix, marker, tail = content.partition(begin)
            body, closing, suffix = tail.partition(end)
            if not marker or not closing:
                continue
            try:
                parsed = json.loads(body)
            except ValueError:
                continue
            if parsed == task:
                packet['current_review'] = None
                messages[index] = {**message, 'content':
                    prefix + begin + '\n' + json.dumps(task, ensure_ascii=False) + '\n' + end + suffix}
                break
    return {**payload, 'extra_body': extra, 'messages': [*messages, {'role': 'user', 'content': note}]}
