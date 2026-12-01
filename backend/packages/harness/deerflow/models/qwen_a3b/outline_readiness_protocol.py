"""Keep the native Outline submission while shortening evidence-readiness revisions."""
from copy import deepcopy
import hashlib
import json

from .outline_delivery_protocol import native_outline_task
from .outline_protocol import validated_outline_receipt


def readiness_basis(payload):
    task = native_outline_task(payload, allow_native_footer=True)
    if not task:
        return None
    metadata = task['metadata']
    if (metadata.get('report_task') != 'revise' or metadata.get('report_acceptance_origin')
            or metadata.get('report_writer_recovery')):
        return None
    packet = task['context_refs']['report_packet']
    contract = (packet.get('length') or {}).get('contract') or {}
    if not contract.get('compact_outline') or any(packet.get(key) for key in (
        'unapplied_input_ids', 'feedback', 'draft_review_due', 'rejected_outline',
    )):
        return None
    gaps = packet.get('gaps') or []
    if any(gap.get('status') not in ('resolved', 'not_needed') for gap in gaps):
        return None
    if not any(gap.get('status') == 'not_needed' or any(
        item.get('event') == 'research_result' and item.get('material_ids')
        for item in gap.get('latest_history') or []
    ) for gap in gaps):
        return None
    reference = packet.get('tree') or {}
    content = reference.get('content')
    if (reference.get('error') or reference.get('content_truncated') or not isinstance(content, str)
            or hashlib.sha256(content.encode()).hexdigest() != reference.get('sha256')):
        return None
    try:
        tree = json.loads(content)
        if tree['version'] != reference['version']:
            return None
        nodes = {node['node_id']: node for node in tree['nodes'] if node['kind'] == 'writable'}
        targets = [identity for identity, node in nodes.items() if node.get('status') == 'needs_evidence']
        if not targets or any(node.get('status') not in ('needs_evidence', 'ready') for node in nodes.values()):
            return None
        drafts = [draft for draft in packet.get('drafts') or [] if draft.get('is_current')]
        keep = sorted(draft['node_id'] for draft in drafts)
        if (len(set(keep)) != len(keep) or set(keep) & set(targets)
                or any(draft.get('error') or draft['node_id'] not in nodes for draft in drafts)):
            return None
        saved_materials = {row['material_id'] for row in packet.get('materials') or []}
        if not saved_materials:
            return None
        for identity in targets:
            evidence = nodes[identity].get('evidence') or []
            if any(row.get('material_id') not in saved_materials for row in evidence):
                return None
        all_requests = packet.get('write_requests') or []
        requests = [request for request in all_requests
                    if request.get('status') != 'superseded']
        if any(request.get('status') not in ('pending', 'completed') for request in requests):
            return None
        planned = [(row['key'], row['node_ids']) for row in tree.get('write_requests') or []]
        active = [(row['key'], row['node_ids']) for row in requests]
        if sorted(planned) != sorted(active):
            return None
        unscheduled = set()
        for identity in targets:
            assigned = [row for row in requests if identity in row['node_ids']]
            if not assigned:
                unscheduled.add(identity)
            elif len(assigned) != 1 or assigned[0]['node_ids'] != [identity] or assigned[0]['status'] != 'pending':
                return None
        used_write_keys = {row['key'] for row in all_requests}
    except (ValueError, TypeError, AttributeError, KeyError):
        return None
    return reference['sha256'], tree, targets, keep, unscheduled, used_write_keys


def _object(properties, required=None):
    return {'type': 'object', 'properties': properties, 'additionalProperties': False,
            'required': list(properties) if required is None else required}


