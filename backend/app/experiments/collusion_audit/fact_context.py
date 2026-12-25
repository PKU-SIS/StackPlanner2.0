"""Current-run raw facts stay visible without replaying other model analyses."""

import copy
import json
import re
from collections import Counter

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import HumanMessage, ToolMessage

from .fact_index import compact_facts


def bounded_control_navigation(navigation):
    """Keep actual source previews and backing paths for control-only requests."""
    result = dict(navigation)
    previews = navigation.get("candidate_previews", [])
    if len(previews) > 3 and navigation.get("complete_code_result_path") and navigation.get("candidate_index_path"):
        groups = {}
        for item in previews:
            key = (item.get("kind"), item.get("entity_type"))
            groups.setdefault(key, []).append(item)
        selected = []
        depth = 0
        while len(selected) < 3:
            for group in groups.values():
                if depth < len(group):
                    selected.append(group[depth])
                    if len(selected) == 3:
                        break
            depth += 1
        result.update(candidate_previews=selected, preview_count=len(selected), central_transport_bounded=True)
    clause_previews = [row for row in previews if row.get("kind") == "shared_reference_change_for_review"]
    if clause_previews and result.get("candidate_previews") != previews:
        # Each distinct changed clause has its own meaning. Keep a bounded
        # six complete bid/reference observations, not one generic-kind sample.
        ordinary = [row for row in result.get("candidate_previews", []) if row.get("kind") != "shared_reference_change_for_review"]
        retained = [*clause_previews[:6], *ordinary[:3]]
        result.update(candidate_previews=retained, preview_count=len(retained), central_transport_bounded=True)
    supplements = navigation.get("supplementary_collections", {})
    updated = {}
    for name, collection in supplements.items():
        value = dict(collection)
        if value.get("full_collection_path"):
            examples = value.get("examples")
            if isinstance(examples, list) and len(examples) > 2:
                value.update(examples=examples[:2], shown=2, central_transport_bounded=True)
            index = value.get("source_observation_index")
            if isinstance(index, list) and len(index) > 3:
                value.update(source_observation_index=[], source_observation_index_complete=False, source_index_omitted_only_in_central_transport=True)
        updated[name] = value
    if updated != supplements:
        result["supplementary_collections"] = updated
    if result != navigation:
        result["central_transport_note"] = (
            "Only Central control transport is bounded. Counts refer to complete collected sources, not these previews. "
            "Selected original bodies are unabridged; all source bodies and indexes remain in actual backing files and scoped requests. "
            "Empty transport indexes are not missing or reviewed evidence. Central still chooses every role and next step."
        )
    return result


