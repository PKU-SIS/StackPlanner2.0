"""Source-grounded generic review signals. No project answers or risk verdicts."""

import html
import re
from collections import Counter, defaultdict
from decimal import Decimal, localcontext
from itertools import combinations

VERSION = "general-quality-v3"
_LINEAGE_CACHE = []


def _pages(row):
    return [p for p in (row.get("physical_pages") or [row.get("page")]) if type(p) is int]


def _lineage_anchors(rows):
    for original, anchors in _LINEAGE_CACHE:
        if original is rows:
            return anchors
    anchors = []
    for row in rows:
        text = row.get("text", "")
        pages = _pages(row)
        if not pages:
            continue
        role = None
        if re.search(
            r"^\s*[\[【]?(?:(?:第[一二三四五六七八九十百\d]+(?:部分|章)|[一二三四五六七八九十百]+[、.．])[^\n]{0,35}?(?:响应表|响应|技术(?:服务)?方案)|对采购需求条款的具体响应)[》】\]\s]*(?:[（(][^\n）)]{1,15}[）)])?\s*$",
            text,
            re.M,
        ):
            role = "current_response_heading"
        elif (
            re.search(r"<t[dh]\b[^>]*>\s*甲方\s*</t[dh]>\s*<t[dh]\b[^>]*>[^<]{1,120}</t[dh]>\s*<t[dh]\b[^>]*>\s*乙方\s*</t[dh]>", row.get("raw", text), re.I)
            or (re.search(r"合同编号\s*[:：]", text) and re.search(r"甲方\s*[:：]", text))
            or (re.search(r"采购合同|合同书|签订本合同", text) and re.search(r"甲方\s*[:：]", text) and re.search(r"乙方\s*[:：]", text))
        ):
            role = "contract_attachment_identity"
        if role:
            anchors.append(
                {
                    "anchor_page": min(pages),
                    "material_role": role,
                    "anchor_quote": row.get("raw", text)[:1800],
                    "source_channel": row.get("source_channel"),
                    "chunk_ids": row.get("chunk_ids", []),
                }
            )
    anchors.sort(key=lambda r: r["anchor_page"])
    _LINEAGE_CACHE.append((rows, anchors))
    if len(_LINEAGE_CACHE) > 8:
        del _LINEAGE_CACHE[0]
    return anchors


def material_lineage(rows, source):
    pages = _pages(source)
    candidates = [r for r in _lineage_anchors(rows) if pages and r["anchor_page"] <= min(pages)]
    anchor = candidates[-1] if candidates else {"material_role": "unresolved", "anchor_page": None, "anchor_quote": ""}
    return {
        **anchor,
        "current_procurement_scope_verified": False,
        "boundary_status": "nearest_explicit_cover_or_response_heading; chapter continuity requires review",
        "note": "合同封面与当前项目清单逐项核对；历史合同的普通文字不能描述为共同修改本次招标。历史附件仍可检查私有信息、异常错误和共源，不能整体排除。",
    }


