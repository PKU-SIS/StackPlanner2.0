"""Describe native Outline containers without changing tools or acceptance."""

from copy import deepcopy
import json


INITIAL_GAP_ATTACHMENT_ERROR = "This initial plan requires the native fixed supplementary-research round:"


def text():
    return {"type": "string", "minLength": 1}


def array(items):
    return {"type": "array", "items": items}


def obj(properties, required=()):
    result = {"type": "object", "properties": properties, "additionalProperties": True}
    if required:
        result["required"] = list(required)
    return result


def identifier(values):
    values = sorted({str(value) for value in values if value})
    return {"type": "string", "enum": values} if values else text()


def current_draft_ids(payload):
    if not (payload.get('length_contract') or {}).get('compact_outline'):
        return []
    return sorted({d['node_id'] for d in payload.get('drafts') or []
                   if isinstance(d, dict) and d.get('is_current')
                   and isinstance(d.get('node_id'), str) and d['node_id']})


def validated_outline_receipt(messages):
    names = {}
    accepted = False
    for message in messages:
        for call in message.get('tool_calls') or []:
            names[call.get('id')] = (call.get('function') or {}).get('name')
        if message.get('role') != 'tool':
            continue
        name = names.get(message.get('tool_call_id')) or message.get('name')
        if name not in {'report_submit_outline', 'report_patch_outline_budget'}:
            continue
        try:
            value = json.loads(message.get('content') or '')
        except (ValueError, TypeError):
            accepted = False
            continue
        accepted = isinstance(value, dict) and value.get('saved') is True and value.get('validation_ok') is True
    return accepted


def budget_description(payload):
    contract = payload.get("length_contract") or {}
    fields = {"min_words", "target_words", "max_words", "reference_reserve_words",
              "heading_reserve_words", "safety_margin_words"}
    if not fields.issubset(contract):
        return "Allocate native positive integer target_words/max_words to each writable node; use the report packet's body budget."
    from deerflow.sp.report.ledger import ReportLedger
    from deerflow.sp.report.length import budget_summary

    summary = budget_summary({"nodes": []}, ReportLedger(payload, None))
    recommendation = summary.get("body_budget_recommendation")
    ceiling = recommendation["max_words"] if recommendation else summary["body_target_words"]
    return (
        f"The unchanged host length contract accepts {contract['min_words']}..{contract['max_words']} words "
        f"for the complete report, with target {contract['target_words']}. "
        f"For the BODY, choose the sum of writable constraints.target_words within "
        f"{summary['body_min_words']}..{ceiling}; its supplied default is {summary['body_target_words']}. "
        f"The sum of writable constraints.max_words must be <= {summary['body_max_words']}, "
        "and every target_words must be <= the max_words in that SAME node object. "
        "max_words is an absolute per-node ceiling, not extra words or the remaining global capacity. "
        "It may equal target_words: no positive headroom is required. Any headroom must fit the aggregate "
        "maximum; if the chosen target sum equals that maximum, every node's maximum must equal its target. "
        "Start each maximum at that node's chosen target, and add only explicitly available aggregate "
        "headroom if needed; do not automatically multiply every chapter target by a percentage. "
        "Grouping sections contribute no body words. "
        "Allocate that entire chosen body total across the required chapters by importance and workload. "
        "This internal body range already excludes heading/reference/safety reserves: do not subtract them "
        "again or rescale it for Chinese versus English or token estimates. Check both sums before submitting. "
        "Reserves are capacity allowances, not text that will actually appear. A 1000-word reference reserve "
        "does not produce 1000 words of references, and the safety margin produces no text. Select within "
        "the SAME supplied body range so the planned body plus the likely actual headings/references can "
        "reach the final minimum without relying on Writer overrunning its chapter maxima. When the "
        "references are short, use the upper part of the existing range rather than silently assuming "
        "that unused reserves will fill the report. Do not change the range or any final length limit. "
        "Use only native node budget fields and allocate them according to the planned chapters."
    )