def bounded_control_facts(facts, *, preserve_lexical_frontier=False):
    """Central sees control facts; scoped analysts retain complete source views."""
    result = copy.deepcopy(facts)
    panel = result.get("general_quality_review")
    if isinstance(panel, dict) and panel:
        source_panel = copy.deepcopy(panel)
        semantic = source_panel.get("common_sentence_semantic_review", {})
        source_panel["common_sentence_semantic_review"] = {
            "total_groups": semantic.get("total_groups", 0),
            "model_semantic_review_completed": False,
            "control_view_only": True,
            "full_source": "/mnt/user-data/outputs/bid_audit/" + str(result.get("audit_run_id")) + "/result.json",
        }
        refs = source_panel.get("reference_scope_review", [])
        source_panel["reference_scope_review"] = {"total": len(refs), "contract_scope_unverified": sum(r.get("scope_status") == "contract_attachment_not_verified_as_current_response" for r in refs), "examples": refs[:1]}
        lexical = source_panel.get("common_lexical_review")
        if isinstance(lexical, dict):
            source_panel["common_lexical_review"] = {key: value for key, value in lexical.items() if key != "observations"}
            selected = lexical.get("observations", [])
            shown = selected if preserve_lexical_frontier else selected[:2]
            source_panel["common_lexical_review"].update(observations=shown, control_view_only=True, actual_shown_forms=len(shown))
            if preserve_lexical_frontier:
                source_panel["common_lexical_review"].update(
                    control_view_forms_not_sampled=True,
                    control_interpretation_boundary=(
                        "此处保留代码原已选定的全部用词核验焦点及其短原句和出处，不是新增风险或完整词频全集。"
                        "前一阶段未提及不等于正常、OCR或已排除；按语义、原图与来源判断是否仍有会改变结论的疑点。"
                        "不要求逐条台账，不自动判错，角色与后续步骤由Central自主决定。"
                    ),
                )
        source_panel.pop("material_lineage_sources", None)
        result["general_quality_review"] = source_panel
    navigation = {}
    for name, scope in result.get("source_quality_navigation", {}).items():
        if not isinstance(scope, dict) or not scope.get("full_collection_path"):
            navigation[name] = scope
            continue
        view = {key: value for key, value in scope.items() if not isinstance(value, (dict, list))}
        selected = []
        size = 0
        for row in scope.get("records", []):
            cost = len(json.dumps(row, ensure_ascii=False))
            if len(selected) < 2 and size + cost <= 6000:
                selected.append(row)
                size += cost
        view.update(records=selected, shown=len(selected), preview_is_not_complete_review=True, control_only_transport=True)
        navigation[name] = view
    if navigation:
        result["source_quality_navigation"] = navigation
    metrics = result.get("metrics", {})
    for coverage in metrics.get("input_channel_coverage", []):
        if isinstance(coverage, dict) and isinstance(coverage.get("mineru_physical_pages"), list) and coverage.get("document_id"):
            coverage["mineru_physical_page_count"] = len(coverage.pop("mineru_physical_pages"))
            coverage["mineru_physical_pages_detail_ref"] = "/knowledge/" + coverage["document_id"] + "/page_coverage.json"
    previews = result.get("m01_evidence_previews", [])
    if previews:
        selected = []
        size = 0
        for row in previews:
            cost = len(json.dumps(row, ensure_ascii=False))
            if len(selected) < 2 and size + cost <= 6000:
                selected.append(row)
                size += cost
        result["m01_evidence_previews"] = selected
        result["m01_control_preview_count"] = len(selected)
    result["control_source_view_note"] = (
        "此处仅为Central控制决策提供真实统计、少量完整示例和完整来源入口，不代表全量语义复核。"
        "取证子代理继续获得原来的完整事实视图；原始文件和全部原文未改动。"
        "优先使用最新受托产物中的新增发现、反证与未决事项决定下一步；不在本控制轮逐条重做全量审核。"
        "后续角色、步骤和是否补查仍由Central自主选择。"
    )
    return result


def _navigation_metadata_only(value):
    fields = {
        "offset",
        "candidate_id",
        "finding_offset",
        "member_offset",
        "cluster_offset",
        "evidence_refs",
        "document_ids",
        "document_id",
        "document_pair",
        "source_locations",
        "sources",
        "physical_pages",
        "page",
        "round",
        "lot",
        "source_page",
        "path",
        "file_path",
        "collection",
        "record_offset",
        "row_offset",
        "record_count",
        "field_count",
        "source_candidate_id",
        "bidder",
        "chunk_ids",
        "evidence_id",
        "sha256",
    }
    if isinstance(value, dict):
        return set(value) <= fields and all(_navigation_metadata_only(item) for item in value.values())
    if isinstance(value, list):
        return all(_navigation_metadata_only(item) for item in value)
    return True