def source_identity_contexts(candidate, by_doc):
    """Bind literal source identity to a passage, without deciding its origin/risk."""
    contexts = []
    seen = set()
    for source in candidate.get("evidence", []):
        doc = source.get("document_id")
        if doc not in by_doc or doc in seen:
            continue
        seen.add(doc)
        lineage = material_lineage(by_doc[doc], source)
        cells = [html.unescape(re.sub(r"<[^>]+>", "", cell)).strip() for cell in re.findall(r"<t[dh]\b[^>]*>([\s\S]*?)</t[dh]>", lineage.get("anchor_quote", ""), re.I)]
        parties = {}
        if lineage["material_role"] == "contract_attachment_identity":
            for label in ("甲方", "乙方"):
                for index, cell in enumerate(cells[:-1]):
                    if cell.rstrip("：:") == label and cells[index + 1] and not re.fullmatch(r"[_—\-\s]+", cells[index + 1]):
                        parties[label] = cells[index + 1]
                        break
                if label not in parties:
                    match = re.search(label + r"\s*[:：]\s*([^\n<；;]{2,120})", lineage.get("anchor_quote", ""))
                    if match:
                        parties[label] = match[1].strip()
        contexts.append(
            {
                "document_id": doc,
                "candidate_physical_pages": _pages(source),
                "material_role": lineage["material_role"],
                "anchor_physical_page": lineage.get("anchor_page"),
                "anchor_chunk_ids": lineage.get("chunk_ids", []),
                "literal_contract_party_cells": parties,
                "current_procurement_scope_verified": False,
                "note": "最近来源锚点及原始甲乙方字段；章节连续性仍须核对相邻原页。客户的合同格式/联系人不是投标人之间私有底稿的证明。",
            }
        )
    customers = [r["literal_contract_party_cells"].get("甲方") for r in contexts]
    same = len(contexts) >= 2 and all(customers) and len({re.sub(r"\s+", "", value) for value in customers}) == 1
    relation = {
        "same_contract_customer_observed": bool(same) if len(contexts) >= 2 and all(customers) else None,
        "risk_verdict": None,
        "interpretation": "同一甲方可解释普通历史合同的验收/付款/考核/违约金格式；若主张异常须另核相同非模板新增或真实共错。本次招标零命中不证明合同正文为本次自撰；也不自动排除全部历史附件。",
    }
    return contexts, relation


def repeated_literal(raw, token):
    # Whitespace and line wrapping may be removed; sentence punctuation must not.
    return token in re.sub(r"\s+", "", raw)


def bidder_aliases(docs):
    aliases = defaultdict(set)
    for doc in docs:
        full = doc.get("bidder", "").strip()
        if not full:
            continue
        aliases[full].add(full)
        stem = re.sub(r"(?:有限责任公司|股份有限公司|有限公司)$", "", full)
        aliases[stem].add(full)
        # Administrative prefix + distinctive brand + business descriptor.
        tail = re.sub(r"^.{2,10}?(?:市|县|区)", "", stem)
        business = re.match(
            r"(.{2,8}?)(物业|保安|科技|医疗|清洁|环境|建设|设备)(?:管理|服务|工程)?$",
            tail,
        )
        if business:
            aliases[business[1] + business[2]].add(full)
    return {k: sorted(v) for k, v in aliases.items() if len(k) >= 4}


def name_residuals(docs, by_doc):
    result = []
    seen = set()
    for doc in docs:
        peers = [d for d in docs if d.get("round") == doc.get("round") and d.get("lot") == doc.get("lot")]
        aliases = bidder_aliases(peers)
        for b in by_doc.get(doc["id"], []):
            text = b.get("text", "")
            for alias, owners in sorted(aliases.items(), key=lambda kv: -len(kv[0])):
                if len(owners) != 1 or owners[0] == doc.get("bidder"):
                    continue
                for m in re.finditer(re.escape(alias), text):
                    lo = max(0, m.start() - 120)
                    hi = min(len(text), m.end() + 180)
                    quote = text[lo:hi]
                    if re.search(
                        r"履历|工作经历|工作经验证明|曾.{0,30}(?:任职|担任|工作)|社保|参保|缴费",
                        quote,
                    ):
                        role = "past_employment_or_relationship"
                    elif re.search(
                        re.escape(alias) + r"\s*(?:将|拟|负责|承诺|提供|采用|使用|承担|执行|安排)",
                        text[m.start() : hi],
                    ):
                        role = "other_bidder_as_execution_subject"
                    else:
                        role = "other_bidder_name_requires_role_review"
                    ident = (
                        doc["id"],
                        owners[0],
                        tuple(_pages(b)),
                        re.sub(r"\s+", "", quote),
                    )
                    if ident in seen:
                        continue
                    seen.add(ident)
                    result.append(
                        {
                            "kind": "competitor_name_residual",
                            "document_id": doc["id"],
                            "bidder": doc.get("bidder"),
                            "mentioned_bidder": owners[0],
                            "matched_alias": alias,
                            "context_role": role,
                            "risk_verdict": None,
                            "evidence": [
                                {
                                    "document_id": doc["id"],
                                    "bidder": doc.get("bidder"),
                                    "page": b.get("page"),
                                    "physical_pages": _pages(b),
                                    "chunk_ids": b.get("chunk_ids", []),
                                    "quote": quote,
                                    "source_channel": b.get("source_channel"),
                                }
                            ],
                            "review_note": "核对原图、当前方案/历史任职/合同客户角色。简称命中不是串通结论；执行主体错置应优先复核，历史任职不能直接认定本次共用人员。",
                        }
                    )
    return result