def tree_schema(payload=None):
    payload = payload or {}
    initial = bool(payload) and not payload.get("tree")
    initial_fixed_round = initial and payload.get("supplementary_registration_required") is True
    input_id = identifier(item.get("input_id") for item in payload.get("inputs") or [])
    material_id = identifier(item.get("material_id") for item in payload.get("materials") or [])
    locator = obj({"lines": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2}})
    locator['additionalProperties'] = False
    evidence = obj({"material_id": material_id,
                    "source_ids": array(identifier(item.get("source_id") for item in payload.get("sources") or [])),
                    "locator": locator, "use": text()},
                   ("material_id", "locator", "use"))
    evidence['additionalProperties'] = False
    bounded_evidence = []
    for material in payload.get('materials') or []:
        if not isinstance(material.get('material_id'), str):
            continue
        branch = deepcopy(evidence)
        branch['properties']['material_id'] = identifier([material['material_id']])
        if material.get('source_id'):
            branch['properties']['source_ids'] = array(identifier([material['source_id']]))
        line = branch['properties']['locator']['properties']['lines']['items']
        line['minimum'] = 1
        if type(material.get('lines')) is int and material['lines'] > 0:
            line['maximum'] = material['lines']
        bounded_evidence.append(branch)
    if bounded_evidence:
        evidence = {'anyOf': bounded_evidence}
    constraints = obj({
        "target_words": {"type": "integer", "minimum": 1,
                         "description": "This writable chapter's share of the full internal body target, not a token count."},
        "min_words": {"type": "integer"},
        "max_words": {"type": "integer", "minimum": 1,
                      "description": "Absolute ceiling for THIS chapter, at least its own target_words. Equality is allowed; it is not extra allowance. All chapter maxima together must fit the body maximum."},
    })
    if payload.get("length_contract"):
        constraints["required"] = ["target_words", "max_words"]
        constraints["description"] = budget_description(payload)
    node = obj({
        "node_id": text(), "parent_id": {"type": ["string", "null"]},
        "kind": {"type": "string", "enum": ["section", "writable"]}, "title": text(),
        "question": text(), "argument": array(text()), "conclusion": text(),
        "constraints": constraints,
        "status": {"type": "string", "enum": ["planned", "needs_evidence", "needs_user", "ready"]},
        "requirement_ids": array(text()), "evidence": array(evidence),
        "gap_ids": array(identifier(item.get("gap_id") for item in payload.get("gaps") or [])),
        "relations": array(obj({"node_id": text(), "type": text()}, ("node_id", "type"))),
        "needs_richer_research": {"type": "boolean"},
    }, ("node_id", "kind", "title"))
    section = obj({key: deepcopy(value) for key, value in node["properties"].items()
                   if key in {"node_id", "parent_id", "kind", "title", "status", "gap_ids", "relations", "needs_richer_research"}},
                  ("node_id", "kind", "title"))
    section["properties"]["kind"] = {"type": "string", "enum": ["section"]}
    section["description"] = "A grouping heading for child nodes; it has no argument, conclusion or word budget of its own."
    writable = deepcopy(node)
    writable["properties"]["kind"] = {"type": "string", "enum": ["writable"]}
    writable["required"] += ["question", "argument", "conclusion", "constraints", "status",
                              "requirement_ids", "evidence", "gap_ids"]
    writable["properties"]["argument"]["minItems"] = 1
    writable["properties"]["requirement_ids"]["minItems"] = 1
    writable["description"] = "A judgement that will be written. Put the question, argument, conclusion, evidence and word budget here."
    writable["additionalProperties"] = False
    section["additionalProperties"] = False
    node = {"anyOf": [writable, section]}
    requirement = obj({"id": text(), "input_id": input_id, "text": text(), "hard": {"type": "boolean"}},
                       ("id", "input_id", "text"))
    requirement['additionalProperties'] = False
    write_request = obj({"key": text(), "node_ids": array(text()), "feedback_wanted": {"type": "boolean"}},
                        ("key", "node_ids"))
    write_request["properties"]["node_ids"].update(
        minItems=1, maxItems=1,
        description="Exactly one writable node per request, as required by native P2. Use a separate request key for each node.",
    )
    gaps = payload.get('gaps') or []
    revisable_gaps = [gap for gap in gaps if gap.get('status') not in {'resolved', 'not_needed'}]
    result = obj({
        "report_title": text(), "requirements": array(requirement), "nodes": array(node),
        "removed_node_ids": array(text()), "write_requests": array(write_request),
        "gap_outcomes": array(obj({
            'gap_id': identifier(gap.get('gap_id') for gap in revisable_gaps),
            'outcome': {'type': 'string', 'enum': ['resolved', 'unresolved', 'not_needed']},
            'reason': text(), 'evidence_material_ids': array(material_id),
            'evidence_note': {'type': ['string', 'null']},
            'user_input_id': {'anyOf': [input_id, {'type': 'null'}]},
            'optional': {'type': 'boolean'},
        }, ('gap_id', 'outcome', 'reason'))), "user_decisions": array({"type": "object"}),
        "feedback_dispositions": array({"type": "object"}), "draft_dispositions": array({"type": "object"}),
    }, ("report_title", "requirements", "nodes"))
    if gaps and not revisable_gaps:
        result['properties']['gap_outcomes'].update(
            maxItems=0,
            description='These gaps are already closed in the ledger. Leave this array empty. '
                        'Preserve historical gap links on nodes and revise evidence and readiness independently.',
        )
    awaiting = [gap for gap in gaps if gap.get('status') == 'awaiting_outline']
    if initial_fixed_round:
        result['properties']['gap_outcomes'].update(maxItems=0, description=(
            'Before the first accepted tree, leave outcomes empty and attach the existing open gap IDs to their related nodes. '
            'Judge returned evidence in the native post-research consolidation.'))
    elif awaiting:
        result['required'].append('gap_outcomes')
        result['properties']['gap_outcomes']['minItems'] = len(awaiting)
        result['properties']['gap_outcomes']['description'] = (
            'Native acceptance requires one explicit outcome for each awaiting_outline gap: '
            + ', '.join(gap['gap_id'] for gap in awaiting)
            + '. Judge against the original user request using all saved evidence. Use resolved when the '
              'requested analysis is supported with clearly stated limitations even if a suggested search '
              'target was missed. Use not_needed with optional=true for self-added detail only. Use '
              'unresolved only when a specific original required answer remains unsupported, and identify '
              'that requirement and why the saved evidence cannot answer it.')
    result["properties"]["requirements"]["minItems"] = 1
    result["properties"]["nodes"]["minItems"] = 1
    if initial:
        result["additionalProperties"] = False
    if payload.get("length_contract"):
        result["description"] = budget_description(payload)
        result["properties"]["nodes"]["description"] = result["description"]
    current_drafts = current_draft_ids(payload)
    if current_drafts:
        # Carry the native ledger's IDs through WithJsonSchema. These are
        # existing drafts, not a model decision about keeping/rewriting them.
        result['x-sp-current-draft-node-ids'] = current_drafts
        result['properties']['draft_dispositions'].update(maxItems=0,
            description='Leave empty: native keep_nodes/rewrite_nodes/drop_nodes arguments serialize dispositions.')
    return result