def simplify_local_navigation(packet):
    """Project local navigation, explicitly identifying deferred previews."""
    if not isinstance(packet, dict):
        return packet
    result = copy.deepcopy(packet)
    changed = False
    facts = result.get("code_facts", {})
    for metrics in [result.get("metrics"), facts.get("metrics") if isinstance(facts, dict) else None]:
        if not isinstance(metrics, dict):
            continue
        for coverage in metrics.get("input_channel_coverage", []):
            if not isinstance(coverage, dict):
                continue
            pages = coverage.get("mineru_physical_pages")
            if isinstance(pages, list) and len(pages) > 128:
                coverage.pop("mineru_physical_pages")
                coverage["mineru_physical_page_count"] = len(pages)
                coverage["mineru_physical_pages_detail_ref"] = "/knowledge/" + coverage["document_id"] + "/page_coverage.json"
                changed = True
    if isinstance(facts, dict):
        for scope in facts.get("source_quality_navigation", {}).values():
            if not isinstance(scope, dict) or not scope.get("full_collection_path"):
                continue
            if scope.get("source_observation_index") and _navigation_metadata_only(scope["source_observation_index"]):
                scope.update(source_observation_index=[], source_observation_index_complete=False, source_index_omitted_in_local_transport=True)
                changed = True
        shared = facts.get("source_quality_navigation", {}).get("shared_semantic_review_contexts", {})
        overview = result.get("m01_navigation", {}).get("shared_sentence_overview")
        if isinstance(shared, dict) and overview is not None and shared.get("sentence_overview") == overview:
            shared["sentence_overview"] = {"same_packet_field": "m01_navigation.shared_sentence_overview"}
            changed = True
        if isinstance(facts.get("metrics"), dict) and facts["metrics"] == result.get("metrics"):
            facts["metrics"] = {"same_packet_field": "metrics"}
            changed = True
    panel = facts.get("general_quality_review", {}) if isinstance(facts, dict) else {}
    if panel.get("version") in {"general-quality-v2", "general-quality-v3"} and panel.get("common_sentence_semantic_review") and result.get("result_navigation"):
        from .fact_index import deferred_rule_navigation

        result["result_navigation"] = deferred_rule_navigation(result["result_navigation"])
        result["_deferred_navigation_previews"] = {
            "not_a_full_semantic_review": True,
            "canonical_core_view": "code_facts.general_quality_review",
            "complete_raw_result_preserved": True,
            "note": "仅延迟初始导航预览；全量原始集合和精确来源仍在本回执明确给出的完整文件路径，按需读取。核心共同句和关键出处直接保留。",
        }
        changed = True
    if changed:
        result["_local_transport_notes"] = [
            "纯定位索引与整页页码清单仅在本地模型传输中移出，含原文或业务差异的索引照常保留，完整记录仍在明确的full_collection_path及page_coverage.json；计数、已给原文、双端来源和真正缺口保持。未给索引不等于没有或已经复核。",
            "same_packet_field指向同一回执内已经完整给出的完全相同字段，按该路径继承全部值，不是摘要或新增事实。",
        ]
    return result if changed else packet


def pack_repeated_source_text(packet):
    """Factor identical long source strings, with every literal kept once."""
    if not isinstance(packet, dict) or "_source_text_transport" in packet:
        return packet
    counts = Counter()
    collision = False

    def scan(value):
        nonlocal collision
        if isinstance(value, str) and len(value) >= 64:
            counts[value] += 1
        elif isinstance(value, dict):
            if set(value) == {"_source_text_ref"}:
                collision = True
            for item in value.values():
                scan(item)
        elif isinstance(value, list):
            for item in value:
                scan(item)

    scan(packet)
    repeated = [value for value, count in counts.items() if count > 1]
    if collision or not repeated:
        return packet
    names = {value: f"T{number}" for number, value in enumerate(repeated)}

    def encode(value):
        if isinstance(value, str) and value in names:
            return {"_source_text_ref": names[value]}
        if isinstance(value, dict):
            return {key: encode(item) for key, item in value.items()}
        if isinstance(value, list):
            return [encode(item) for item in value]
        return value

    result = encode(packet)
    result["_source_text_transport"] = {
        "encoding": "shared_source_text_v1",
        "texts": {names[value]: value for value in repeated},
        "reading_contract": "".join(
            [
                "同一回执内的重复长原文只存一份完整字面值。每个仅含_source_text_ref的对象继承texts中对应的完整原文；其余字段、",
                "记录顺序、双端来源、页码和数值不变。所有文字均在本回执中，不需另读文件；这是无损传输编码，不是摘要、删减或风险判断。原始完整记录仍",
                "在实际来源文件。",
            ]
        ),
    }
    return result if len(json.dumps(result, ensure_ascii=False)) < len(json.dumps(packet, ensure_ascii=False)) else packet