def semantic_focus(rows, max_chars=45000):
    groups = []
    omitted = []
    size = 0
    seen = set()
    for offset, row in enumerate(rows):
        a = row.get("text_a", "")
        b = row.get("text_b", "")
        key = (row.get("document_a"), row.get("document_b"), a, b)
        if key in seen:
            continue
        seen.add(key)
        if not a or not b:
            continue
        item = {
            "offset": offset,
            "text_a": a,
            "text_b": b,
            "evidence": [
                {
                    k: v
                    for k, v in e.items()
                    if k
                    in {
                        "document_id",
                        "bidder",
                        "page",
                        "physical_pages",
                        "chunk_ids",
                        "source_channel",
                    }
                }
                for e in row.get("evidence", [])
            ],
            "risk_verdict": None,
            "check": "共同句本身的错字、语病、术语/主语偏移及同文件其他写法；不要仅检查两端差异。",
        }
        if size + len(a) + len(b) > max_chars:
            omitted.append(offset)
            continue
        groups.append(item)
        size += len(a) + len(b)
    return {
        "total_groups": len(seen),
        "groups": groups,
        "omitted_offsets": omitted,
        "model_semantic_review_completed": False,
        "note": "可用不是已读。按实际复核分组交接新增发现/已排除/待核，不要求逐条台账或固定角色。所有原句仍保存在完整集合。",
    }


def total_budget_sources(rows, doc_id):
    out = []
    seen = set()
    pattern = re.compile(r"(?:采购包预算金额|采购预算(?:金额)?|预算金额|采购包预算)\s*[（(]?(万元|元)?[)）]?\s*[:：]?\s*([\d,，]+(?:\.\d+)?)\s*(万元|元)?")
    for row in rows:
        for m in pattern.finditer(row.get("text", "")):
            unit = m[3] or m[1]
            if not unit:
                continue
            value = Decimal(m[2].replace(",", "").replace("，", "")) * (10000 if unit == "万元" else 1)
            sig = (str(value), tuple(_pages(row)))
            if value <= 0 or sig in seen:
                continue
            seen.add(sig)
            out.append(
                {
                    "kind": "budget",
                    "amount_yuan": f"{value:.2f}",
                    "document_id": doc_id,
                    "physical_pages": _pages(row),
                    "quote": m[0],
                    "source_channel": row.get("source_channel"),
                    "scope": "explicit_package_or_procurement_budget; confirm lot and period",
                }
            )
    return out


