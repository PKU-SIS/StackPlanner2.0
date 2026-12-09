"""Expose native StackPlanner control rules on Qwen requests."""
from copy import deepcopy
import json
import re


def bind_memory_target_schema(payload):
    contexts = [message.get('content') for message in payload.get('messages') or []
                if message.get('role') == 'user' and message.get('name') == 'sp_task_memory_context']
    if not contexts or not isinstance(contexts[-1], str):
        return payload
    context = contexts[-1].strip()
    if not context.startswith('<sp-task-context>') or not context.endswith('</sp-task-context>'):
        return payload
    eligible = set()
    for line in context.splitlines():
        match = re.fullmatch(r'- id=(\S+) \(([^\n]*)\): .*', line)
        if not match:
            continue
        fields = match[2].split(', ')
        if fields[0] in {'user_request', 'feedback'} or any(
                field in {'actor=human', 'priority=critical', 'status=pinned'} for field in fields):
            continue
        eligible.add(match[1])
    tools = deepcopy(payload.get('tools') or [])
    changed = False
    for tool in tools:
        function = tool.get('function') or {}
        if function.get('name') not in {'sp_reflect', 'sp_revise'}:
            continue
        target = (function.get('parameters') or {}).get('properties', {}).get('target_entry_ids')
        if not isinstance(target, dict):
            continue
        branches = target.get('anyOf') or [target]
        for branch in branches:
            if branch.get('type') != 'array':
                continue
            if eligible:
                branch['items'] = {'type': 'string', 'enum': sorted(eligible)}
                branch['maxItems'] = len(eligible)
            else:
                branch['maxItems'] = 0
            changed = True
        target['description'] = (
            'Optional exact model-memory IDs proven wrong by this diagnosis. '
            'Do not select every candidate. Human requests and feedback cannot be backtracked. '
            'Omit this field or use null if no specific model-memory entry is proven invalid. '
            + target.get('description', '')
        )
    return {**payload, 'tools': tools} if changed else payload