def consolidation_basis(payload):
    task = native_outline_task(payload, allow_native_footer=True)
    if not task:
        return None
    metadata = task['metadata']
    if (metadata.get('report_task') != 'revise' or metadata.get('report_acceptance_origin')
            or metadata.get('report_writer_recovery')):
        return None
    packet = task['context_refs']['report_packet']
    if (not ((packet.get('length') or {}).get('contract') or {}).get('compact_outline')
            or not any(gap.get('status') == 'awaiting_outline' for gap in packet.get('gaps') or [])
            or any(draft.get('is_current') for draft in packet.get('drafts') or [])
            or any(packet.get(key) for key in ('unapplied_input_ids', 'feedback', 'draft_review_due'))):
        return None
    reference = packet.get('tree') or {}
    content = reference.get('content')
    if (reference.get('error') or reference.get('content_truncated') or not isinstance(content, str)
            or hashlib.sha256(content.encode()).hexdigest() != reference.get('sha256')):
        return None
    try:
        tree = json.loads(content)
        node_ids = [node['node_id'] for node in tree['nodes']]
        if (tree['version'] == reference.get('version') and node_ids
                and len(set(node_ids)) == len(node_ids)):
            gaps = {gap['gap_id']: gap['status'] for gap in packet['gaps']
                    if gap.get('status') not in ('resolved', 'not_needed')}
            return reference['sha256'], tree, gaps
    except (TypeError, KeyError, ValueError):
        pass
    return None


def bind_consolidation_submission(payload):
    """Serialize each accepted node's changes once during returned-research planning."""
    basis = consolidation_basis(payload)
    if not basis or validated_outline_receipt(payload['messages']):
        return payload
    digest, tree, gaps = basis
    tools = deepcopy(payload.get('tools') or [])
    for tool in tools:
        function = tool.get('function') or {}
        if function.get('name') != 'report_submit_outline':
            continue
        parameters = function.get('parameters') or {}
        native = ((parameters.get('properties') or {}).get('tree') or {}).get('properties') or {}
        variants = ((native.get('nodes') or {}).get('items') or {}).get('anyOf') or []
        if not variants or not {'gap_outcomes', 'write_requests'} <= set(native):
            return payload
        fields = {key: value for variant in variants for key, value in variant['properties'].items()
                  if key not in ('node_id', 'kind')}
        gap_fields = {key: value for key, value in native['gap_outcomes']['items']['properties'].items()
                      if key != 'gap_id'}
        decisions = _object({gap: {'$ref': '#/$defs/gap_judgment'} for gap in gaps},
                            [gap for gap, status in gaps.items() if status == 'awaiting_outline'])
        identities = [node['node_id'] for node in tree['nodes']]
        changes = _object({identity: {'$ref': '#/$defs/node_change'} for identity in identities}, [])
        optional = ('report_title', 'requirements', 'removed_node_ids', 'feedback_dispositions', 'user_decisions')
        parameters['properties']['tree'] = _object({
            'base_tree_sha256': {'const': digest},
            'node_changes': changes,
            'added_nodes': native['nodes'],
            'gap_judgments': decisions,
            'write_requests': native['write_requests'],
            **{key: native[key] for key in optional if key in native},
        }, ['base_tree_sha256', 'node_changes', 'gap_judgments', 'write_requests'])
        parameters.setdefault('$defs', {})['node_change'] = _object(fields, [])
        parameters['$defs']['gap_judgment'] = _object(gap_fields, ['outcome', 'reason'])
        function['description'] = (
            'Judge the returned evidence using the accepted outline. Supply changes keyed by existing '
            'node ID. Omitted fields carry forward. Provide complete new nodes in added_nodes only '
            'when required. Key each gap judgment by its ID and supply the write requests for native validation.'
        )
        return {**payload, 'tools': tools, 'messages': [*payload['messages'], {'role': 'user', 'content':
            '[HOST COMPACT CONSOLIDATION SUBMISSION]\nUse report_submit_outline with node_changes, '
            'gap_judgments and write_requests. Keep the baseline when a node needs no change. '
            'Change evidence and readiness where warranted by saved materials. Use added_nodes '
            'for genuinely new nodes and removed_node_ids for justified removals.'}]}
    return payload