def price_calculations(records, budgets):
    unique = {(r["bidder"], str(r["total_yuan"])): r for r in records if r.get("total_yuan") is not None}
    records = list(unique.values())
    pairs = []
    comparisons = []
    with localcontext() as ctx:
        ctx.prec = 40
        for a, b in combinations(records, 2):
            av, bv = Decimal(a["total_yuan"]), Decimal(b["total_yuan"])
            mean = (av + bv) / 2
            if mean <= 0:
                continue
            pairs.append(
                {
                    "bidder_a": a["bidder"],
                    "bidder_b": b["bidder"],
                    "gap_yuan": f"{abs(av - bv):.2f}",
                    "gap_percent_of_mean": f"{abs(av - bv) / mean * 100:.6f}",
                    "formula": "abs(a-b)/((a+b)/2)*100",
                    "unit": "元；百分数",
                }
            )
        for budget in budgets:
            cap = Decimal(budget["amount_yuan"])
            for r in records:
                v = Decimal(r["total_yuan"])
                comparisons.append(
                    {
                        "bidder": r["bidder"],
                        "quote_yuan": f"{v:.2f}",
                        "budget_yuan": f"{cap:.2f}",
                        "difference_yuan": f"{cap - v:.2f}",
                        "gap_percent": f"{(cap - v) / cap * 100:.6f}",
                        "budget_ratio_percent": f"{v / cap * 100:.6f}",
                        "formula": "(budget-quote)/budget*100",
                        "budget_source": budget,
                        "scope_verified": False,
                    }
                )
    cells = "".join(
        "<tr>"
        + "".join(
            "<td>" + html.escape(str(r[k])) + "</td>"
            for k in [
                "bidder",
                "quote_yuan",
                "budget_yuan",
                "difference_yuan",
                "gap_percent",
            ]
        )
        + "</tr>"
        for r in comparisons
    )
    table = "<table><thead><tr><th>投标人</th><th>报价（元）</th><th>预算（元）</th><th>距预算（元）</th><th>距预算比例（%）</th></tr></thead><tbody>" + cells + "</tbody></table>"
    return {
        "pairwise": pairs,
        "budget_comparisons": comparisons,
        "report_table_html": table,
        "scope_note": "数学计算确定；使用前核同采购包、服务期、币种与金额口径。计算不裁定风险。",
    }


def annotate_reference_scope(candidate):
    if candidate.get("kind") != "shared_reference_change_for_review":
        return candidate
    contexts = candidate.get("endpoint_material_contexts", [])
    contract = any(row.get("section_lineage", {}).get("material_role") == "contract_attachment_identity" for row in contexts)
    result = dict(candidate)
    result["current_tender_rewrite_verified"] = False
    result["scope_comparison_status"] = "contract_attachment_not_verified_as_current_response" if contract else "scope_and_clause_correspondence_require_review"
    comparison = dict(result.get("selected_reference_comparison") or {})
    comparison["current_procurement_correspondence_verified"] = False
    comparison["scope_comparison_status"] = result["scope_comparison_status"]
    result["selected_reference_comparison"] = comparison
    if contract:
        result["original_kind"] = result["kind"]
        result["original_match_mode"] = result.get("match_mode")
        result["kind"] = "contract_clause_wording_observation"
        result["match_mode"] = "contract_clause_comparison"
        result["review_note"] = (
            "两端已定位合同附件身份：这是合同措辞比较，不是已证实修改本次招标。先核合同封面、客户、项目与年份；普通履约、生效等历史条款不因不同于本次招标就成为共同编辑风险。仍保留合同中的真实共文、私有信息和异常错误，不能整体排除附件。"
        )
    return result