def clarify_control_arguments(payload):
    names = [(tool.get('function') or {}).get('name', '') for tool in payload.get('tools') or []]
    if not names or not all(name.startswith('sp_') for name in names):
        return payload
    rule = (
        '[HOST CONTROL ARGUMENT CONTRACT]\n'
        '当前输出下一步 SP 控制动作。参数只描述该动作所需的信息。'
        'sp_reflect.task 应写需要诊断的具体错误，而不是复制整个用户问题或伪装成新的委派。'
        'target_entry_ids 表示已经证实错误、要立即回退的记忆条目，不是输入文件、参考资料、'
        '动作历史或待处理任务清单。只有明确指出某条模型记忆错误时才填写其原始 ID；'
        '没有已证实错误的条目时，省略这个可选字段或填 null。'
        '不要为了反思一个工具错误而回退全部记忆。不得回退人类的 user_request、feedback、'
        'critical 或 pinned 条目。ID 必须逐字来自宿主提供的当前有效记忆；'
        '不得把文件路径、artifact ID、action ID 当作记忆 ID，不得补写、拼接或重复 ID。'
        '以上重申现有工具规则，宿主原有动作与验收仍然有效。'
    )
    contexts = [message for message in payload.get('messages') or []
                if message.get('role') == 'user' and message.get('name') == 'sp_report_context']
    if contexts:
        rule += (
            '\n[HOST REPORT DISPATCH CONTRACT]\n'
            '这是报告模式。每次只根据最新 sp-report-context 判断下一步，历史调用不能替代当前状态。'
            '正文 Writer 和固定审查由宿主账本流水线执行；Central 不得直接委派 reporter/writer，'
            '也不得自行委派 integrate_review。Outline 需要修改时只委派一次，'
            '不能与依赖它的研究或写作调用放在同一批次，不能重复委派多个相同 Outline。'
            '补研的每一轮按宿主指定的 open 缺口合并委派一个 researcher，'
            'metadata.report_gap_ids 逐字列出本轮选择的全部缺口 ID；不要按节点拆成多个重复检索任务。'
            '不得向 awaiting_outline、in_flight、awaiting_user 或已关闭的缺口再派研究。'
            '技术失败后重新显示 open 也不是自动重派授权，要先让 Outline 查看失败观察并作判断。'
            '本轮应研究的缺口尚未返回前，不得先让 Outline 判断充分性；'
            '返回后只委派一次 Outline，统一判断全部 awaiting_outline 结果及技术失败，'
            '已有大纲时委派 Outline 使用 metadata.report_task="revise"，沿用当前报告和准确的上下文引用。'
            '工具回执 error_recoverable 表示刚才动作没有完成，不能原样重复被拒绝的批次。'
            '当前 tree_version 大于 0 表示已有宿主接受的大纲版本，不能把更早的拒绝回执当作当前大纲仍未提交。'
            '内部格式、预算参数或工具调用错误由现有修复流程处理，不要求用户批准或确认内部实现。'
            'sp_ask_human 仅用于确实缺少用户才能提供的信息或原生要求的用户决策，'
            '不能因为历史错误而放弃当前可执行的研究。'
            '这些限制重申现有报告调度规则，不能跳过固定补研或放宽完成条件。'
        )
    messages = list(payload.get('messages') or [])
    for index, message in enumerate(messages):
        if message.get('role') == 'system' and isinstance(message.get('content'), str):
            messages[index] = {**message, 'content': message['content'] + '\n\n' + rule}
            break
    else:
        messages.insert(0, {'role': 'system', 'content': rule})
    result = {**payload, 'messages': messages}
    if contexts:
        # Report control calls are sequential. The existing single Researcher
        # assignment can cover all selected gaps; Writer concurrency is owned
        # by the untouched native pipeline, not sibling Central tool calls.
        result['parallel_tool_calls'] = False
        tools = deepcopy(payload['tools'])
        blocked = {}
        for message in payload.get('messages') or []:
            if message.get('role') == 'user' and message.get('name') == 'qwen_native_dispatch_constraints':
                try:
                    blocked = json.loads(message['content']).get('blocked_delegate_roles') or {}
                except (ValueError, TypeError, KeyError):
                    blocked = {}
        for tool in tools:
            function = tool.get('function') or {}
            if function.get('name') != 'sp_delegate':
                continue
            target = (function.get('parameters') or {}).get('properties', {}).get('target_agent')
            if isinstance(target, dict) and isinstance(target.get('enum'), list):
                target['enum'] = [name for name in target['enum'] if name not in {'writer', 'reporter'} and name not in blocked]
            function['description'] = (
                'In active report mode, delegate one native report phase per decision. '
                'Use the latest sp-report-context; do not repeat a rejected or historical batch. '
                'Writer/reporter are managed by the native ledger pipeline. '
                + function.get('description', '')
            )
        result['tools'] = tools
        content = contexts[-1].get('content')
        begin, end = '<sp-report-context>', '</sp-report-context>'
        if isinstance(content, str) and content.strip().startswith(begin) and content.strip().endswith(end):
            try:
                report = json.loads(content.strip()[len(begin):-len(end)]).get('report')
            except (ValueError, TypeError):
                report = None
            if isinstance(report, dict):
                # Express the native open-gap prerequisite in the wire schema.
                # Do not choose an assignment or synthesize its arguments.
                gaps = report.get('gaps') or []
                tree_version = int(report.get('tree_version') or 0)
                open_ids = sorted({gap['gap_id'] for gap in gaps
                                   if isinstance(gap, dict) and gap.get('status') == 'open'
                                   and isinstance(gap.get('gap_id'), str)})
                initial_outline_pending = (report.get('tree_version') == 0
                                           and bool(open_ids)
                                           and (report.get('length_contract') or {}).get('compact_outline') is True)
                review_returned_research = (
                    tree_version > 0
                    and report.get('status') == 'active'
                    and bool(gaps)
                    and all(isinstance(gap, dict) and gap.get('next_action') == 'delegate_outline' for gap in gaps)
                    and not report.get('research_actions_in_flight')
                    and not report.get('unapplied_input_ids')
                    and 'outline' not in blocked
                )
                dispatch_fixed_supplement = (
                    tree_version > 0 and report.get('status') == 'active'
                    and (report.get('length_contract') or {}).get('compact_outline') is True
                    and bool(open_ids) and len(open_ids) == len(gaps)
                    and all(gap.get('next_action') == 'delegate_research' for gap in gaps)
                    and not report.get('research_actions_in_flight')
                    and not report.get('unapplied_input_ids')
                )
                select_outline_revision = False
                for tool in result['tools']:
                    function = tool.get('function') or {}
                    if function.get('name') != 'sp_delegate':
                        continue
                    properties = (function.get('parameters') or {}).get('properties') or {}
                    target = properties.get('target_agent') or {}
                    if initial_outline_pending and isinstance(target.get('enum'), list):
                        target['enum'] = [role for role in target['enum'] if role != 'researcher']
                        function['description'] += (
                            ' A registered gap is waiting for its initial outline. Retry that Outline with the '
                            'existing gap IDs before dispatching the fixed supplement. Do not repeat pre-research.')
                    metadata = properties.get('metadata')
                    if not isinstance(metadata, dict):
                        continue
                    for branch in metadata.get('anyOf') or [metadata]:
                        if branch.get('type') != 'object':
                            continue
                        ids = {'type': 'array', 'items': {'type': 'string'},
                               'maxItems': len(open_ids),
                               'description': 'Research targets must be currently open gaps. Omit for non-research actions.'}
                        if initial_outline_pending:
                            ids['maxItems'] = 0
                        elif open_ids:
                            ids['items']['enum'] = open_ids
                        branch.setdefault('properties', {})['report_gap_ids'] = ids
                    if tree_version > 0:
                        parameters = function['parameters']
                        properties = parameters.get('properties') or {}
                        targets = (properties.get('target_agent') or {}).get('enum')
                        if not isinstance(targets, list):
                            continue
                        original_meta = properties.get('metadata') or {}
                        object_meta = next((b for b in original_meta.get('anyOf', [original_meta])
                                            if b.get('type') == 'object'), {})
                        branches = []
                        others = list(targets)
                        if 'outline' in others:
                            outline = deepcopy(parameters)
                            outline['properties']['target_agent']['enum'] = ['outline']
                            required_meta = deepcopy(object_meta)
                            required_meta.setdefault('properties', {})['report_task'] = {
                                'type': 'string', 'enum': ['plan', 'revise', 'integrate_review']}
                            required_meta['required'] = sorted(set(required_meta.get('required', [])) | {'report_task'})
                            outline['properties']['metadata'] = required_meta
                            outline['required'] = sorted(set(outline.get('required', [])) | {'metadata'})
                            if review_returned_research:
                                required_meta['properties']['report_task']['enum'] = ['revise']
                                required_meta['properties']['report_action'] = {'type': 'null'}
                                function['parameters'] = outline
                                function['description'] = (
                                    'Delegate one Outline revision to judge all returned research gaps in the current report. '
                                    'Use stage planning, metadata.report_task=revise, and omit metadata.report_action. '
                                    + function['description']
                                )
                                select_outline_revision = True
                                continue
                            branches.append(outline)
                            others.remove('outline')
                        if dispatch_fixed_supplement and 'researcher' in others:
                            research = deepcopy(parameters)
                            research['properties']['target_agent']['enum'] = ['researcher']
                            research_meta = deepcopy(object_meta)
                            fields = research_meta.setdefault('properties', {})
                            fields['report_gap_ids'] = {'const': open_ids}
                            fields['report_action'] = {'type': 'null'}
                            research_meta['required'] = sorted(
                                set(research_meta.get('required', [])) | {'report_gap_ids'})
                            research['properties']['metadata'] = research_meta
                            research['required'] = sorted(set(research.get('required', [])) | {'metadata'})
                            branches.append(research)
                            others.remove('researcher')
                            function['description'] += (
                                ' If delegating Researcher, omit metadata.report_action and supply the '
                                'current fixed round IDs as metadata.report_gap_ids=' + json.dumps(open_ids) + '.')
                        if not branches:
                            continue
                        if others:
                            other = deepcopy(parameters)
                            other['properties']['target_agent']['enum'] = others
                            branches.append(other)
                        function['parameters'] = branches[0] if len(branches) == 1 else {**parameters, 'anyOf': branches}
                if select_outline_revision and result.get('tool_choice') in (None, 'auto', 'required'):
                    result['tool_choice'] = {'type': 'function', 'function': {'name': 'sp_delegate'}}
                snapshot = {key: report.get(key) for key in (
                    'report_id', 'tree_version', 'gaps', 'research_actions_in_flight',
                    'outline_review_due', 'unapplied_input_ids', 'feedback_open', 'writer_pipeline')}
                result['messages'] = [*messages, {'role': 'user', 'content': (
                    '[HOST CURRENT REPORT STATE]\n'
                    '以下逐字段重复宿主刚提供的当前状态；旧的错误回执和旧计划不能覆盖此状态。'
                    '请输出一个符合原生前置条件的下一步动作，参数由你填写，不直接派发 Writer。\n'
                    + json.dumps(snapshot, ensure_ascii=False)
                )}]
    return bind_memory_target_schema(result)