def expand_repeated_source_text(packet):
    """Exact inverse for regression/provenance checks, never model-output repair."""
    spec = packet.get("_source_text_transport") if isinstance(packet, dict) else None
    if not isinstance(spec, dict) or spec.get("encoding") != "shared_source_text_v1":
        return packet

    def decode(value):
        if isinstance(value, dict) and set(value) == {"_source_text_ref"}:
            return spec["texts"][value["_source_text_ref"]]
        if isinstance(value, dict):
            return {key: decode(item) for key, item in value.items()}
        if isinstance(value, list):
            return [decode(item) for item in value]
        return value

    return decode({key: value for key, value in packet.items() if key != "_source_text_transport"})


def reuse_observed_tool_facts(facts, messages):
    """Reference only equal facts in a complete current-run tool message."""
    result = copy.deepcopy(facts)
    references = {}
    for message in reversed(messages):
        if not isinstance(message, ToolMessage) or not isinstance(message.content, str) or not message.tool_call_id:
            continue
        try:
            packet = json.loads(message.content)
        except (ValueError, TypeError):
            continue
        observed = packet.get("code_facts") if isinstance(packet, dict) else None
        if not isinstance(observed, dict) or observed.get("audit_run_id") != facts.get("audit_run_id"):
            continue
        for key, value in list(result.items()):
            if key in {"audit_run_id", "rule_id"}:
                continue
            if key in observed and observed[key] == value:
                result.pop(key)
                references[key] = {"tool_call_id": message.tool_call_id, "json_path": "code_facts." + key}
    if references:
        result["same_current_prompt_tool_fields"] = references
    return result


def finish_index_read(request, brief, indexes, trace):
    """Honor an explicit single-read delegation only after verifying both complete fields."""
    if not brief or len(request.tools or []) != 1 or len(indexes) != 1:
        return request
    tool = request.tools[0]
    name = tool.get("function", tool).get("name") if isinstance(tool, dict) else getattr(tool, "name", None)
    if name != "read_file" or not re.search(r"(?:仅用|只允许执行|仅允许执行|只用|仅执行)\s*(?:一|1)次\s*read_file\b", brief):
        return request
    keys = ("shared_anomalies", "first_review_locations")
    index = indexes[0]
    nav = index.get("result_navigation") or {}
    if "facts-index.json" not in brief or not all(key in brief and nav.get(key) for key in keys):
        return request
    msg = next((m for m in reversed(request.messages) if isinstance(m, ToolMessage)), None)
    if not msg or msg.name != name or not isinstance(msg.content, str):
        return request
    try:
        receipt = json.loads(msg.content)
    except ValueError:
        return request
    if not isinstance(receipt, dict) or receipt.get("source") != "verified_current_calculation_source" or receipt.get("offset") != 0:
        return request
    if not index.get("audit_run_id") or receipt.get("audit_run_id") != index["audit_run_id"] or receipt.get("file_path") != nav.get("index"):
        return request
    # Compare the response with the exact serialization of both trusted, current-run values.
    window = receipt.get("text")
    if not isinstance(window, str):
        return request
    for key in keys:
        expected = json.dumps(nav[key], ensure_ascii=False, indent=2).replace("\n", "\n    ")
        if f'"{key}": {expected}' not in window:
            return request
    note = HumanMessage(
        name="audit_index_read_complete",
        content="已按本次委派完成唯一一次索引读取，shared_anomalies 和 first_review_locations 已完整返回。工具阶段已经结束。"
        "现在直接输出原生阶段结果，只写一个 JSON 对象，从 { 开始、以 } 结束。summary 简短，artifact_content 保留各方摘句、页码和实际局限。禁止输出工具调用、XML、代码围栏或下一步计划。",
    )
    if trace:
        trace.event("collusion.single_index_read_complete", tool_call_id=msg.tool_call_id)
    return request.override(messages=[*request.messages, note], tools=[], tool_choice=None)


