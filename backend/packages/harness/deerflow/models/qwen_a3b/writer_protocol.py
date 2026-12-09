"""Bind Qwen to the native Writer's exact path and existing save/return contract."""
from copy import deepcopy
import json
import os
import re
import subprocess
import uuid
from functools import lru_cache

from .compact_tool_protocol import envelope_schema
from deerflow.sp.report.citations import CITATION_RE

_SPACED_SOURCE = re.compile(r'(?<!\\)(?P<escape>\\?)\[[ \t]*(?P<source>S[0-9]+)[ \t]*(?P=escape)\]')


def paragraph_sizes(target):
    count = max(1, (target + 399) // 400)
    base, extra = divmod(target, count)
    return [base + (index < extra) for index in range(count)]


def native_writer_task(payload):
    if not any(m.get('role') == 'system' and isinstance(m.get('content'), str)
               and '<report-writer-mode>' in m['content'] for m in payload.get('messages') or []):
        return None
    for message in payload.get('messages') or []:
        text = message.get('content')
        if message.get('role') != 'user' or not isinstance(text, str):
            continue
        text = text.strip()
        begin, end = '--- BEGIN USER INPUT ---', '--- END USER INPUT ---'
        if text.startswith(begin) and text.endswith(end):
            text = text[len(begin):-len(end)].strip()
        marker = '<sp-subagent-task>'
        if not text.startswith(marker):
            continue
        try:
            task, used = json.JSONDecoder().raw_decode(text[len(marker):].lstrip())
        except (ValueError, TypeError):
            continue
        if not text[len(marker):].lstrip()[used:].lstrip().startswith('</sp-subagent-task>'):
            continue
        meta = task.get('metadata') or {}
        packet = (task.get('context_refs') or {}).get('report_packet') or {}
        path = meta.get('report_draft_path')
        if (task.get('subagent_type') in ('reporter', 'writer') and meta.get('report_role') == 'writer'
                and meta.get('report_id') and meta.get('report_node_id')
                and isinstance(path, str) and path == packet.get('draft_path')):
            return task
    return None


def normalize_writer_citations(result, messages):
    """Canonicalize assigned markers and flag out-of-packet IDs for the save guard."""
    from langchain_core.messages import convert_to_openai_messages

    task = native_writer_task({'messages': convert_to_openai_messages(messages)})
    if not task:
        return result
    path = task['metadata']['report_draft_path']
    evidence = task['context_refs']['report_packet'].get('evidence')
    if not isinstance(evidence, list):
        return result
    sources = {item.get('source_id') for item in evidence
               if isinstance(item, dict) and isinstance(item.get('source_id'), str)}

    def canonical(match):
        source = match['source']
        if source not in sources:
            return match[0]
        escape = match['escape']
        return f'{escape}[{source}{escape}]'

    for generation in result.generations:
        message = generation.message
        rejected = {}
        for call in message.tool_calls:
            args = call['args']
            if (call['name'] == 'write_file' and args.get('path') == path
                    and isinstance(args.get('content'), str)):
                content = _SPACED_SOURCE.sub(canonical, args['content'])
                call['args'] = {**args, 'content': content}
                cited = {match['source_id'] for match in CITATION_RE.finditer(content)}
                cited.update(match['source'] for match in _SPACED_SOURCE.finditer(content))
                if cited - sources:
                    rejected[call['id']] = sorted(cited - sources)
        if rejected:
            message.response_metadata['qwen_writer_citation_rejections'] = rejected
    return result


def install_writer_citation_guard():
    """Return normal write_file feedback before a rejected Qwen draft is saved."""
    from langchain_core.messages import AIMessage, ToolMessage
    from deerflow.sp.report.writer_length import ReportWriterLengthMiddleware

    native_check = ReportWriterLengthMiddleware._check_submission
    if getattr(native_check, '_qwen_writer_citation_guard', False):
        return

    def check(self, request):
        call = request.tool_call
        if call.get('name') == 'write_file':
            latest = next((m for m in reversed(request.state.get('messages', []))
                           if isinstance(m, AIMessage)), None)
            rejected = latest.response_metadata.get('qwen_writer_citation_rejections', {}) if latest else {}
            if call['id'] in rejected:
                return ToolMessage(name='write_file', tool_call_id=call['id'], status='error',
                    content=json.dumps({
                        'error': 'citation_outside_writer_evidence',
                        'source_ids': rejected[call['id']],
                        'instruction': (
                            '草稿未保存。请按本章证据包重新核实这些引用。'
                            '只有在所分配的原文确实支持该论断时才引用对应编号。'
                            '删去无依据的事实，或把可成立的推断明确表述为推断。'
                            '修正后用同一路径提交完整正文。必需证据仍缺时使用原生 node_feedback。'
                        ),
                    }, ensure_ascii=False))
        return native_check(self, request)

    check._qwen_writer_citation_guard = True
    ReportWriterLengthMiddleware._check_submission = check


def _saved_assigned_file(messages, path):
    calls = {}
    for message in messages:
        if message.get('role') == 'assistant':
            for call in message.get('tool_calls') or []:
                function = call.get('function') or {}
                if function.get('name') != 'write_file':
                    continue
                try:
                    args = json.loads(function.get('arguments', ''))
                except (ValueError, TypeError):
                    continue
                if isinstance(args, dict) and args.get('path') == path:
                    calls[call.get('id')] = args
        elif (message.get('role') == 'tool' and message.get('tool_call_id') in calls
                and message.get('content') == 'OK'):
            return True
    return False


def clarify_writer_delivery(payload):
    task = native_writer_task(payload)
    if task is None:
        return payload
    path = task['metadata']['report_draft_path']
    node = task['metadata']['report_node_id']
    packet = task['context_refs']['report_packet']
    title = (packet.get('node') or {}).get('title')
    budget = (packet.get('length') or {}).get('generation') or (packet.get('length') or {}).get('node') or {}
    card = packet.get('task_card') or {}
    tasks = [item for item in card.get('tasks') or [] if isinstance(item, str) and item.strip()]
    budget_note = ''
    if type(budget.get('target_words')) is int and type(budget.get('max_words')) is int:
        budget_note = ('本章正文目标约 ' + str(budget['target_words']) + ' 字，上限 ' +
                       str(budget['max_words']) + ' 字。中文按可见汉字及全角标点逐字估算，非英文词数或 token。')
        sizes = paragraph_sizes(budget['target_words'])
        budget_note += ('把原任务的论证排成 ' + str(len(sizes)) + ' 个自然段，每段约 ' + str(sizes[0]) +
                        ' 字，段间空一行；段内用完整句子和中文引号，不加标题或列表。')
    tools = deepcopy(payload.get('tools') or [])
    readable = [item.get('path') for item in packet.get('evidence') or [] if isinstance(item, dict)]
    readable += [item.get('path') for item in packet.get('inputs') or [] if isinstance(item, dict)]
    readable += [(packet.get('request') or {}).get('path'), (packet.get('prior_draft') or {}).get('path')]
    readable = list(dict.fromkeys(path for path in [*readable, path] if isinstance(path, str) and path))
    for tool in tools:
        function = tool.get('function') or {}
        if function.get('name') == 'read_file':
            properties = (function.get('parameters') or {}).get('properties') or {}
            if 'path' in properties:
                properties['path'] = {**properties['path'], 'enum': readable}
        if function.get('name') == 'write_file':
            properties = (function.get('parameters') or {}).get('properties') or {}
            if 'path' in properties:
                properties['path'] = {**properties['path'], 'enum': [path]}
            if 'content' in properties:
                # Enforce the existing body-only contract during generation.
                # A target of N words needs at least N visible/string characters;
                # this necessary bound does not replace the native word counter.
                if type(budget.get('target_words')) is int:
                    properties['content']['minLength'] = budget['target_words']
                properties['content']['description'] = (
                    '完整章节正文，从实质论述开始；不要重写节点标题 ' + str(title) + '。' + budget_note +
                    '逐项展开任务卡的必需论点，解释机制、证据和适用条件，不能只交论点摘要。'
                    '事实段使用材料原编号 [S数字] 引用，不能照抄原文的 [1] 等编号或整篇材料。'
                    '只写当前节点正文，不写最终交付 JSON。')
    saved = _saved_assigned_file(payload.get('messages') or [], path)
    rule = ('[HOST WRITER FILE DELIVERY]\n'
        '当前节点为 ' + node + '；唯一草稿路径为 ' + path + '。路径逐字使用，不能替换目录或猜测文件名。'
        '先读取原任务指定证据，再写完整正文；不能重复节点标题 ' + str(title) + '，正文从实质段落开始。'
        '预算、证据要求与原生验收保持原值。工具返回 Error 不是写入成功；write_file 返回 OK 后，'
        '按原任务立即返回 node_draft JSON envelope，artifact_content=null，artifact_metadata 原样包含 '
        'node_id、draft_path、completion_status。不要为了交付 envelope 再写同一文件。'
        '真实无法成文时仍走原生 node_feedback，不得假称已保存或已完成。')
    if budget_note:
        rule += ('\n' + budget_note + '“简洁”表示删去重复和题外内容，仍须写足本章所需的完整分析。'
                 '写前按必需论点分配已有目标；各论点要解释为什么、证据说明了什么、在什么条件下成立，'
                 '不能只把任务卡复述成一个摘要段落。不要照抄材料整篇或跨章展开；不能用无据事实或重复句子凑字。')
        if tasks:
            rule += ('\n原任务卡的 ' + str(len(tasks)) + ' 个必需论点如下；已有目标平均到每项约 ' +
                     str(round(budget['target_words'] / len(tasks))) +
                     ' 字，仅帮助分配现有篇幅，可按论点重要性调配，不是新增论点或独立硬下限：\n' +
                     '\n'.join(str(i) + '. ' + item for i, item in enumerate(tasks, 1)))
    source_ids = list(dict.fromkeys(item.get('source_id') for item in packet.get('evidence') or []
                                   if isinstance(item, dict) and item.get('source_id')))
    if source_ids:
        rule += ('\n使用当前证据包的原生引用编号：' + ', '.join('[' + sid + ']' for sid in source_ids) +
                 '。先读取对应材料，事实与证据就近引用；原文内部引用编号不是本报告编号，不能原样搬用。')
    elif packet.get('evidence') == []:
        rule += '\n本章未分配来源编号。只写可由任务上下文支持的归纳与明确标注的推断。必需证据不足时使用原生 node_feedback。'
    messages = list(payload.get('messages') or [])
    messages.append({'role': 'user', 'content': rule + ('\n当前已有该指定路径的真实 OK 回执；本次只交付原生 envelope。' if saved else '')})
    changed = {**payload, 'messages': messages, 'tools': tools}
    if saved:
        # This is the original Writer prompt's next action after a successful
        # save, not draft acceptance. Native host validation still reads the
        # file, checks its title/citations/budget, and may reject or repair it.
        changed.pop('tools', None)
        changed['tool_choice'] = 'none'
        changed.pop('parallel_tool_calls', None)
    return changed


def completion_schema(task, *, saved):
    metadata = {'type': 'object', 'properties': {
        'node_id': {'const': task['metadata']['report_node_id']},
        'draft_path': {'const': task['metadata']['report_draft_path']},
        'completion_status': {'enum': ['complete', 'partial', 'blocked'] if saved else ['partial', 'blocked']},
        'node_feedback': {'type': 'array', 'items': {'type': 'object'}}},
        'required': ['node_id', 'draft_path', 'completion_status']}
    if not saved:
        metadata['required'].append('node_feedback')
        metadata['properties']['node_feedback']['minItems'] = 1
    return {'type': 'object', 'properties': {'summary': {'type': 'string'},
        'artifact_type': {'const': 'node_draft'}, 'artifact_content': {'type': 'null'},
        'artifact_metadata': metadata}, 'required': ['summary', 'artifact_type', 'artifact_content', 'artifact_metadata'],
        'additionalProperties': False}


COMPILER = r'''
import json,sys,xgrammar as xgr
value=json.load(sys.stdin)
writer_sizes=None
if value['tools']:
    for branch in value['tools']['oneOf']:
        if branch['properties']['name'].get('const') != 'write_file':
            continue
        ref=branch['properties']['arguments']['$ref'].rsplit('/',1)[1]
        content=value['tools']['$defs'][ref]['properties']['content']
        minimum=max(1,content.pop('minLength',1))
        count=max(1,(minimum+399)//400)
        base,extra=divmod(minimum,count)
        writer_sizes=[base+(i<extra) for i in range(count)]
        content['const']='__QWEN_NATIVE_BODY_STRING__'
def body(schema):
    return xgr.Grammar.from_json_schema(schema, any_whitespace=True, max_whitespace_cnt=16)
completion=body(value['completion'])
if value['tools']:
    tool_body=str(body(value['tools']))
    marker='"\\\"__QWEN_NATIVE_BODY_STRING__\\\""'
    if tool_body.count(marker)!=1:
        raise RuntimeError('Writer body grammar binding is ambiguous')
    tool_body=tool_body.replace(marker,'qwen_writer_body')
    # Use the same inexpensive negative character class as XGrammar's native
    # minLength strings. General regex/escape alternatives caused ~0.45 s per
    # mask; plain paragraph text keeps this at the native decoding cost.
    rules=[r'qwen_writer_char ::= [^\0-\x1f\"\\]',
           r'qwen_writer_first ::= [^#\0-\x20\"\\]']
    parts=[]
    for index,size in enumerate(writer_sizes):
        name='qwen_writer_paragraph_'+str(index)
        # A finite paragraph range prevents the model from remaining forever
        # in its first paragraph when the complete envelope needs more parts.
        # Leave room for citation/Markdown syntax; native word limits still
        # determine acceptance, and no generated text is cut or edited.
        maximum=size+max(16,(size+9)//10)
        rules.append(name+' ::= qwen_writer_first qwen_writer_char{'+str(max(0,size-1))+','+str(maximum-1)+'}')
        if parts:
            parts.append(r'"\\n\\n"')
        parts.append(name)
    rules.append(r'qwen_writer_body ::= "\"" '+ ' '.join(parts)+r' "\""')
    tool_body=xgr.Grammar.from_ebnf(tool_body+'\n'+'\n'.join(rules))
    tool=xgr.Grammar.concat(xgr.Grammar.from_ebnf('root ::= "<tool_call>"'),
        tool_body,xgr.Grammar.from_ebnf('root ::= "</tool_call>"'))
    completion=xgr.Grammar.union(tool,completion)
sys.stdout.write(str(completion))
'''


@lru_cache(maxsize=64)
def _compile(python, value):
    result = subprocess.run([python, '-B', '-c', COMPILER], input=value, text=True,
        capture_output=True, timeout=60, env={**os.environ, 'CUDA_VISIBLE_DEVICES': '',
            'PYTHONDONTWRITEBYTECODE': '1'})
    if result.returncode or not result.stdout.strip():
        raise RuntimeError('CPU Writer tool grammar compilation failed')
    return result.stdout


def constrain_writer_protocol(payload, *, python):
    task = native_writer_task(payload)
    if task is None or not python:
        return payload
    extra = dict(payload.get('extra_body') or {})
    if extra.get('structured_outputs') or payload.get('response_format'):
        raise ValueError('Conflicting Writer output constraints')
    tools = payload.get('tools') or []
    saved = _saved_assigned_file(payload.get('messages') or [], task['metadata']['report_draft_path'])
    schemas = envelope_schema(tools, 'required') if tools else None
    extra['structured_outputs'] = {'grammar': _compile(python, json.dumps({
        'completion': completion_schema(task, saved=saved), 'tools': schemas}, ensure_ascii=False))}
    # Keep tool definitions in the model template, but bypass Hermes server
    # parsing: its constructor mutates a shared fast tokenizer and races with
    # concurrent prompt encoding (observed "Already borrowed" HTTP 500).
    extra['skip_special_tokens'] = False
    return {**payload, 'extra_body': extra, 'tool_choice': 'none'}


def decode_writer_tools(result, messages, tools, *, strict_loads):
    """Decode only an entire constrained Writer envelope, then retain native tools.

    Never scan prose, source text, or nested JSON strings for callable markup.
    No file is written here; the unchanged native tool dispatcher owns execution.
    """
    from langchain_core.messages import convert_to_openai_messages
    from jsonschema import Draft202012Validator, ValidationError
    task = native_writer_task({'messages': convert_to_openai_messages(messages)})
    if task is None or not tools:
        return result
    functions = {tool['function']['name']: tool['function'] for tool in tools
                 if tool.get('type') == 'function'}
    for generation in result.generations:
        message = generation.message
        text = message.content
        if not isinstance(text, str) or not text.strip().startswith('<tool_call>'):
            continue
        text = text.strip()
        try:
            if not text.endswith('</tool_call>'):
                raise ValueError('Incomplete Writer tool envelope')
            value = strict_loads(text[len('<tool_call>'):-len('</tool_call>')])
            if not isinstance(value, dict) or set(value) != {'name', 'arguments'}:
                raise ValueError('Invalid Writer tool envelope')
            name, arguments = value['name'], value['arguments']
            if name not in functions or not isinstance(arguments, dict):
                raise ValueError('Undeclared Writer tool')
            Draft202012Validator(functions[name]['parameters']).validate(arguments)
            if name == 'write_file' and arguments.get('path') != task['metadata']['report_draft_path']:
                raise ValueError('Writer tool path differs from native assignment')
        except (ValueError, TypeError, KeyError, ValidationError) as error:
            message.invalid_tool_calls = [*(message.invalid_tool_calls or []), {
                'type': 'invalid_tool_call', 'name': None, 'args': text,
                'id': 'qwen-writer-invalid-' + uuid.uuid4().hex,
                'error': 'Strict Writer wire validation failed: ' + type(error).__name__}]
            message.content = ''
            continue
        message.tool_calls = [*(message.tool_calls or []), {'type': 'tool_call',
            'name': name, 'args': arguments, 'id': 'qwen-writer-' + uuid.uuid4().hex}]
        message.content = ''
        message.response_metadata = {**message.response_metadata,
            'qwen_wire_finish_reason': message.response_metadata.get('finish_reason'),
            'finish_reason': (message.response_metadata.get('finish_reason')
                if message.response_metadata.get('finish_reason') in ('length', 'max_tokens') else 'tool_calls')}
    return result