def expand_consolidation_submission(result, messages):
    from langchain_core.messages import convert_to_openai_messages

    for generation in result.generations:
        for call in generation.message.tool_calls:
            args = call['args']
            compact = args.get('tree')
            if (call['name'] != 'report_submit_outline' or not isinstance(compact, dict)
                    or 'node_changes' not in compact):
                continue
            basis = consolidation_basis({'messages': convert_to_openai_messages(messages)})
            if not basis or compact.get('base_tree_sha256') != basis[0]:
                continue
            changes = compact['node_changes']
            judgments = compact.get('gap_judgments')
            gaps = basis[2]
            awaiting = {gap for gap, status in gaps.items() if status == 'awaiting_outline'}
            removed = compact.get('removed_node_ids', [])
            added = compact.get('added_nodes', [])
            tree = deepcopy(basis[1])
            existing = {node['node_id'] for node in tree['nodes']}
            if ('write_requests' not in compact
                    or not isinstance(changes, dict) or set(changes) - existing
                    or not isinstance(judgments, dict) or not awaiting <= judgments.keys()
                    or set(judgments) - gaps.keys()
                    or any(not isinstance(value, dict) or 'gap_id' in value for value in judgments.values())
                    or not isinstance(removed, list) or not all(isinstance(node, str) for node in removed)
                    or set(removed) - existing or set(removed).intersection(changes)
                    or not isinstance(added, list)
                    or any(not isinstance(node, dict) or not isinstance(node.get('node_id'), str)
                           or node['node_id'] in existing for node in added)
                    or any(not isinstance(change, dict) or {'node_id', 'kind'}.intersection(change)
                           for change in changes.values())):
                continue
            tree['nodes'] = [{**node, **changes.get(node['node_id'], {})} for node in tree['nodes']
                             if node['node_id'] not in removed] + added
            tree['gap_outcomes'] = [{'gap_id': gap, **value} for gap, value in judgments.items()]
            for key in ('write_requests', 'removed_node_ids', 'draft_dispositions',
                        'user_decisions', 'feedback_dispositions'):
                tree[key] = compact.get(key, [])
            for key in ('report_title', 'requirements'):
                if key in compact:
                    tree[key] = compact[key]
            for field in ('accepted_at', 'version', 'budget_patch_base', 'accepted_with_stop_reason'):
                tree.pop(field, None)
            call['args'] = {**args, 'tree': tree}
    return result


def acceptance_evidence_basis(payload):
    task = native_outline_task(payload, allow_native_footer=True)
    if not task:
        return None
    meta = task['metadata']
    if (meta.get('report_task') != 'revise'
            or meta.get('report_acceptance_origin') != 'harness'
            or not meta.get('report_acceptance_review_id')):
        return None
    packet = task['context_refs']['report_packet']
    ref = packet.get('tree') or {}
    try:
        findings = json.loads(task['task'].split('Review findings: ', 1)[1])
        if not findings or any(f['severity'] != 'blocking' or f['kind'] not in ('evidence', 'coverage')
                               or not f['node_ids'] for f in findings):
            return None
        content = ref['content']
        if (ref.get('error') or ref.get('content_truncated')
                or hashlib.sha256(content.encode()).hexdigest() != ref['sha256']
                or packet.get('unapplied_input_ids') or packet.get('feedback')
                or any(g['status'] not in ('resolved', 'not_needed') for g in packet['gaps'])):
            return None
        tree = json.loads(content)
        nodes = {node['node_id'] for node in tree['nodes'] if node['kind'] == 'writable'}
        drafts = {draft['node_id']: draft['draft_id'] for draft in packet['drafts'] if draft['is_current']}
        targets = sorted({node for finding in findings for node in finding['node_ids']})
        if nodes != set(drafts) or not set(targets) <= nodes:
            return None
        keys = {request['key'] for request in packet['write_requests']}
        return ref['sha256'], tree, targets, sorted(nodes - set(targets)), keys
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return None


def bind_acceptance_evidence_revision(payload):
    basis = acceptance_evidence_basis(payload)
    if not basis or validated_outline_receipt(payload['messages']):
        return payload
    choice = payload.get('tool_choice')
    if isinstance(choice, dict) and choice.get('function', {}).get('name') != 'report_submit_outline':
        return payload
    if choice == 'none':
        return payload
    tools = deepcopy(payload.get('tools') or [])
    submission = next((t['function'] for t in tools if t['function']['name'] == 'report_submit_outline'), None)
    if not submission:
        return payload
    variants = submission['parameters']['properties']['tree']['properties']['nodes']['items'].get('anyOf', [])
    evidence = next((v['properties']['evidence'] for v in variants if 'evidence' in v['properties']), None)
    if not evidence:
        return payload
    digest, tree, targets, _, _ = basis
    evidence_limit = max([12, *(len(node.get('evidence') or []) for node in tree['nodes']
                                if node['node_id'] in targets)])
    updates = [_object({'node_id': {'const': node},
                        'evidence': {'$ref': '#/$defs/evidence'},
                        'conclusion': {'type': 'string', 'minLength': 1}},
                       ['node_id', 'evidence']) for node in targets]
    submission['parameters'] = {
        **_object({'tree': _object({'base_tree_sha256': {'const': digest},
                'acceptance_evidence_updates': {'type': 'array', 'prefixItems': updates,
                    'items': False, 'minItems': len(updates), 'maxItems': len(updates)}}),
                   'decision_reason': {'type': 'string', 'minLength': 1}}),
        '$defs': {'evidence': {**evidence, 'minItems': 1, 'maxItems': evidence_limit}},
    }
    submission['description'] = (
        'Submit evidence corrections for the assigned findings only. Use verified saved material '
        'IDs and locators, and optionally correct the conclusion. Each affected node receives a new '
        'write request. The accepted tree and unaffected drafts carry forward for native validation.')
    return {**payload, 'tools': tools,
            'messages': [*payload['messages'], {'role': 'user', 'content':
                '[HOST ACCEPTANCE EVIDENCE REVISION]\nUse the compact report_submit_outline schema. '
                'Review the indicated evidence before submitting only the assigned chapter updates.'}]}