def research_schema(*, initial=False, payload=None):
    from deerflow.sp.report.tools import MAX_REGISTERED_QUESTIONS

    payload_supplied = payload is not None
    payload = payload or {}
    checked_material = obj({"material_id": identifier(item.get("material_id") for item in payload.get("materials") or []),
                            "lines": {"type": "array", "items": {"type": "integer", "minimum": 1},
                                      "minItems": 2, "maxItems": 2}}, ("material_id",))
    bounded = []
    for material in payload.get("materials") or []:
        if not isinstance(material.get('material_id'), str):
            continue
        line = {"type": "integer", "minimum": 1}
        if type(material.get('lines')) is int and material['lines'] > 0:
            line['maximum'] = material['lines']
        bounded.append(obj({"material_id": identifier([material['material_id']]),
                            "lines": {"type": "array", "items": line, "minItems": 2, "maxItems": 2}},
                           ("material_id",)))
    if bounded:
        checked_material = {"anyOf": bounded,
                            "description": "Use the exact saved material identity and its own line bounds, not another material's range. Native validation still checks order and evidence."}
    node_ids = array(text())
    node_ids["description"] = "Only IDs in the accepted tree. Before first acceptance, use an empty list."
    if initial:
        node_ids["maxItems"] = 0
    question = obj({
        "mode": {"type": "string", "enum": ["new", "continue"]}, "question": text(),
        "constraints": {"type": "object"}, "why_insufficient": text(),
        "stop_condition": {**text(), "description": (
            "Describe what real evidence would let the report answer the quoted original requirement "
            "at the requested level. Treat source counts, named examples, precise measurements and "
            "specific publications as retrieval preferences unless the user explicitly requires them. "
            "Allow equivalent credible sources and supported conclusions with stated limitations."
        )},
        "requirement_refs": array(obj({"input_id": identifier(item.get("input_id") for item in payload.get("inputs") or []),
                                        "quote": text()}, ("input_id", "quote"))),
        "node_ids": node_ids, "continue_gap_id": {"type": ["string", "null"]},
        "materials_checked": array(checked_material),
    }, ("mode", "question", "why_insufficient", "stop_condition", "requirement_refs"))
    new_question = deepcopy(question)
    new_question['properties']['mode'] = {'type': 'string', 'enum': ['new']}
    new_question['properties']['continue_gap_id'] = {'anyOf': [{'type': 'null'}, {'type': 'string', 'enum': ['']}]}
    existing = [gap.get('gap_id') for gap in payload.get('gaps') or [] if isinstance(gap, dict) and gap.get('gap_id')]
    variants = [new_question]
    if existing or not payload_supplied:
        continuation = deepcopy(question)
        continuation['properties']['mode'] = {'type': 'string', 'enum': ['continue']}
        continuation['properties']['continue_gap_id'] = identifier(existing)
        continuation['properties']['continue_gap_id']['description'] = (
            'Required only for mode=continue: exact existing gap identity. This does not grant continuation authorization; native checks still apply.')
        continuation['required'].append('continue_gap_id')
        variants.append(continuation)
    item = {'anyOf': variants} if len(variants) > 1 else variants[0]
    result = {**array(item), "minItems": 1, "maxItems": MAX_REGISTERED_QUESTIONS}
    if payload.get('tree'):
        from deerflow.sp.report.ledger import ReportLedger
        from deerflow.sp.report.tools import _registration_authorized
        ledger = ReportLedger(payload, None)
        unapplied = set(ledger.unapplied_input_ids())
        probes = [{'mode': 'new', 'requirement_refs': [{'input_id': identity}]} for identity in unapplied]
        probes += [{'mode': 'continue', 'continue_gap_id': identity, 'requirement_refs': []} for identity in existing]
        if not any(_registration_authorized(ledger, probe, unapplied) for probe in probes):
            # Internal schema annotation consumed before the API request. No
            # native tool execution, quota, or ledger transition is changed.
            result['x-sp-native-registration-blocked'] = True
    return result


def node_budgets_schema(payload=None):
    result = array(obj({"node_id": text(),
                       "target_words": {"type": "integer", "minimum": 1,
                                        "description": "This node's selected body allocation. It must not exceed max_words in this same object."},
                       "max_words": {"type": "integer", "minimum": 1,
                                     "description": "Absolute ceiling for this same node, at least its target_words. It may equal target_words; it is neither extra words nor the remaining global capacity."}},
                       ("node_id", "target_words", "max_words")))
    result["items"]["additionalProperties"] = False
    result["minItems"] = 1
    result["description"] = ("Change budgets only on unique existing writable node IDs from the staged candidate "
                             "or accepted tree. Other node fields stay exactly as submitted. " + budget_description(payload or {}))
    ids = current_draft_ids(payload or {})
    if ids:
        result['x-sp-current-draft-node-ids'] = ids
    return result