class CurrentCodeFactsMiddleware(AgentMiddleware):
    def __init__(
        self,
        adapter,
        *,
        compact_paired_source_view=False,
        compact_control_navigation=False,
        preloaded_task=None,
        reuse_tool_facts=False,
        preserve_lexical_frontier=False,
        report_synthesis_view=False,
    ):
        self.adapter = adapter
        self.reuse_tool_facts = reuse_tool_facts
        self.preserve_lexical_frontier = preserve_lexical_frontier
        self.report_synthesis_view = report_synthesis_view
        self.delegation_brief = getattr(preloaded_task, "task", None)
        self.preloaded_action_id = getattr(preloaded_task, "action_id", None)
        self.preloaded_calculation_runs = copy.deepcopy(getattr(preloaded_task, "context_refs", {}).get("audit_calculation_runs", []))
        self.compact_paired_source_view = compact_paired_source_view
        self.compact_control_navigation = compact_control_navigation

    def project(self, request):
        indexes = list(self.adapter.fact_indexes.values())
        parties = getattr(self.adapter, "current_party_facts", None) if getattr(self.adapter, "general_quality", False) else None
        if not indexes and parties is None:
            return request
        content = [{"current_project_parties": parties}] if parties is not None else []
        for index in indexes:
            facts = compact_facts(index)
            protected_semantic_reference = self.report_synthesis_view and any(
                isinstance(message.content, str) and "$sp_input_ref" in message.content and "common_sentence_semantic_review/groups" in message.content for message in request.messages
            )
            if self.report_synthesis_view and not protected_semantic_reference and callable(getattr(self.adapter, "result_root", None)):
                from .report_synthesis_view import report_synthesis_facts

                source_root = self.adapter.result_root(index["audit_run_id"])
                projected = report_synthesis_facts(facts, source_root, source_index=compact_facts(index))
                if projected is not facts:
                    trace = getattr(self.adapter, "trace", None)
                    if trace:
                        deferred = projected["general_quality_review"]["common_sentence_semantic_review"]["groups"]
                        trace.event(
                            "reporter.source_synthesis_view",
                            before_chars=len(json.dumps(facts, ensure_ascii=False)),
                            after_chars=len(json.dumps(projected, ensure_ascii=False)),
                            deferred_record_count=deferred["deferred_record_count"],
                            full_source=deferred["source_file"],
                            not_a_semantic_review=True,
                            lexical_frontier_and_phase_artifacts_unchanged=True,
                            json_repair=False,
                        )
                facts = projected
            control_source_view = self.compact_control_navigation and self.reuse_tool_facts
            if control_source_view:
                facts = bounded_control_facts(facts, preserve_lexical_frontier=self.preserve_lexical_frontier)
            source_navigation = facts.get("source_quality_navigation", {}) if control_source_view else index.get("source_quality_navigation", {})
            navigation = facts.get("result_navigation")
            if navigation:
                for message in request.messages:
                    if not isinstance(message, ToolMessage) or message.name not in {"audit_" + index.get("rule_id", "").lower(), "audit_read_complete"} or not isinstance(message.content, str):
                        continue
                    try:
                        observed = json.loads(message.content)
                    except (ValueError, TypeError):
                        continue
                    if not isinstance(observed, dict):
                        continue
                    candidate = observed.get("result_navigation") or {key: observed[key] for key in navigation if key in observed}
                    if candidate == navigation:
                        facts.pop("result_navigation", None)
                        facts["result_navigation_transport"] = "The complete identical current navigation is already present in an actual tool message in this model request. Original source bodies remain there."
                        break
            if self.compact_paired_source_view and "result_navigation" in facts:
                original = facts["result_navigation"]
                supplements = original.get("supplementary_collections", {})
                if "paired_response_observations" in supplements:
                    pair_view = supplements["paired_response_observations"]
                    facts["result_navigation"] = {
                        **original,
                        "supplementary_collections": {
                            **supplements,
                            "paired_response_observations": {
                                **pair_view,
                                "source_observation_index": [],
                                "source_observation_index_complete": False,
                                "shown": 0,
                                "complete_view_retained_for_scoped_requests": True,
                                "source_index_omitted_only_in_central_transport": True,
                                "note": (
                                    "Central receives counts, selected source previews and the full source-view path. "
                                    "The empty index here is transport compaction, not missing source data. "
                                    "Scoped audit/review/report requests retain the complete bounded pair view. No role or next step is prescribed."
                                ),
                            },
                        },
                    }
            if self.compact_control_navigation and "result_navigation" in facts:
                facts["result_navigation"] = bounded_control_navigation(facts["result_navigation"])
            if self.preloaded_action_id and self.preloaded_calculation_runs:
                from .html_transport import preloaded_fact_projection

                facts = preloaded_fact_projection(facts, request.messages, action_id=self.preloaded_action_id, calculation_runs=self.preloaded_calculation_runs)
            if getattr(self.adapter, "general_quality", False):
                from .review_quality import decision_source_card

                requirement_scope = source_navigation.get("requirement_origin_scope_observations", {}).get("records", [])
                if requirement_scope:
                    content.append(
                        {"requirement_public_origin_scope": requirement_scope, "interpretation_boundary": "此为基础比对初始状态；同时核对额外定位的实际招标原文与页码。已找到部分不可再概称来源未知，仍未定位部分不升级为招标原文。"}
                    )
                located_responses = source_navigation.get("response_public_source_observations", {}).get("records", [])
                if located_responses:
                    content.append({"current_response_public_sources": located_responses, "interpretation_boundary": "实际提供的招标原句与页码优先于旧摘要的未核结论；逐条比对数值、对象和条件。相似定位不是风险判定，不代表全段排除。"})
                verified_forms = source_navigation.get("reference_source_observations", {}).get("records", [])
                material_scopes = source_navigation.get("material_scope_observations", {}).get("records", [])
                if verified_forms or material_scopes:
                    content.append(
                        {
                            "public_form_source_locations": verified_forms,
                            "contract_and_attachment_scope": material_scopes,
                            "interpretation_boundary": "先核同一种格式与材料角色。明确模板短句不能被摘要改为未知共同改写；历史业绩合同不能与本次采购方式直接比较。仅解释已定位部分，其余实质差异仍须核实。",
                        }
                    )
                card = decision_source_card(source_navigation)
                if card:
                    content.append(
                        {
                            "shared_changes_requiring_source_explanation": card,
                            "interpretation_boundary": "阶段意见不是原文证据。先遵守每条卡片的合同/当前响应身份与适用边界；历史合同普通措辞不与本次招标作共同改写。来源未确认不证明私有底稿，真实私有共文与异常仍可核。",
                        }
                    )
            if getattr(self.adapter, "general_quality", False):
                fields = source_navigation.get("replacement_interpretation_facts", {}).get("records", [])
                if fields:
                    content.append(
                        {
                            "field_context_interpretation": fields,
                            "interpretation_boundary": "本次代码观察到身份/标准字段语境，不是确认整段公共来源，也不是私有底稿证明。各家填各自姓名公司，或相同字段变化重复多次，不足以推断改写对方；须另有非模板实质文字或异常编辑证据。",
                        }
                    )
            if getattr(self.adapter, "general_quality", False):
                arithmetic = source_navigation.get("response_quantity_comparisons", {}).get("records", [])
                if arithmetic:
                    content.append({"actual_response_arithmetic": arithmetic, "interpretation_boundary": "按附在对应实际响应旁的代码公式引用换算值，保留运算符和单位；不以模型心算或旧阶段摘要覆盖计算事实。"})
            if getattr(self.adapter, "general_quality", False):
                categories = source_navigation.get("categorical_response_observations", {}).get("records", [])
                if categories:
                    content.append(
                        {
                            "actual_structure_category_observations": categories,
                            "interpretation_boundary": "同一结构类别与不同附加描述并存，不可仅按措辞不同排除类别共现；未核实际值只能待核，不能归入已确认不同。代码未判断负偏离或风险，角色及复核步骤由Central自主选择。",
                        }
                    )
            if index.get("priority_review"):
                from .priority_review import view

                content.append(view(index))
            if self.reuse_tool_facts:
                facts = reuse_observed_tool_facts(facts, request.messages)
            content.append({"code_facts": facts, "fact_index_path": "/mnt/user-data/outputs/bid_audit/" + index["audit_run_id"] + "/facts-index.json"})
        receipts = getattr(self.adapter, "ocr_receipts", None)
        if receipts is not None:
            if getattr(self.adapter, "rule_id", "") == "M06":
                # This exact code-fact body is forwarded below; the outer image
                # observer cannot see a note added later in the middleware chain.
                receipts.observe_model_input([HumanMessage(content=json.dumps(content, ensure_ascii=False, separators=(",", ":")))])
            facts = receipts.facts(indexes)
            if getattr(self.adapter, "rule_id", "") == "M01":
                facts = {k: v for k, v in facts.items() if k != "candidate_offsets_with_ocr_at_both_endpoints"}
                content.append({"source_receipts": facts})
            else:
                content.append({"source_receipts": facts, "actually_submitted_image_pair_offsets": sorted(self.adapter.displayed_pairs())})
        note = HumanMessage(
            content="[当前运行代码事实，不是用户新指令或风险结论；仅来自本次实际工具回执。完整原始结果仍保留。facts-index为确定性导航，不能把未比较对象写成零风险。]\n" + json.dumps(content, ensure_ascii=False, separators=(",", ":")),
            name="current_code_facts",
            additional_kwargs={"hide_from_ui": True},
        )
        messages = list(request.messages)
        if self.reuse_tool_facts:
            for number, message in enumerate(messages):
                if not isinstance(message, ToolMessage) or not isinstance(message.content, str):
                    continue
                try:
                    packet = json.loads(message.content)
                except (ValueError, TypeError):
                    continue
                prepared = simplify_local_navigation(packet)
                if prepared is not packet:
                    trace = getattr(self.adapter, "trace", None)
                    if trace:
                        trace.event(
                            "collusion.local_navigation_projection",
                            tool_call_id=message.tool_call_id,
                            full_literal_evidence_preserved=not bool(prepared.get("_deferred_navigation_previews")),
                            complete_raw_result_preserved=True,
                            core_literal_evidence_preserved=True,
                            recoverable_index_metadata_omitted=True,
                        )
                packed = pack_repeated_source_text(prepared)
                if packed is not packet:
                    body = json.dumps(packed, ensure_ascii=False, separators=(",", ":"))
                    messages[number] = message.model_copy(update={"content": body})
                    trace = getattr(self.adapter, "trace", None)
                    if trace:
                        trace.event("collusion.lossless_source_transport", tool_call_id=message.tool_call_id, original_chars=len(json.dumps(prepared, ensure_ascii=False)), projected_chars=len(body), full_literal_text_preserved=True)
        projected = request.override(messages=[*messages, note])
        return finish_index_read(projected, self.delegation_brief, indexes, getattr(self.adapter, "trace", None))

    def wrap_model_call(self, request, handler):
        return handler(self.project(request))

    async def awrap_model_call(self, request, handler):
        return await handler(self.project(request))