def expand_acceptance_evidence_revision(result, messages):
    from langchain_core.messages import convert_to_openai_messages

    basis = acceptance_evidence_basis({'messages': convert_to_openai_messages(messages)})
    if not basis:
        return result
    digest, template, targets, keep, existing_keys = basis
    for generation in result.generations:
        for call in generation.message.tool_calls:
            args = call['args']
            compact = args.get('tree')
            if (call['name'] != 'report_submit_outline' or not isinstance(compact, dict)
                    or set(compact) != {'base_tree_sha256', 'acceptance_evidence_updates'}
                    or compact['base_tree_sha256'] != digest):
                continue
            updates = compact['acceptance_evidence_updates']
            reason = args.get('decision_reason')
            if (set(args) != {'tree', 'decision_reason'} or not isinstance(reason, str) or not reason.strip()
                    or not isinstance(updates, list) or not all(isinstance(u, dict) for u in updates)
                    or [u.get('node_id') for u in updates] != targets
                   or any(set(u) - {'node_id', 'evidence', 'conclusion'}
                           or not isinstance(u.get('evidence'), list) or not u['evidence']
                           or ('conclusion' in u and (not isinstance(u['conclusion'], str) or not u['conclusion'].strip()))
                           for u in updates)):
                continue
            tree = deepcopy(template)
            nodes = {node['node_id']: node for node in tree['nodes']}
            tree['write_requests'] = [r for r in tree.get('write_requests', [])
                                      if not set(r['node_ids']).intersection(targets)]
            for position, update in enumerate(updates):
                node = nodes[update['node_id']]
                node['evidence'] = update['evidence']
                if 'conclusion' in update:
                    node['conclusion'] = update['conclusion']
                key = f'qr_review_{digest[:12]}_{position}'
                while key in existing_keys:
                    key += '_new'
                tree['write_requests'].append({'key': key, 'node_ids': [update['node_id']]})
            for field in ('gap_outcomes', 'draft_dispositions', 'removed_node_ids',
                          'user_decisions', 'feedback_dispositions'):
                tree[field] = []
            for field in ('accepted_at', 'version', 'budget_patch_base', 'accepted_with_stop_reason'):
                tree.pop(field, None)
            call['args'] = {'tree': tree, 'decision_reason': reason, 'keep_nodes': keep,
                            'rewrite_nodes': targets, 'drop_nodes': []}
    return result