def describe_outline_tools(tools, *, initial=False, payload=None, draft_ids=None):
    result = deepcopy(tools)
    described = []
    for tool in result:
        function = tool.get("function") or {}
        schema = function.get("parameters") or {}
        properties = schema.get("properties") or {}
        name = function.get("name")
        if (payload is None and name == 'report_register_research_request'
                and properties.get('questions', {}).get('x-sp-native-registration-blocked') is True):
            continue
        described.append(tool)
        if name in {"report_submit_outline", "report_register_research_request", "report_patch_outline_budget"}:
            schema["additionalProperties"] = False
        if name == "report_submit_outline" and "tree" in properties and (payload is not None or not properties["tree"].get("properties")):
            properties["tree"] = {**properties["tree"], **tree_schema(payload)}
        if name in {'report_submit_outline', 'report_patch_outline_budget'}:
            argument = 'tree' if name == 'report_submit_outline' else 'node_budgets'
            ids = ((properties.get(argument) or {}).get('x-sp-current-draft-node-ids')
                   if payload is None else current_draft_ids(payload))
            if draft_ids is not None:
                ids = draft_ids
            fields = ('keep_nodes', 'rewrite_nodes', 'drop_nodes', 'decision_reason')
            if ids and all(key in properties for key in fields):
                for key in fields[:3]:
                    properties[key] = {'type': 'array', 'items': identifier(ids),
                        'uniqueItems': True, 'maxItems': len(ids),
                        'description': 'Select only current Writer draft node IDs. The three lists must partition ALL current drafts exactly once; empty lists are valid. Group headings and unwritten nodes are not draft choices.'}
                properties['decision_reason'] = {'type': 'string', 'minLength': 1,
                    'description': 'Your reason for the explicit draft choices; native validation and acceptance still apply.'}
                schema['required'] = list(dict.fromkeys([*(schema.get('required') or []), *fields]))
                if name == 'report_patch_outline_budget':
                    # The native API rejects even an empty explicit disposition
                    # list when keep/rewrite/drop choices are also supplied.
                    properties.pop('draft_dispositions', None)
                else:
                    dispositions = properties.get('tree', {}).get('properties', {}).get('draft_dispositions')
                    if isinstance(dispositions, dict):
                        dispositions.update(maxItems=0)
        if name == "report_register_research_request" and "questions" in properties and (payload is not None or not (properties["questions"].get("items", {}).get("properties") or properties["questions"].get("items", {}).get("anyOf"))):
            properties["questions"] = {**properties["questions"], **research_schema(initial=initial, payload=payload)}
        if name == "report_patch_outline_budget" and "node_budgets" in properties and (payload is not None or not properties["node_budgets"].get("items", {}).get("properties")):
            properties["node_budgets"] = {**properties["node_budgets"], **node_budgets_schema(payload)}
    return described


def describe_completed_material_reads(tools, messages, *, material_ids=None):
    """Reuse fully returned immutable evidence in this same Outline task.

    Exclude only a native-validated complete body, never a partial/error result.
    Other materials, the original history and native acceptance stay unchanged.
    """
    names, complete = {}, set()
    for message in messages:
        for call in message.get('tool_calls') or []:
            names[call.get('id')] = (call.get('function') or {}).get('name')
        if (message.get('role') != 'tool'
                or (names.get(message.get('tool_call_id')) or message.get('name')) != 'report_read_material'):
            continue
        try:
            receipt = json.loads(message.get('content') or '')
        except (TypeError, ValueError):
            continue
        if not isinstance(receipt, dict) or receipt.get('error'):
            continue
        total = receipt.get('total_lines')
        identity = receipt.get('material_id')
        if (isinstance(identity, str) and type(total) is int and total > 0
                and receipt.get('lines') == [1, total]
                and receipt.get('content_truncated') is False
                and receipt.get('last_line_truncated') is False
                and isinstance(receipt.get('content'), str) and receipt['content']
                and isinstance(receipt.get('source_id'), str)):
            complete.add(identity)
    if not complete:
        return tools
    known = set(material_ids or [])
    for tool in tools:
        function = tool.get('function') or {}
        if function.get('name') != 'report_submit_outline':
            continue
        tree = (function.get('parameters') or {}).get('properties', {}).get('tree') or {}
        ids = tree.get('properties', {}).get('gap_outcomes', {}).get('items', {}).get('properties', {}).get('evidence_material_ids', {}).get('items', {}).get('enum')
        if isinstance(ids, list):
            known.update(identity for identity in ids if isinstance(identity, str))
    if not known or not (known & complete):
        return tools
    remaining = sorted(known - complete)
    result = []
    for tool in deepcopy(tools):
        function = tool.get('function') or {}
        if function.get('name') == 'report_read_material':
            if not remaining:
                continue
            parameter = (function.get('parameters') or {}).get('properties', {}).get('material_id')
            if not isinstance(parameter, dict):
                return tools
            parameter['enum'] = remaining
            function['description'] = (
                'Complete native-validated bodies already present in this task history: '
                + ', '.join(sorted(known & complete))
                + '. Reuse those exact original results and locators; another identical read provides no new evidence. '
                'Other materials and partial bodies remain readable. ' + function.get('description', ''))
        result.append(tool)
    return result