def enrich(ctx, rule_id, data):
    from .structured_text import blocks

    docs = ctx.documents("bid")
    by_doc = {d["id"]: list(blocks(ctx, d)) for d in docs} if rule_id in {"M01", "M02", "M07", "M09"} else {}
    panel = {
        "version": VERSION,
        "risk_verdict": None,
        "native_role_selection_unchanged": True,
    }
    if rule_id in {"M01", "M02", "M07", "M09"}:
        residuals = name_residuals(docs, by_doc)
        data["competitor_name_observations"] = residuals
        active = [r for r in residuals if r["context_role"] == "other_bidder_as_execution_subject"]
        data["findings"] = [*active, *data.get("findings", [])]
        panel["competitor_names"] = residuals
    if rule_id == "M01":
        for candidate in data.get("findings", []):
            identities, relation = source_identity_contexts(candidate, by_doc)
            if identities:
                candidate["source_identity_contexts"] = identities
                candidate["source_identity_relation"] = relation
    if rule_id in {"M01", "M02", "M07"}:
        rows = data.get("shared_semantic_review_contexts", [])
        panel["common_sentence_semantic_review"] = semantic_focus(rows)
        references = []
        lineage_sources = {}
        for offset, row in enumerate(data.get("common_reference_differences", [])):
            ends = []
            for end in row.get("bid_sources", []):
                lineage = material_lineage(by_doc.get(end["document_id"], []), end)
                end.setdefault("material_context", {})["section_lineage"] = lineage
                anchor_ref = end["document_id"] + ":" + str(lineage.get("anchor_page"))
                lineage_sources[anchor_ref] = lineage
                ends.append(
                    {
                        "document_id": end["document_id"],
                        "text": end.get("text"),
                        "physical_pages": _pages(end),
                        "section_lineage": {
                            "anchor_ref": anchor_ref,
                            "material_role": lineage["material_role"],
                            "current_procurement_scope_verified": False,
                        },
                    }
                )
            contract = any(e["section_lineage"]["material_role"] == "contract_attachment_identity" for e in ends)
            row["current_tender_rewrite_verified"] = False
            row["scope_comparison_status"] = "contract_attachment_not_verified_as_current_response" if contract else "scope_and_clause_correspondence_require_review"
            references.append(
                {
                    "offset": offset,
                    "scope_status": row["scope_comparison_status"],
                    "bid_sources": ends,
                    "reference_source": row.get("reference_source"),
                    "claim_constraint": "未核合同项目/日期/甲乙方与当前采购相符，不得描述为双方修改本次招标；普通历史合同条款不是高特异共同错误。",
                }
            )
        panel["reference_scope_review"] = references
        panel["material_lineage_sources"] = lineage_sources
    if rule_id in {"M13", "M15"}:
        from .price_rules import quotes

        budgets = []
        for d in ctx.documents("tender"):
            budgets.extend(total_budget_sources(list(blocks(ctx, d)), d["id"]))
        records = data.get("records") or quotes(ctx)
        grouped = defaultdict(list)
        for row in records:
            grouped[
                (
                    row.get("round"),
                    row.get("lot"),
                    row.get("currency"),
                    row.get("source_project_id"),
                )
            ].append(row)
        panel["quote_calculations"] = [
            {
                "round": key[0],
                "lot": key[1],
                "currency": key[2],
                **price_calculations(rr, budgets),
            }
            for key, rr in grouped.items()
        ]
    if rule_id in {"M01", "M02", "M07"}:
        data["findings"] = [annotate_reference_scope(row) for row in data.get("findings", [])]
    if rule_id in {"M01", "M07"}:
        from .shared_lexical_quality import lexical_focus, lexical_hypotheses, public_vocabulary

        hypotheses = lexical_hypotheses(data.get("shared_semantic_review_contexts", []), by_doc, public_vocabulary())
        primary, focus = lexical_focus(hypotheses)
        data["shared_lexical_hypotheses"] = hypotheses
        panel["common_lexical_review"] = focus
        data["findings"].extend(primary)
    metrics = data.setdefault("metrics", {})
    metrics["total_delivered_candidates"] = len(data.get("findings", []))
    for name, field in [("candidate_counts_by_document_pair", None), ("candidate_counts_by_match_mode", "match_mode")]:
        if name in metrics:
            metrics[name] = dict(
                Counter((row["document_a"] + "|" + row["document_b"]) if field is None else row.get(field, "unclassified") for row in data.get("findings", []) if field is not None or (row.get("document_a") and row.get("document_b")))
            )
    data["general_quality_review"] = panel
    data.setdefault("metrics", {})["general_quality_version"] = VERSION
    return data