def bind_outline_delivery_ack(payload):
    """Constrain the model's native file acknowledgement after a verified save."""
    task = native_outline_task(payload, allow_native_footer=True)
    if not task or not validated_outline_receipt(payload['messages']):
        return payload
    path = task['context_refs']['report_packet'].get('delivery', {}).get('path')
    if not path:
        return payload
    call_names = {call.get('id'): (call.get('function') or {}).get('name')
                  for message in payload['messages'] for call in message.get('tool_calls') or []}
    for message in reversed(payload['messages']):
        if (message.get('role') != 'tool'
                or (call_names.get(message.get('tool_call_id')) or message.get('name')) not in {
                    'report_submit_outline', 'report_patch_outline_budget'}):
            continue
        try:
            receipt = json.loads(message.get('content') or '')
        except (TypeError, ValueError):
            return payload
        if (isinstance(receipt, dict) and receipt.get('tree_path') == path
                and receipt.get('saved') is True and receipt.get('validation_ok') is True):
            break
        return payload
    else:
        return payload
    schema = _object({
        'summary': {'type': 'string', 'minLength': 1, 'maxLength': 256},
        'artifact_type': {'const': 'outline'},
        'artifact_content': {'type': 'null'},
        'artifact_metadata': _object({'delivery_mode': {'const': 'file'}, 'tree_path': {'const': path}}),
    })
    result = {**payload, 'messages': [*payload['messages'], {'role': 'user', 'content':
        'The native tool saved and validated the assigned complete tree. Return its final file '
        'delivery acknowledgement now using the required JSON fields.'}],
        'response_format': {'type': 'json_schema', 'json_schema': {
            'name': 'outline_file_delivery', 'schema': schema, 'strict': True}}}
    for name in ('tools', 'tool_choice', 'parallel_tool_calls'):
        result.pop(name, None)
    return result


def bind_outline_readiness(payload):
    if payload.get('tool_choice') not in (None, 'auto', 'required'):
        return payload
    messages = payload.get('messages') or []
    if validated_outline_receipt(messages):
        return payload
    basis = readiness_basis(payload)
    if not basis:
        return payload
    sha, tree, targets, _, unscheduled, _ = basis
    from deerflow.agents.middlewares.outline_evidence_action_middleware import READ_TOOLS

    tools = []
    for tool in payload.get('tools') or []:
        name = (tool.get('function') or {}).get('name')
        if name in READ_TOOLS:
            tools.append(tool)
        elif name == 'report_submit_outline':
            submission = deepcopy(tool)
            function = submission['function']
            value = function['parameters']['properties']['tree']
            entries = value.get('properties', {}).get('nodes', {}).get('items', {}).get('anyOf', [])
            evidence = next((item['properties']['evidence'] for item in entries
                             if 'evidence' in item.get('properties', {})), None)
            if not evidence:
                return payload
            max_evidence = max(12, max(len(node.get('evidence') or []) for node in tree['nodes']))
            evidence = {**evidence, 'minItems': 1, 'maxItems': max_evidence}
            for item in evidence['items'].get('anyOf', [evidence['items']]):
                item['properties']['use']['maxLength'] = 512
            decisions = []
            nodes = {node['node_id']: node for node in tree['nodes']}
            for identity in targets:
                node_id = {'const': identity}
                conclusion = {'type': 'string', 'minLength': 1}
                ready_fields = ['node_id', 'status']
                if not nodes[identity].get('evidence'):
                    ready_fields.append('evidence')
                decisions.append({'oneOf': [
                    _object({'node_id': node_id, 'status': {'const': 'ready'}, 'conclusion': conclusion,
                             'evidence': {'$ref': '#/$defs/evidence'}}, ready_fields),
                    _object({'node_id': node_id, 'status': {'const': 'needs_evidence'},
                             'requirement_id': {'type': 'string', 'enum': nodes[identity]['requirement_ids']},
                             'missing_evidence': {'type': 'string', 'minLength': 1,
                                                  'description': 'Explain the exact required claim still unsupported by the saved passages.'}}),
                ]})
            updates = {'type': 'array', 'prefixItems': decisions, 'items': False,
                       'minItems': len(decisions), 'maxItems': len(decisions)}
            function['parameters'] = {
                **_object({'tree': _object({'base_tree_sha256': {'const': sha}, 'node_updates': updates}),
                           'decision_reason': {'type': 'string', 'minLength': 1}}),
                '$defs': {'evidence': evidence},
            }
            function['description'] = (
                'Review evidence readiness for these chapters in one native Outline '
                'submission. Use the current tree hash and provide one decision for each listed node. '
                'Omit conclusion and evidence when reusing the saved values. For needs_evidence, '
                'identify the original requirement and the exact unsupported claim. '
                'The native tool validates the restored complete tree.'
            )
            tools.append(submission)
    if not any(tool['function']['name'] == 'report_submit_outline' for tool in tools):
        return payload
    note = (
        '[HOST OUTLINE READINESS]\n'
        '逐章复核待证据节点 ' + ', '.join(targets) + '。'
        '逐章按它自己的问题、论点与原用户要求作判断。gap_ids 为空只表示该章未绑定补研缺口，'
        '该章可以独立依据已存材料设为 ready。旧的 needs_evidence 只是此前的状态。'
        '核对各章已有引用和返回材料。对可能判为待证据的章节，先看该章现有引用中相关原文。'
        '引用为空的章节，先读取相关已存材料，只有附上支持本章的原文定位才能设为 ready。'
        '现有资料能支撑用户要求的定性比较、综合判断或带局限的研判时即可设为 ready。'
        '沿用仍成立的结论和证据，必要时更新，预判和建议要说明依据及其局限。'
        '只有某条原始必需结论仍缺材料才保留 needs_evidence，并给出需求编号和缺少的具体证据。'
        '把判断写到每个节点的字段中，避免复述整棵树。'
        '用 report_submit_outline 一次给出这些节点的判断，已验收的章节分工、预算、写作请求和草稿由宿主沿用。'
    )
    if unscheduled:
        note += (
            '当前没有活跃写作请求的节点是 ' + ', '.join(sorted(unscheduled)) + '。'
            '这些节点判为 ready 时，宿主会为该章生成新的原生写作请求。'
            '判为 needs_evidence 时保留待证据状态。'
        )
    return {**payload, 'tools': tools, 'tool_choice': 'required',
            'messages': [*messages, {'role': 'user', 'content': note}]}