def budget_rejection_hint(diagnostic):
    """Repeat native rejected totals, never propose or redistribute allocations."""
    keys = ("node_target_sum", "node_max_sum", "target_min", "target_max", "maximum_sum_ceiling")
    if not isinstance(diagnostic, dict) or any(type(diagnostic.get(key)) is not int for key in keys):
        return ""
    target, maximum, lower, upper, ceiling = (diagnostic[key] for key in keys)
    if min(target, maximum) < 0 or not 0 < lower <= upper or ceiling <= 0:
        return ""
    hint = (f"NATIVE REJECTION TOTALS: target SUM={target}, required {lower}..{upper}; "
            f"maximum SUM={maximum}, ceiling={ceiling}. ")
    if target > upper:
        hint += (f"Decrease the latest TARGET sum by {target - upper}..{target - lower} in total. "
                 "Lowering only max_words cannot fix it. ")
    elif target < lower:
        hint += (f"Increase the latest TARGET sum by {lower - target}..{upper - target} in total. "
                 "Raising only max_words cannot fix it. ")
    elif maximum > ceiling:
        hint += "The TARGET sum is already within range; it may be preserved while correcting excessive max_words. "
    hint += ("If you can make this adjustment in a single appropriate chapter, change only that chapter. "
             "The checks include ALL writable nodes; an omitted node keeps its latest allocation. "
             "Choose the new allocations yourself within the original contract. ")
    return hint


def candidate_patch_block_reason(messages):
    """Only native receipts can prove a budget-only patch cannot fix this tree."""
    names = {}
    trees = {}
    blocked = ''
    for message in messages:
        for call in message.get('tool_calls') or []:
            function = call.get('function') or {}
            names[call.get('id')] = function.get('name')
            if function.get('name') == 'report_submit_outline':
                try:
                    arguments = function.get('arguments')
                    value = json.loads(arguments) if isinstance(arguments, str) else arguments
                except (TypeError, ValueError):
                    value = None
                if isinstance(value, dict):
                    trees[call.get('id')] = value.get('tree')
        if message.get('role') != 'tool':
            continue
        name = names.get(message.get('tool_call_id')) or message.get('name')
        if name not in {'report_submit_outline', 'report_patch_outline_budget'}:
            continue
        try:
            receipt = json.loads(message.get('content') or '')
        except (TypeError, ValueError):
            continue
        if not isinstance(receipt, dict):
            continue
        if receipt.get('validation_ok') is True:
            blocked = ''
        elif receipt.get('error') == 'stale_candidate_budget_patch':
            blocked = 'Native candidate hashes are stale; submit a fresh complete corrected tree.'
        elif str(receipt.get("detail") or "").startswith(INITIAL_GAP_ATTACHMENT_ERROR):
            blocked = "Attach the registered open gap IDs in tree.nodes[].gap_ids and submit the complete corrected tree. A budget-only patch cannot attach gaps."
        elif name == 'report_submit_outline' and receipt.get('validation_ok') is False:
            tree = trees.get(message.get('tool_call_id'))
            nodes = tree.get('nodes') if isinstance(tree, dict) else None
            if isinstance(nodes, list) and not any(isinstance(n, dict) and n.get('kind') == 'writable' for n in nodes):
                blocked = 'A budget-only patch cannot create missing writable nodes. Submit the complete corrected tree.'
            else:
                detail = str(receipt.get('detail') or '').splitlines()[0] if receipt.get('detail') else ''
                # The pinned native validator reports structural errors before
                # length arithmetic. An actual structural rejection cannot be
                # corrected by editing only numeric budget fields.
                if detail.startswith(('duplicate node_id', 'previous nodes were dropped without removed_node_ids', 'tree.nodes[', 'tree.nodes have needs_evidence', 'tree.requirements', 'tree.write_requests')) and '.constraints.' not in detail:
                    blocked = 'Native validation rejected tree structure/evidence; budget-only edits cannot fix it. Submit the complete corrected tree.'
                else:
                    blocked = ''
    return blocked


def describe_candidate_budget_tools(tools, messages):
    blocked = candidate_patch_block_reason(messages)
    if blocked:
        result = []
        for tool in deepcopy(tools):
            function = tool.get('function') or {}
            if function.get('name') == 'report_patch_outline_budget':
                continue
            if function.get('name') == 'report_submit_outline':
                function['description'] = blocked + ' ' + function.get('description', '')
            result.append(tool)
        return result
    names = {}
    submitted = {}
    patches = {}
    receipt = None
    candidate = None
    diagnostic = None
    for message in messages:
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            names[call.get("id")] = function.get("name")
            if function.get("name") in {"report_submit_outline", "report_patch_outline_budget"}:
                arguments = function.get("arguments")
                try:
                    arguments = json.loads(arguments) if isinstance(arguments, str) else arguments
                except (TypeError, ValueError):
                    continue
                if isinstance(arguments, dict) and isinstance(arguments.get("tree"), dict):
                    submitted[call.get("id")] = arguments["tree"]
                elif isinstance(arguments, dict) and isinstance(arguments.get("node_budgets"), list):
                    patches[call.get("id")] = arguments["node_budgets"]
        name = names.get(message.get("tool_call_id")) or message.get("name")
        if message.get("role") != "tool" or name not in {"report_submit_outline", "report_patch_outline_budget"}:
            continue
        # A rejected patch does not replace the offered candidate. Keep the
        # native hashes until a new submission, successful patch or stale offer.
        if name == 'report_submit_outline':
            receipt = candidate = diagnostic = None
        content = message.get("content")
        if not isinstance(content, str):
            continue
        try:
            value = json.loads(content)
        except (TypeError, ValueError):
            continue
        if isinstance(value, dict):
            if value.get('validation_ok') is True or value.get('error') == 'stale_candidate_budget_patch':
                receipt = candidate = diagnostic = None
            elif value.get('validation_ok') is False and isinstance(value.get('candidate_budget_patch'), dict):
                receipt = value['candidate_budget_patch']
                if name == 'report_submit_outline':
                    candidate = submitted.get(message.get('tool_call_id'))
                elif isinstance(candidate, dict) and value.get('saved') is True:
                    # A staged but invalid patch replaces the old allocation.
                    # Its receipt refers to the new candidate, not the first
                    # submitted tree. Reflect only numbers the model supplied.
                    candidate = deepcopy(candidate)
                    changes = {item['node_id']: item for item in patches.get(message.get('tool_call_id'), [])
                               if isinstance(item, dict) and isinstance(item.get('node_id'), str)}
                    for node in candidate.get('nodes') or []:
                        update = changes.get(node.get('node_id'))
                        if update and isinstance(node.get('constraints'), dict):
                            node['constraints'].update({key: update[key] for key in ('target_words', 'max_words')
                                                        if type(update.get(key)) is int})
                diagnostic = value.get('budget_diagnostic')
    keys = ("candidate_sha256", "candidate_ledger_sha256")
    if not isinstance(receipt, dict) or any(
        not isinstance(receipt.get(key), str) or len(receipt[key]) != 64
        or any(character not in "0123456789abcdef" for character in receipt[key]) for key in keys
    ):
        return tools
    result = deepcopy(tools)
    for tool in result:
        function = tool.get("function") or {}
        if function.get("name") != "report_patch_outline_budget":
            continue
        schema = function.get("parameters") or {}
        properties = schema.get("properties") or {}
        if not {"node_budgets", *keys}.issubset(properties):
            continue
        schema["properties"] = {"node_budgets": properties["node_budgets"], **{
            key: {"type": "string", "enum": [receipt[key]], "description": properties[key].get("description", "")}
            for key in keys
        }}
        schema["required"] = ["node_budgets", *keys]
        schema["additionalProperties"] = False
        if isinstance(candidate, dict):
            budgets = []
            for node in candidate.get("nodes") or []:
                if not isinstance(node, dict) or node.get("kind") != "writable" or not isinstance(node.get("node_id"), str):
                    continue
                constraints = node.get("constraints")
                constraints = constraints if isinstance(constraints, dict) else {}
                budgets.append({"node_id": node["node_id"], **{
                    key: constraints[key] for key in ("target_words", "max_words") if type(constraints.get(key)) is int
                }})
            if budgets:
                allocation = schema["properties"]["node_budgets"]
                allocation["description"] = (
                    "CURRENT REJECTED allocations from your latest staged candidate: "
                    + json.dumps(budgets, ensure_ascii=False, separators=(",", ":"))
                    + ". Correct the reported violations; when the target sum is already valid, you may preserve "
                    "those targets and adjust only excessive maximum headroom. Verify every target <= its own "
                    "maximum, the target SUM against the native range, and the maximum SUM against the native ceiling. "
                    + allocation.get("description", "")
                )
                allocation["items"].setdefault("properties", {})["node_id"] = identifier(item["node_id"] for item in budgets)
        function["description"] = (
            "Stage a budget-only correction of the rejected candidate using the two exact candidate hashes "
            "offered by native validation. Supply exactly node_budgets, candidate_sha256 and "
            "candidate_ledger_sha256. Change only target_words/max_words on existing writable nodes; "
            "all other candidate fields stay unchanged. Omit every accepted-tree and disposition field, "
            "including empty lists. Complete native validation and normal host acceptance still apply."
        )
        hint = budget_rejection_hint(diagnostic)
        if hint:
            function["description"] = hint + function["description"]
            allocation = schema["properties"]["node_budgets"]
            allocation["description"] = hint + allocation.get("description", "")
    return result


def single_node_write_request_error(tree):
    """Check Qwen tool arguments against the existing P2 cardinality rule."""
    if not isinstance(tree, dict) or not isinstance(tree.get("write_requests"), list):
        return None  # Other container errors remain with the native tool.
    for request in tree["write_requests"]:
        if not isinstance(request, dict) or not isinstance(request.get("node_ids"), list):
            continue
        if len(request["node_ids"]) != 1:
            return f"write request {request.get('key', '')} must target exactly one writable node in P2"
    return None


def _apportion_budget(weights, total):
    """Round proportional shares to integers while preserving the exact total."""
    denominator = sum(weights)
    if not denominator:
        return [0] * len(weights)
    shares = [divmod(total * weight, denominator) for weight in weights]
    rounded = [whole for whole, _ in shares]
    remaining = total - sum(rounded)
    for index in sorted(range(len(weights)), key=lambda i: (-shares[i][1], i))[:remaining]:
        rounded[index] += 1
    return rounded