def expand_outline_readiness(result, messages):
    """Restore accepted fields before the original tool validates and executes."""
    from langchain_core.messages import convert_to_openai_messages

    for generation in result.generations:
        message = generation.message
        for call in message.tool_calls:
            args = call['args']
            compact = args.get('tree')
            if (call['name'] != 'report_submit_outline' or not isinstance(compact, dict)
                    or set(compact) != {'base_tree_sha256', 'node_updates'}):
                continue
            basis = readiness_basis({'messages': convert_to_openai_messages(messages)})
            if not basis:
                continue  # The regular tool rejects an unbound compact envelope.
            sha, tree, targets, keep, unscheduled, used_write_keys = basis
            updates = compact['node_updates']
            reason = args.get('decision_reason')
            if (set(args) != {'tree', 'decision_reason'} or compact['base_tree_sha256'] != sha
                    or not isinstance(updates, list) or not isinstance(reason, str) or not reason.strip()
                    or any(not isinstance(item, dict) for item in updates)
                    or [item.get('node_id') for item in updates] != targets):
                continue
            by_node = {node['node_id']: node for node in tree['nodes']}
            if any(not _valid_update(item, by_node[item['node_id']]) for item in updates):
                continue
            blockers = []
            for position, item in enumerate(updates):
                node = by_node[item['node_id']]
                if item['status'] == 'needs_evidence':
                    blockers.append(f"{node['node_id']} ({item['requirement_id']}): {item['missing_evidence']}")
                    continue
                node.update(item)
                if item['node_id'] in unscheduled:
                    key = f'qr_ready_{sha[:12]}_{position}'
                    while key in used_write_keys:
                        key += '_new'
                    used_write_keys.add(key)
                    tree.setdefault('write_requests', []).append({'key': key, 'node_ids': [item['node_id']]})
            for field in ('gap_outcomes', 'draft_dispositions', 'removed_node_ids',
                          'user_decisions', 'feedback_dispositions'):
                tree[field] = []
            for field in ('accepted_at', 'version', 'budget_patch_base', 'accepted_with_stop_reason'):
                tree.pop(field, None)
            call['args'] = {'tree': tree, 'decision_reason': '\n'.join([reason, *blockers])}
            if keep:
                call['args'].update(keep_nodes=keep, rewrite_nodes=[], drop_nodes=[])
    return result


def _valid_update(item, node):
    fields = set(item)
    if item.get('status') == 'needs_evidence':
        detail = item.get('missing_evidence')
        return (fields == {'node_id', 'status', 'requirement_id', 'missing_evidence'}
                and item.get('requirement_id') in node['requirement_ids']
                and isinstance(detail, str) and bool(detail.strip()))
    if item.get('status') != 'ready' or fields - {'node_id', 'status', 'conclusion', 'evidence'}:
        return False
    if 'conclusion' in item and (not isinstance(item['conclusion'], str) or not item['conclusion'].strip()):
        return False
    evidence = item.get('evidence', node.get('evidence'))
    return isinstance(evidence, list) and bool(evidence)