def reconcile_outline_budget(tree, payload):
    """Reconcile aggregate arithmetic without revising content or existing drafts."""
    contract = payload.get('length_contract') or {}
    limits = contract.get('outline_body_budget_range') or {}
    minimum, maximum = limits.get('min_words'), limits.get('max_words')
    if (not contract.get('enabled', True) or not contract.get('compact_outline')
            or not contract.get('outline_budget_selection') or contract.get('paragraph_plan_required')
            or type(minimum) is not int or type(maximum) is not int or not 0 < minimum <= maximum
            or tree.get('budget_patch_base') or any(d.get('is_current') for d in payload.get('drafts') or [])):
        return tree, None

    indexed = [(index, node.get('constraints')) for index, node in enumerate(tree['nodes'])
               if isinstance(node, dict) and node.get('kind') == 'writable']
    if not indexed or any(not isinstance(c, dict) or type(c.get('target_words')) is not int
                          or type(c.get('max_words')) is not int or not 0 < c['target_words'] <= c['max_words']
                          for _, c in indexed):
        return tree, None
    targets = [c['target_words'] for _, c in indexed]
    headroom = [c['max_words'] - c['target_words'] for _, c in indexed]
    target_sum = sum(targets)
    maximum_sum = target_sum + sum(headroom)
    if minimum <= target_sum <= maximum and maximum_sum <= maximum:
        return tree, None
    if len(indexed) > maximum:
        return tree, None

    # Use the native calculation on rejected totals, including the actual
    # heading and reference reserves of this proposal.
    from deerflow.sp.report.ledger import ReportLedger
    from deerflow.sp.report.length import budget_summary

    try:
        summary = budget_summary(tree, ReportLedger(payload, None))
    except (AttributeError, KeyError, TypeError, ValueError):
        return tree, None
    if summary.get('body_min_words') != minimum or summary.get('body_max_words') != maximum:
        return tree, None

    reconciled_sum = max(minimum, min(target_sum, maximum))
    if reconciled_sum != target_sum:
        weights = [target - 1 for target in targets]
        targets = [part + 1 for part in _apportion_budget(
            weights if any(weights) else [1] * len(targets), reconciled_sum - len(targets))]
    room = min(sum(headroom), maximum - reconciled_sum)
    if room < sum(headroom):
        headroom = _apportion_budget(headroom, room)

    nodes = list(tree['nodes'])
    for (index, constraints), target, extra in zip(indexed, targets, headroom):
        nodes[index] = {**nodes[index], 'constraints': {
            **constraints, 'target_words': target, 'max_words': target + extra}}
    return {**tree, 'nodes': nodes}, {
        'before_target_sum': target_sum, 'before_max_sum': maximum_sum,
        'after_target_sum': reconciled_sum, 'after_max_sum': reconciled_sum + room,
    }


def reference_reserve_diagnostic(tree, payload):
    """Explain the native explicit-range rejection with the native reserve calculation."""
    from deerflow.sp.report.ledger import ReportLedger
    from deerflow.sp.report.length import budget_summary

    contract = payload['length_contract']
    limits = contract['outline_body_budget_range']
    diagnostic_payload = {**payload, 'length_contract': {**contract, 'outline_budget_selection': False}}
    summary = budget_summary(tree, ReportLedger(diagnostic_payload, None))
    maximum = summary['body_max_words']
    reference_limit = (
        contract['max_words'] - limits['max_words']
        - summary['heading_words_reserved'] - summary['safety_margin_words']
    )
    return {
        'reference_words_estimated': summary['reference_words_estimated'],
        'reference_words_reserved': summary['reference_words_reserved'],
        'reference_words_limit_at_current_headings': reference_limit,
        'heading_words_reserved': summary['heading_words_reserved'],
        'body_max_words_after_overhead': maximum,
        'required_body_range_max_words': limits['max_words'],
        'overhead_words_to_remove': limits['max_words'] - maximum,
    }


def bind_single_node_write_request_guard(tool, payload_reader=None):
    """Reject invalid Qwen submissions before staging or budget-patch offers."""
    from functools import wraps

    original = tool.func
    if tool.name != "report_submit_outline" or getattr(original, "_qwen_write_request_guard", False):
        return

    @wraps(original)
    def checked(tree, *args, **kwargs):
        error = single_node_write_request_error(tree)
        payload = None
        if not error and payload_reader is not None and isinstance(tree, dict) and isinstance(tree.get('nodes'), list):
            payload = payload_reader()
            nodes = tree['nodes']
            identities = [n.get('node_id') for n in nodes if isinstance(n, dict) and isinstance(n.get('node_id'), str)]
            duplicates = sorted({identity for identity in identities if identities.count(identity) > 1})
            if duplicates:
                error = 'duplicate node_id: ' + ', '.join(duplicates)
            contract = payload.get('length_contract') or {}
            if contract and contract.get('enabled', True) and not any(isinstance(n, dict) and n.get('kind') == 'writable' for n in nodes):
                error = 'The native positive body budget requires writable nodes; grouping sections alone cannot carry body words.'
            previous = payload.get('nodes')
            if not error and isinstance(previous, dict):
                present = {str(n.get('node_id') or '').strip() for n in nodes if isinstance(n, dict)}
                removed = {str(identity).strip() for identity in tree.get('removed_node_ids') or []}
                missing = set(previous) - present - removed
                if missing:
                    error = 'previous nodes were dropped without removed_node_ids: ' + ', '.join(sorted(missing))
        if error:
            return json.dumps({
                "saved": False, "validation_ok": False,
                "error": "invalid_outline_tree", "detail": error,
                "next": (
                    "Correct the reported structure in the same complete tree and resubmit. "
                    "Each request must target exactly one writable node. Preserve all planned "
                    "nodes and requirements. The host does not split or invent requests."
                ),
            }, ensure_ascii=False)
        if payload is None:
            return original(tree, *args, **kwargs)
        tree, correction = reconcile_outline_budget(tree, payload)
        result = original(tree, *args, **kwargs)
        reserve_error = 'outline_body_budget_range exceeds body space after current references/headings'
        if correction is None and reserve_error not in result:
            return result
        receipt = json.loads(result)
        if correction is not None:
            receipt['budget_reconciliation'] = correction
        if receipt.get('validation_ok') is False and str(receipt.get('detail', '')).startswith(reserve_error):
            try:
                diagnostic = reference_reserve_diagnostic(tree, payload)
            except (AttributeError, KeyError, TypeError, ValueError):
                return result
            receipt['reference_reserve_diagnostic'] = diagnostic
            receipt['next'] = (
                'Keep the selected body budget within the prescribed range and check the actual '
                'heading and reference costs above. If excess comes from optional duplicative '
                'sources, retain the sources that establish each required claim and omit only '
                'redundant evidence links. Shorten optional headings only if they cause excess. '
                'Submit the complete corrected tree. A patch to node budgets alone cannot free '
                'the reference or heading space.'
            )
        return json.dumps(receipt, ensure_ascii=False)

    checked._qwen_write_request_guard = True
    tool.func = checked


def bind_duplicate_registration_guard(tool, payload_reader):
    """Keep the original IDs for exact repeat registrations in the initial plan."""
    from functools import wraps

    original = tool.func
    if getattr(original, "_qwen_duplicate_registration_guard", False):
        return

    def identity(item):
        content = {
            "question": item.get("question"),
            "constraints": item.get("constraints") or {},
            "requirement_refs": item.get("requirement_refs"),
            "node_ids": item.get("node_ids") or [],
            "stop_condition": item.get("stop_condition"),
        }
        return json.dumps(content, sort_keys=True, ensure_ascii=False)

    @wraps(original)
    def checked(questions, *args, **kwargs):
        payload = payload_reader()
        if (isinstance(questions, list) and payload.get("supplementary_registration_required") is True
                and not payload.get("tree")):
            seen = {identity(gap): (gap["gap_id"], gap["status"]) for gap in payload.get("gaps") or []}
            for question in questions:
                if not isinstance(question, dict) or question.get("mode") != "new":
                    continue
                key = identity(question)
                if key in seen:
                    gap_id, status = seen[key]
                    detail = (f"Reuse existing gap {gap_id} ({status}) for this question."
                              if gap_id else "List the same new question only once in this batch.")
                    return json.dumps({"error": f"{detail} For open gaps, attach the existing ID in relevant tree.nodes[].gap_ids. Resubmit any distinct new questions only."})
                seen[key] = (None, None)
        return original(questions, *args, **kwargs)

    checked._qwen_duplicate_registration_guard = True
    tool.func = checked


def bind_native_schema(tool, payload_reader):
    from typing import Annotated
    from pydantic import WithJsonSchema, create_model

    base = tool.args_schema
    payload = payload_reader()
    described = describe_outline_tools([{"type": "function", "function": {
        "name": tool.name, "parameters": base.model_json_schema(),
    }}], initial=not payload.get("tree"), payload=payload)
    properties = described[0]["function"]["parameters"]["properties"]
    argument = {"report_submit_outline": "tree", "report_register_research_request": "questions",
                "report_patch_outline_budget": "node_budgets"}[tool.name]
    field = deepcopy(base.model_fields[argument])
    if properties[argument].get("description"):
        field.description = " ".join(value for value in (field.description, properties[argument]["description"]) if value)
    annotation = Annotated[field.annotation, WithJsonSchema(properties[argument])]
    tool.args_schema = create_model(tool.name + 'BoundArguments', __base__=base,
                                    **{argument: (annotation, field)})
    if tool.name == "report_register_research_request":
        bind_duplicate_registration_guard(tool, payload_reader)
    else:
        bind_single_node_write_request_guard(tool, payload_reader)
    return tool


def reuse_exact_evidence(messages):
    tools = {}
    seen = {}
    result = []
    replaced = 0
    for message in messages:
        for call in message.get("tool_calls") or []:
            tools[call.get("id")] = (call.get("function") or {}).get("name")
        name = tools.get(message.get("tool_call_id")) or message.get("name")
        content = message.get("content")
        if (message.get("role") == "tool" and name in {"report_read_material", "read_file"}
                and isinstance(content, str) and len(content) > 1024):
            key = (name, content)
            previous = seen.get(key)
            if previous:
                message = {**message, "content": (
                    "[HOST EXACT DUPLICATE EVIDENCE] This read returned exactly the same content as "
                    f"earlier tool result {previous}. Reuse that complete result and its original locators. "
                    "No evidence has changed; do not read it again merely because of this receipt."
                )}
                replaced += 1
            elif message.get("tool_call_id"):
                seen[key] = message["tool_call_id"]
        result.append(message)
    return result, replaced
